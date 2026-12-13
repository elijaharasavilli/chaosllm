// The Node.js agent as most tutorials write it. ChaosLLM shows what breaks.
//   npx chaosllm run "node tutorial-agent.mjs" --expect "ANSWER: \w"
import OpenAI from "openai";

const client = new OpenAI();
const tools = [{ type: "function", function: { name: "lookup_population", parameters: {
  type: "object", properties: { state: { type: "string" } }, required: ["state"] } } }];
const messages = [{ role: "user", content: "What is the population of Kerala?" }];

const first = await client.chat.completions.create({ model: "gpt-4o-mini", messages, tools });
const msg = first.choices[0].message;
messages.push(msg);
for (const call of msg.tool_calls) {
  const args = JSON.parse(call.function.arguments);
  messages.push({ role: "tool", tool_call_id: call.id, content: String(33406061 + args.state.length * 0) });
}
const final = await client.chat.completions.create({ model: "gpt-4o-mini", messages, tools });
console.log("ANSWER:", final.choices[0].message.content);
