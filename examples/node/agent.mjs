// A hardened Node.js agent. Every fix maps to a ChaosLLM scenario.
// Run it under chaos (from this folder, after npm install):
//   npx chaosllm run "node agent.mjs" --expect "ANSWER: \w" -t 40
// The OpenAI SDK reads OPENAI_BASE_URL, which ChaosLLM sets, so no code change is needed for that.
import OpenAI from "openai";

const POPULATION = { kerala: 33406061, bihar: 104099452, goa: 1458545 };
const TOOLS = [{
  type: "function",
  function: {
    name: "lookup_population",
    description: "Population of an Indian state (Census 2011).",
    parameters: { type: "object", properties: { state: { type: "string" } }, required: ["state"] },
  },
}];
const HANDLERS = { lookup_population: ({ state }) => String(POPULATION[String(state).toLowerCase()] ?? "unknown state") };

const MODELS = (process.env.AGENT_MODELS || "gpt-4o-mini,gpt-4.1-mini").split(","); // fallback list [model_retired]
const MAX_ATTEMPTS = 5; // cap retries                                                  [full_outage]
const MAX_STEPS = 8;

class AgentError extends Error {} // a clean failure: friendly message, exit 1, no stack trace

// The SDK's own retries are off so we control them; timeout means we never wait forever. [hang, slow_model]
const client = new OpenAI({ timeout: 20_000, maxRetries: 0, apiKey: process.env.OPENAI_API_KEY || "x" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function backoff(attempt, retryAfter) {
  let wait = Math.min(8, 0.5 * 2 ** attempt) * (0.8 + Math.random() * 0.4); // exponential + jitter
  if (retryAfter) wait = Math.max(wait, retryAfter); // honour Retry-After            [rate_limit_burst]
  await sleep(wait * 1000);
}

async function callModel(messages, model) {
  for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
    try {
      const res = await client.chat.completions.create({ model: MODELS[model.i], messages, tools: TOOLS });
      const msg = res.choices?.[0]?.message; //                                      [no_choices]
      if (!msg || (!msg.content?.trim() && !msg.tool_calls?.length)) throw new Error("empty reply"); // [empty_reply]
      return msg;
    } catch (e) {
      if (e instanceof AgentError) throw e;
      const status = e?.status;
      if (status === 429 && e?.code === "insufficient_quota") throw new AgentError("The AI quota is used up."); // [quota_exhausted]
      if (status === 404) { //                                                        [model_retired]
        if (model.i + 1 >= MODELS.length) throw new AgentError("No available model.");
        model.i += 1;
        continue;
      }
      if (status === 400) throw new AgentError(`The request was rejected: ${e.message}`); // [context_overflow]
      if (status && status < 500 && status !== 429) throw new AgentError(`AI service error ${status}.`);
      const ra = Number(e?.headers?.get?.("retry-after") ?? e?.headers?.["retry-after"]);
      await backoff(attempt, Number.isFinite(ra) ? ra : null); // 429, 5xx, timeouts, drops
    }
  }
  throw new AgentError("The AI service is unavailable right now. Please try again in a minute."); // [full_outage]
}

async function run(question) {
  const messages = [{ role: "user", content: question }];
  const model = { i: 0 };
  for (let step = 0; step < MAX_STEPS; step++) {
    const msg = await callModel(messages, model);
    if (!msg.tool_calls?.length) return msg.content;
    messages.push({ role: "assistant", content: msg.content ?? null, tool_calls: msg.tool_calls });
    for (const call of msg.tool_calls) {
      let result;
      const handler = HANDLERS[call.function?.name];
      if (!handler) { //                                                              [unknown_tool]
        result = `Error: unknown tool '${call.function?.name}'. Available: ${Object.keys(HANDLERS).join(", ")}.`;
      } else {
        try {
          result = handler(JSON.parse(call.function.arguments || "{}")); //          [malformed_tool_args]
        } catch (e) {
          result = `Error: invalid arguments (${e.message}). Call the tool again with valid JSON.`;
        }
      }
      messages.push({ role: "tool", tool_call_id: call.id, content: result });
    }
  }
  throw new AgentError("The agent ran out of steps.");
}

try {
  console.log("ANSWER:", await run("What is the population of Kerala?"));
} catch (e) {
  if (e instanceof AgentError) {
    console.error(`Sorry: ${e.message}`);
    process.exit(1);
  }
  throw e;
}
