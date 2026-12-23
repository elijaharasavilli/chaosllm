"""Record one run, replay it: matching, privacy, embeddings, and every API format through a stand-in upstream."""
import json
import os

import httpx
import pytest

from chaosllm import ChaosProxy, Player, Recording, run_command, sse
from chaosllm import embeddings as E
from chaosllm.cli import main
from chaosllm.recording import RecordingError, clean, clean_query, signatures
from chaosllm.runner import RunConfig, record_command

USER = {"role": "user", "content": "population of Kerala?"}
LOOK = {"name": "lookup", "arguments": '{"state": "kerala"}'}


def asst(call_id="c1", **fn):
    return {"role": "assistant", "content": None, "tool_calls": [{"id": call_id, "type": "function",
                                                                  "function": fn or LOOK}]}


def answer(text=None, call=None):
    msg = {"role": "assistant", "content": text} if text else asst(**(call or {}))
    return {"choices": [{"index": 0, "message": msg, "finish_reason": "stop"}]}


@pytest.fixture
def player():
    rec = Recording()
    rec.add_llm("openai", {"model": "m", "messages": [USER]}, answer(call={}))
    rec.add_llm("openai", {"model": "m", "messages": [USER, asst(), {"role": "tool", "tool_call_id": "c1",
                                                                     "content": "33406061"}]}, answer("33 million"))
    return Player(rec)


def said(player, *messages):
    msg = player.answer({"messages": list(messages)})["choices"][0]["message"]
    return msg["content"] or msg["tool_calls"][0]["function"]["name"]


def test_exact_match_ignores_random_call_ids(player):
    assert said(player, USER) == "lookup"
    assert said(player, USER, asst("other"), {"role": "tool", "tool_call_id": "other", "content": "33406061"}) == "33 million"
    assert player.stats() == {"exact": 2, "closest": 0, "missing": 0}


def test_closest_match_behaves_like_a_model(player):
    # A live tool answers differently each time: still go on to the final answer, never loop
    assert said(player, USER, asst(), {"role": "tool", "tool_call_id": "c1", "content": "service down"}) == "33 million"
    # A made-up tool or broken arguments were sent back as an error: ask for the real tool again
    made_up = asst("x", name="delete_all_records", arguments="{}")
    assert said(player, USER, made_up, {"role": "tool", "tool_call_id": "x", "content": "unknown tool"}) == "lookup"
    cut = asst("x", name="lookup", arguments='{"sta')
    assert said(player, USER, cut, {"role": "tool", "tool_call_id": "x", "content": "invalid"}) == "lookup"
    # The question holds today's date, so nothing matches exactly: the step in the conversation decides
    dated = {"role": "user", "content": "Today is Monday. population of Kerala?"}
    assert said(player, dated) == "lookup"
    assert said(player, dated, asst(), {"role": "tool", "tool_call_id": "c1", "content": "33406061"}) == "33 million"
    assert player.stats()["exact"] == 0 and player.stats()["closest"] == 5


def test_same_request_twice_is_answered_in_order():
    rec = Recording()
    for text in ("first", "second"):
        rec.add_llm("openai", {"messages": [USER]}, answer(text))
    p = Player(rec)
    assert [said(p, USER) for _ in range(3)] == ["first", "second", "second"]


def test_tool_call_ids_are_new_each_time(player):
    ids = {player.answer({"messages": [USER]})["choices"][0]["message"]["tool_calls"][0]["id"] for _ in range(3)}
    assert len(ids) == 3


def test_gemini_style_tool_reference_by_name():
    loose, _ = signatures([USER, asst(), {"role": "tool", "tool_call_id": "lookup", "content": "x"}])
    assert loose[2] == ("tool", ("lookup", '{"state": "kerala"}'))


def test_keys_never_reach_the_file(tmp_path):
    openai_key, google_key = "sk-" + "proj-" + "a1B2" * 8, "AI" + "za" + "Sy" + "x" * 33
    rec = Recording()
    rec.command = f"python a.py --key {openai_key}"
    rec.add_llm("openai", {"messages": [{"role": "user", "content": f"my key is {google_key}"}]},
                answer(f"do not share {openai_key}"))
    rec.add_http("WEATHER_URL", "GET", "/w", "q=Kochi&appid=0123456789abcdef", b"", 200, "application/json", b"{}")
    rec.add_http("WEATHER_URL", "POST", "/w", "", b'{"api_key": "plain-secret", "q": 1}', 200, "text/plain", b"ok")
    path = tmp_path / "r.json"
    rec.save(str(path))
    text = path.read_text(encoding="utf-8")
    for secret in (openai_key, google_key, "0123456789abcdef", "plain-secret"):
        assert secret not in text
    # ...and a replay still finds the reply, whatever key the app sends then
    p = Player(Recording.load(str(path)))
    assert p.reply("WEATHER_URL", "GET", "/w", "q=Kochi&appid=another", b"")[0] == 200
    assert p.reply("WEATHER_URL", "POST", "/w", "", b'{"q": 1, "api_key": "x"}')[2] == b"ok"
    assert p.stats()["exact"] == 2
    assert clean("a normal sentence about sk-learn") == "a normal sentence about sk-learn"
    assert clean_query("city=New+Delhi&page=2") == "city=New+Delhi&page=2"


def test_binary_replies_and_misses():
    rec = Recording()
    rec.add_http("IMG", "GET", "/a", "", b"", 200, "image/png", b"\x89PNG\xff\x00")
    p = Player(rec)
    assert p.reply("IMG", "GET", "/a", "size=2", b"") == (200, "image/png", b"\x89PNG\xff\x00")
    assert p.reply("IMG", "GET", "/other", "", b"") is None
    assert p.stats() == {"exact": 0, "closest": 1, "missing": 1}


@pytest.mark.parametrize("content, message", [
    ("{", "not valid JSON"), ("{}", "not a ChaosLLM recording"), ('{"chaosllm_recording": 99}', "newer ChaosLLM")])
def test_bad_files_get_clear_errors(tmp_path, content, message):
    path = tmp_path / "r.json"
    path.write_text(content)
    with pytest.raises(RecordingError, match=message):
        Recording.load(str(path))
    with pytest.raises(RecordingError, match="could not read"):
        Recording.load(str(tmp_path / "nothing.json"))


# ------------------------------------------------------------------ embeddings
def test_fake_embeddings_find_the_right_text():
    def dot(a, b):
        return sum(x * y for x, y in zip(a, b, strict=True))
    q = E.fake_vector("monsoon in Kerala", 256)
    assert dot(q, E.fake_vector("The Kerala monsoon starts in June", 256)) > dot(q, E.fake_vector("Forts of Jaipur", 256))
    assert abs(dot(q, q) - 1) < 1e-9
    assert E.unpack(E.pack([0.5, -1.0])) == [0.5, -1.0]


def test_embeddings_through_the_real_sdks():
    import openai
    from google import genai
    from google.genai import types
    with ChaosProxy() as p:
        client = openai.OpenAI(base_url=p.url, api_key="x")
        r = client.embeddings.create(model="text-embedding-3-small", input=["a b", "c"], dimensions=64)
        assert [len(d.embedding) for d in r.data] == [64, 64]
        assert len(client.embeddings.create(model="m", input="a", encoding_format="float").data[0].embedding) == 1536
        g = genai.Client(api_key="x", http_options=types.HttpOptions(base_url=p.root_url))
        out = g.models.embed_content(model="gemini-embedding-001", contents="a b",
                                     config=types.EmbedContentConfig(output_dimensionality=32))
        assert len(out.embeddings[0].values) == 32
        st = p.stats()
    assert st.embeddings == 3 and st.requests == 0  # never mixed up with the AI answers


def test_replayed_vectors_are_the_recorded_ones():
    rec = Recording()
    rec.add_embedding(["hello"], [E.pack([0.25, 0.75])])
    with ChaosProxy(mode="replay", player=Player(rec)) as p:
        def ask(text):
            return httpx.post(p.url + "/embeddings", json={"input": text}).json()["data"][0]["embedding"]
        assert ask("hello") == [0.25, 0.75]
        assert len(ask("something else")) == 2  # same length as the recorded ones


# ------------------------------------------------------------------ recording a real API (another proxy plays it)
@pytest.mark.parametrize("script, root", [
    ("robust_agent.py", False), ("responses_agent.py", False), ("claude_agent.py", True), ("gemini_agent.py", True)])
def test_record_and_replay_every_api(example, tmp_path, script, root):
    with ChaosProxy(mock_answer="A real answer, 33 million.") as api:
        rec, result, problem = record_command(example(script), RunConfig(
            mode="passthrough", upstream=api.root_url if root else api.url, timeout=60, expect_output="33 million",
            env=["OPENAI_API_KEY=x", "ANTHROPIC_API_KEY=x", "GEMINI_API_KEY=x"]))
    assert problem == "", result.stderr_tail
    assert len(rec.llm) == 2 and rec.llm[0]["answer"]["choices"][0]["message"]["tool_calls"]
    path = tmp_path / "r.json"
    rec.save(str(path))
    rep = run_command(example(script), ["internal_error", "unknown_tool"], replay=str(path), timeout=60,
                      expect_output="33 million")  # the recorded text, not the fake LLM's
    assert rep.mode == "replay" and rep.score == 100, [(r.name, r.verdict, r.stderr_tail) for r in rep.results]
    # After the made-up tool call the conversation is new, so its last two answers are closest matches
    assert rep.replayed == {"exact": 3, "closest": 2, "missing": 0}


def test_streams_from_real_apis_are_rebuilt():
    def lines(*events):
        return [f"data: {json.dumps(e)}" for e in events] + ["data: [DONE]"]
    claude = lines(
        {"type": "message_start", "message": {"id": "m", "model": "claude", "content": [], "usage": {"input_tokens": 3}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hm"}},
        {"type": "ping"},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t", "name": "f", "input": {}}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"a"'}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": ": 1}"}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 9}},
        {"type": "message_stop"})
    got = sse.rebuild("anthropic", claude)
    assert got["content"][1]["input"] == {"a": 1} and got["usage"] == {"input_tokens": 3, "output_tokens": 9}
    assert sse.rebuild("anthropic", claude[:-2]) is None  # cut stream: not a healthy answer
    gemini = lines({"candidates": [{"content": {"parts": [{"text": "a"}]}}]},
                   {"candidates": [{"content": {"parts": [{"text": "b"}]}, "finishReason": "STOP"}]})
    assert [p["text"] for p in sse.rebuild("gemini", gemini)["candidates"][0]["content"]["parts"]] == ["a", "b"]
    assert sse.rebuild("openai", lines({"choices": [{"index": 0, "delta": {"content": "x"}}]})) is None
    assert sse.rebuild("responses", lines({"type": "response.created"})) is None


# ------------------------------------------------------------------ command line
def test_cli_record_then_run(example, tmp_path, capsys):
    out = tmp_path / "a.json"
    cmd = example("robust_agent.py")
    assert main(["record", cmd, "-o", str(out), "--expect", r"ANSWER: \w"]) == 0
    assert "2 AI answer(s)" in capsys.readouterr().out
    assert main(["record", cmd, "-o", str(out)]) == 2  # never overwrites by accident
    assert main(["run", cmd, "--replay", str(out), "-s", "internal_error", "--fail-under", "100"]) == 0
    assert "answers as recorded" in capsys.readouterr().out
    assert main(["run", cmd, "--replay", str(tmp_path / "no.json"), "-s", "internal_error"]) == 2
    assert main(["run", cmd, "--replay", str(out), "--mode", "passthrough", "--upstream", "http://x"]) == 2


def test_cli_record_saves_nothing_when_the_app_fails(tmp_path, capsys):
    import sys
    out = tmp_path / "a.json"
    assert main(["record", f'"{sys.executable}" -c "print(1)"', "-o", str(out)]) == 2
    assert not os.path.exists(out) and "Not saved" in capsys.readouterr().err
