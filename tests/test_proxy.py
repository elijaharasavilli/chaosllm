import json
import time

import httpx
import openai
import pytest

import chaosllm
from chaosllm import ChaosProxy, Fault
from chaosllm import faults as F

BODY = {"model": "gpt-test", "messages": [{"role": "user", "content": "hello"}]}


def post(p, body=BODY, timeout=5.0, **kw):
    return httpx.post(f"{p.url}/chat/completions", json=body, timeout=timeout, **kw)


def test_healthy_mock_answer_and_models_and_health():
    with ChaosProxy() as p:
        r = post(p)
        assert r.status_code == 200
        assert r.json()["choices"][0]["message"]["content"] == chaosllm.mock.DEFAULT_ANSWER
        assert httpx.get(f"{p.url}/models").json()["data"][0]["id"] == "mock-model"
        assert httpx.get(f"http://127.0.0.1:{p.port}/health").json()["ok"] is True
        assert post(p, body=[1, 2]).status_code == 400  # body must be an object
        assert httpx.post(f"{p.url}/audio/speech", json={}).status_code == 404
        assert p.stats().requests == 1  # bad bodies and other paths are not counted


def test_rate_limit_has_retry_after_and_openai_error_shape():
    with chaosllm.proxy("rate_limit_burst") as p:
        r = post(p)
        assert r.status_code == 429 and r.headers["retry-after"] == "1"
        assert r.json()["error"]["code"] == "rate_limit_exceeded"
        assert [post(p).status_code for _ in range(3)] == [429, 429, 200]


def test_openai_sdk_sees_the_right_exceptions():
    cases = {
        "rate_limit_burst": openai.RateLimitError, "server_flaky": openai.InternalServerError,
        "model_retired": openai.NotFoundError, "context_overflow": openai.BadRequestError,
        "connection_drop": openai.APIConnectionError,
    }
    for name, exc in cases.items():
        with chaosllm.proxy(name) as p:
            client = openai.OpenAI(base_url=p.url, api_key="x", max_retries=0, timeout=5)
            with pytest.raises(exc):
                client.chat.completions.create(**BODY)
    with chaosllm.proxy("quota_exhausted") as p:
        client = openai.OpenAI(base_url=p.url, api_key="x", max_retries=0, timeout=5)
        with pytest.raises(openai.RateLimitError) as e:
            client.chat.completions.create(**BODY)
        assert e.value.code == "insufficient_quota"


def test_hang_is_counted_while_still_hanging():
    with ChaosProxy([Fault("hang", F.FirstN(1), F.Hang(30))]) as p:
        t = time.monotonic()
        with pytest.raises(httpx.ReadTimeout):
            post(p, timeout=0.5)
        assert time.monotonic() - t < 3
        st = p.stats()
        assert st.requests == 1 and st.faults_injected == 1 and st.outcomes == {"hang": 1}
        assert post(p).status_code == 200  # second call is healthy


def test_drop_closes_without_response():
    with chaosllm.proxy("connection_drop") as p:
        with pytest.raises(httpx.RemoteProtocolError):
            post(p)
        assert post(p).status_code == 200


def test_delay_adds_latency_and_combines_with_errors():
    faults = [Fault("slow", F.Always(), F.Delay(0.3)), Fault("503", F.FirstN(1), F.ErrorReply(503, "busy"))]
    with ChaosProxy(faults) as p:
        t = time.monotonic()
        assert post(p).status_code == 503
        assert post(p).status_code == 200
        assert time.monotonic() - t >= 0.6
        assert p.records[0].fault == "slow, 503"


def test_streaming_and_truncation():
    stream_body = {**BODY, "stream": True}
    with ChaosProxy() as p:
        lines = [x for x in httpx.post(f"{p.url}/chat/completions", json=stream_body).text.splitlines() if x]
        assert lines[-1] == "data: [DONE]"
        text = "".join(json.loads(x[6:])["choices"][0]["delta"].get("content") or "" for x in lines[:-1])
        assert text == chaosllm.mock.DEFAULT_ANSWER
    with chaosllm.proxy("truncated_stream") as p:
        raw = httpx.post(f"{p.url}/chat/completions", json=stream_body).text
        assert "[DONE]" not in raw and raw.count("data:") == 2
        assert p.stats().outcomes == {"truncated": 1}
        # non-streaming calls are not affected by a stream fault
    with chaosllm.proxy("truncated_stream") as p:
        assert post(p).status_code == 200 and p.stats().faults_injected == 0


def test_stream_with_mutation_and_usage():
    body = {**BODY, "stream": True, "stream_options": {"include_usage": True}}
    with chaosllm.proxy("empty_reply") as p:
        lines = [x for x in httpx.post(f"{p.url}/chat/completions", json=body).text.splitlines() if x]
        chunks = [json.loads(x[6:]) for x in lines[:-1]]
        assert all(not (c["choices"] and c["choices"][0]["delta"].get("content")) for c in chunks)
        assert chunks[-1]["usage"]["total_tokens"] > 0


def test_openai_sdk_streaming_through_proxy():
    with ChaosProxy() as p:
        client = openai.OpenAI(base_url=p.url, api_key="x", max_retries=0)
        out = "".join(c.choices[0].delta.content or "" for c in client.chat.completions.create(**BODY, stream=True)
                      if c.choices)
        assert out == chaosllm.mock.DEFAULT_ANSWER


def test_passthrough_forwards_to_upstream_including_streams():
    with ChaosProxy() as upstream, ChaosProxy([Fault("503", F.FirstN(1), F.ErrorReply(503, "busy"))],
                                              mode="passthrough", upstream=upstream.url) as p:
        assert post(p).status_code == 503
        r = post(p, headers={"Authorization": "Bearer secret"})
        assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"]
        raw = httpx.post(f"{p.url}/chat/completions", json={**BODY, "stream": True}).text
        assert raw.strip().endswith("data: [DONE]")
        assert httpx.get(f"{p.url}/models").json()["data"][0]["id"] == "mock-model"
        assert upstream.stats().requests == 2  # the faulted call never reached upstream


def test_passthrough_mutates_streams_and_reports_upstream_errors():
    with ChaosProxy() as upstream:
        with chaosllm.proxy("unknown_tool", mode="passthrough", upstream=upstream.url) as p:
            body = {**BODY, "stream": True, "tools": [{"type": "function", "function": {"name": "t", "parameters": {}}}]}
            raw = httpx.post(f"{p.url}/chat/completions", json=body).text
            assert "delete_all_records" in raw and raw.strip().endswith("[DONE]")
        with chaosllm.proxy("truncated_stream", mode="passthrough", upstream=upstream.url) as p:
            raw = httpx.post(f"{p.url}/chat/completions", json={**BODY, "stream": True}).text
            assert "[DONE]" not in raw
    with ChaosProxy(mode="passthrough", upstream="http://127.0.0.1:9/v1") as p:  # nothing listens on port 9
        r = post(p)
        assert r.status_code == 502 and "upstream" in r.json()["error"]["message"]


def test_bad_configuration():
    with pytest.raises(ValueError):
        ChaosProxy(mode="nope")
    with pytest.raises(ValueError):
        ChaosProxy(mode="passthrough")
    with pytest.raises(RuntimeError):
        _ = ChaosProxy().url
    with pytest.raises(KeyError):
        chaosllm.proxy("not_a_scenario")


def test_stats_retry_after_and_burst():
    with chaosllm.proxy("rate_limit_burst") as p, httpx.Client(timeout=5.0) as c:
        # one client for all 4: building a new one per request is slow on Windows (about 0.3 s each),
        # which spread the "burst" over two seconds there
        for _ in range(4):
            c.post(f"{p.url}/chat/completions", json=BODY)  # hammering: no waiting at all
        st = p.stats()
        assert st.retry_after_given == 3 and st.retry_after_respected == 0
        assert st.max_requests_per_second == 4
    with chaosllm.proxy("rate_limit_burst") as p:
        for _ in range(4):
            r = post(p)
            if r.status_code == 429:
                time.sleep(float(r.headers["retry-after"]))
        st = p.stats()
        assert st.retry_after_respected == 3 and st.healthy_answers == 1


def test_concurrent_requests_are_all_counted():
    import concurrent.futures as cf
    with chaosllm.proxy("server_flaky") as p:
        with cf.ThreadPoolExecutor(8) as ex:
            codes = list(ex.map(lambda _: post(p).status_code, range(20)))
        assert sorted(codes) == [200] * 10 + [503] * 10
        assert sorted(r.n for r in p.records) == list(range(1, 21))


def test_reset():
    with chaosllm.proxy("internal_error") as p:
        assert post(p).status_code == 500
        p.reset()
        assert p.stats().requests == 0
        assert post(p).status_code == 500  # counting starts again from 1


def test_switching_model_after_429_is_not_counted_as_ignoring_retry_after():
    with chaosllm.proxy("rate_limit_burst") as p:
        post(p, body={**BODY, "model": "a"})
        post(p, body={**BODY, "model": "b"})  # different model straight away: fine
        st = p.stats()
        assert st.retry_after_given == 2 and st.retry_after_respected == 2
