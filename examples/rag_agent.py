"""The same RAG agent, hardened. Every fix is tagged with the ChaosLLM scenario it solves.

Chaos-test it offline:  chaosllm run "python examples/rag_agent.py" --replay examples/rag_agent.recording.json
"""
import json
import os
import sys
import time

import openai
import requests
from openai import OpenAI

QUESTION = "Should I carry an umbrella in Kochi in June?"
MODELS = ["gpt-4o-mini", "gpt-4.1-mini"]  # fallback list                                    [model_retired]
TIMEOUT = float(os.environ.get("AGENT_TIMEOUT", "20"))  # never wait forever                       [hang]
TOOL_TIMEOUT = float(os.environ.get("AGENT_TOOL_TIMEOUT", "10"))  #                [web_hang, web_slow_tool]
MAX_ATTEMPTS = 5  # cap the retries                                                          [full_outage]
MAX_CONTEXT = 6_000  # characters of documents or tool output a model gets                [web_huge_result]
TOOLS = [{
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Current weather in an Indian city.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string", "default": "Kochi"}},
                       "required": ["city"]},
    },
}]


class AgentError(Exception):
    """A clean, expected failure: a friendly message and exit code 1, no traceback."""


client = OpenAI(base_url=os.environ.get("OPENAI_BASE_URL"), api_key=os.environ.get("OPENAI_API_KEY", "x"),
                timeout=TIMEOUT, max_retries=0)  # we do our own retries below


def wait(attempt: int, headers=None) -> None:
    """Backoff, but never shorter than Retry-After                   [rate_limit_burst, web_rate_limit]"""
    try:
        asked = float((headers or {}).get("retry-after") or 0)
    except ValueError:
        asked = 0
    time.sleep(max(asked, min(8.0, 0.5 * 2 ** attempt)))


def fetch(method: str, url: str, **kwargs) -> dict:
    """One tool call with retries. Returns JSON, or raises AgentError when the tool can't answer."""
    for attempt in range(3):
        try:
            r = requests.request(method, url, timeout=TOOL_TIMEOUT, **kwargs)
            if r.status_code == 429 or r.status_code >= 500:  # temporary      [web_tool_error, web_rate_limit]
                wait(attempt, r.headers)
                continue
            if r.status_code >= 400:  # asking again won't help                       [rag_index_missing]
                raise AgentError(f"the service answered {r.status_code}")
            data = r.json()  # a web page is not JSON                                   [web_html_page]
            if isinstance(data, dict):
                return data
        except (requests.RequestException, ValueError):  #                            [web_hang, web_drop]
            pass
        wait(attempt)
    raise AgentError("the service is not available right now")  #                       [web_tool_down]


def ai(call):
    """Run one AI API call (it gets the model name) with retries, fallback models and clear errors."""
    model = 0
    for attempt in range(MAX_ATTEMPTS):
        try:
            return call(MODELS[model])
        except openai.RateLimitError as e:
            if e.code == "insufficient_quota":  # not temporary                      [quota_exhausted]
                raise AgentError("The AI quota is used up. Please try again later.") from None
            wait(attempt, e.response.headers)
        except openai.NotFoundError:
            model += 1
            if model == len(MODELS):
                raise AgentError("No available model.") from None
        except openai.BadRequestError as e:  #                                       [context_overflow]
            raise AgentError(f"The request was rejected: {e.message}") from None
        except (openai.InternalServerError, openai.APIConnectionError, ValueError):
            wait(attempt)  # 5xx, timeouts, drops, empty replies   [server_flaky, empty_reply, rag_embeddings_error]
    raise AgentError("The AI service is unavailable right now. Please try again in a minute.")


def documents(question: str) -> str:
    """The text of the best documents, or "" when there are none."""
    vector = ai(lambda _: client.embeddings.create(model="text-embedding-3-small", input=question,
                                                   dimensions=256)).data[0].embedding
    try:
        hits = fetch("POST", os.environ["SEARCH_URL"] + "/search", json={"vector": vector, "limit": 3}).get("hits")
    except AgentError as e:
        print(f"note: searching documents failed: {e}", file=sys.stderr)
        return ""
    found = [f"{h.get('title')}: {h['text']}" for h in hits or [] if h.get("text")]  #    [rag_blank_document]
    return "\n".join(found)[:MAX_CONTEXT]


def get_weather(city: str) -> str:
    w = fetch("GET", os.environ["WEATHER_URL"] + "/weather", params={"city": city})
    return f"{w.get('temp_c')} C, {w.get('sky')}"


HANDLERS = {"get_weather": get_weather}


def run_tool(call) -> str:
    """The tool's answer. Every problem becomes text the model can read, never a crash."""
    if call.function.name not in HANDLERS:  # allow-list only                             [unknown_tool]
        return f"Error: unknown tool. Available: {', '.join(HANDLERS)}."
    try:
        return HANDLERS[call.function.name](**json.loads(call.function.arguments or "{}"))[:MAX_CONTEXT]
    except (json.JSONDecodeError, TypeError) as e:  #                               [malformed_tool_args]
        return f"Error: invalid arguments ({e}). Please call the tool again with valid JSON."
    except AgentError as e:
        return f"Error: {e}. Answer without this tool and say so."


def next_message(messages: list):
    def call(model: str):
        reply = client.chat.completions.create(model=model, messages=messages, tools=TOOLS)
        msg = reply.choices[0].message if reply.choices else None  #                          [no_choices]
        if msg is None or not (msg.content or msg.tool_calls):  #                            [empty_reply]
            raise ValueError("empty reply")
        return msg
    return ai(call)


def run(question: str) -> str:
    docs = documents(question)
    system = f"Answer from these documents:\n{docs}" if docs else (  #                   [rag_no_results]
        "No documents were found. Say that first, then answer from the tools only.")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": question}]
    for _ in range(8):
        msg = next_message(messages)
        if not msg.tool_calls:
            return msg.content
        messages.append(msg.model_dump(exclude_none=True))
        messages += [{"role": "tool", "tool_call_id": c.id, "content": run_tool(c)} for c in msg.tool_calls]
    raise AgentError("The agent ran out of steps.")


if __name__ == "__main__":
    try:
        print("ANSWER:", run(QUESTION))
    except AgentError as err:
        print(f"Sorry: {err}", file=sys.stderr)
        sys.exit(1)
