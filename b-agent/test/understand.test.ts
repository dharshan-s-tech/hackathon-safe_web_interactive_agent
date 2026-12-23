import { describe, expect, it } from "vitest";
import * as A from "../src/index.js";

const model: A.ModelConfig = { provider: "openai", model: "m", apiKey: "k" };
/** A fake provider that answers with `goals` and records what it was sent. */
function provider(goals: unknown) {
  const sent: string[] = [];
  const fetch: A.FetchLike = async (_u, init) => {
    sent.push(String(init.body));
    return new Response(JSON.stringify({ choices: [{ finish_reason: "stop", message: { content: JSON.stringify({ goals, questions: [] }) } }], usage: { total_tokens: 1 } }));
  };
  return { fetch, sent };
}

describe("model reading of a request the rules did not understand", () => {
  it("keeps the rules' result when they understood everything", async () => {
    const p = A.parseRequest("Register for CS401");
    const f = provider([]);
    expect(await A.understandRequest(model, p, { fetch: f.fetch })).toBe(p);
    expect(f.sent).toEqual([]);
  });

  it("accepts goals made only of the user's words, and drops anything invented", async () => {
    const p = A.parseRequest("Kindly sort out my semester exam enrolment for the backlog paper Applied Physics, only if no late fee applies.");
    const f = provider([
      { operation: "REGISTER_COURSE", item: "Applied Physics", values: { reason: "invented reason" }, conditions: ["only if no late fee applies", "and also pay it"], afterPrevious: false },
      { operation: "PAY_FEE", item: "late fee for Chemistry" },
      { operation: "DELETE_ACCOUNT", item: "Applied Physics" },
    ]);
    const r = await A.understandRequest(model, p, { fetch: f.fetch });
    expect(r.questions).toEqual([]);
    expect(r.goals).toHaveLength(1);
    expect(r.goals[0]).toMatchObject({ operation: "REGISTER_COURSE", resource: "Applied Physics", constraints: ["only if no late fee applies"] });
    expect(r.goals[0]?.params).not.toHaveProperty("reason");
  });

  it("never sends passwords or private details to the model", async () => {
    const p = A.parseRequest("Sort out my backlog paper Applied Physics. My phone is 98765 43210, password Tiger#123.");
    const f = provider([{ operation: "REGISTER_COURSE", item: "Applied Physics" }]);
    await A.understandRequest(model, p, { fetch: f.fetch });
    expect(f.sent.join(" ")).not.toMatch(/98765|Tiger#123/);
  });

  it("falls back to the rules when the model fails", async () => {
    const p = A.parseRequest("Kindly sort out my backlog paper Applied Physics");
    const r = await A.understandRequest(model, p, { fetch: async () => new Response("{}", { status: 500 }) });
    expect(r).toBe(p);
  });
});
