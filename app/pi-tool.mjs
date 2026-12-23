import { runToolCall } from "@earendil-works/pi-agent-core";
import { createInterface } from "node:readline";

// One isolated tool invocation. Python owns credentials, network and the query.
const input = createInterface({ input: process.stdin });
const lines = input[Symbol.asyncIterator]();
const read = async () => JSON.parse((await lines.next()).value);
const search = {
  name: "search",
  label: "Search references",
  description: "Retrieve references for the current question only.",
  parameters: { type: "object", properties: {}, additionalProperties: false },
  async execute() {
    console.log(JSON.stringify({ request: "search" }));
    const { context } = await read();
    const seen = new Set();
    const snippets = [];
    for (const block of context.split(/\n\n(?=\[\d+\])/)) {
      const [header, ...lines] = block.split("\n");
      const title = header.replace(/^\[\d+\]\s*|\s*\(score: [\d.]+\)$/g, "");
      const body = lines.join(" ").replace(/\s+/g, " ").trim();
      const key = body || title;
      if (!key || seen.has(key)) continue;
      seen.add(key);
      snippets.push((title.slice(0, 48) + " " + body).trim().slice(0, 220));
      if (snippets.length === 2) break;
    }
    return { content: [{ type: "text", text: snippets.join("\n") }], details: {} };
  },
};
try {
  const call = { type: "toolCall", id: "1", name: (await read()).tool, arguments: {} };
  const tools = [search];
  const assistantMessage = { role: "assistant", content: [call], timestamp: Date.now() };
  const outcome = await runToolCall(call, {
    tools, assistantMessage, context: { messages: [assistantMessage], tools },
  });
  console.log(JSON.stringify({ result: outcome.isError ? null : outcome.result.content[0].text }));
} finally {
  input.close();
}
