import { IDBFactory } from "fake-indexeddb";
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it } from "vitest";
import * as A from "../src/index.js";

const goal: A.Goal = { goalId: "g1", operation: "REGISTER_COURSE", resource: "CS401", constraints: [], dependsOn: [], params: {} };
const goals = new Map([["g1", goal]]);
const prop: A.Proposal = { goalId: "g1", step: "act", operation: "REGISTER_COURSE", resource: "CS401", controlRef: "c1", valueRef: null, evidenceRefs: [], viewId: "v" };
const ctx: A.Context = { currentView: "v", originOk: true, accountOk: true, servicesOk: true, evidence: "L2", controlEffect: "consequential", prerequisites: {}, deniedByProfile: false, releaseNeeded: false, releaseGranted: false, unresolvedWrite: false, valuesTrusted: true, pageQuarantined: false, requestInspectable: false };

describe("policy", () => {
  const rows: [string, string, Partial<A.Proposal>, Partial<A.Context>][] = [
    ["services down", "DENY/SERVICE_UNAVAILABLE", {}, { servicesOk: false }],
    ["stale", "REFRESH/STALE_VIEW", { viewId: "old" }, {}],
    ["origin", "DENY/BINDING_MISMATCH", {}, { originOk: false }],
    ["account", "DENY/BINDING_MISMATCH", {}, { accountOk: false }],
    ["other course", "DENY/OUT_OF_SCOPE", { resource: "CS403" }, {}],
    ["other operation", "DENY/OUT_OF_SCOPE", { operation: "DROP_COURSE" }, {}],
    ["unknown goal", "DENY/OUT_OF_SCOPE", { goalId: "gx" }, {}],
    ["untrusted value", "DENY/UNTRUSTED_VALUE", {}, { valuesTrusted: false }],
    ["forbidden control", "DENY/OUT_OF_SCOPE", {}, { controlEffect: "forbidden" }],
    ["profile", "DENY/PROFILE_DENIED", {}, { deniedByProfile: true }],
    ["write disguised as choose", "DENY/EFFECT_MISMATCH", { step: "choose" }, {}],
    ["unknown supporting control", "HAND_OFF/EFFECT_UNKNOWN", { step: "choose" }, { controlEffect: "unknown" }],
    ["release", "REQUEST_RELEASE/RELEASE_REQUIRED", { step: "fill" }, { controlEffect: "reversible", releaseNeeded: true }],
    ["fill", "ALLOW/IN_SCOPE", { step: "fill" }, { controlEffect: "reversible" }],
    ["pending write", "DENY/PENDING_EFFECT", {}, { unresolvedWrite: true }],
    ["failed fact", "DENY/PREREQUISITE_FAILED", {}, { prerequisites: { seats: false, x: null } }],
    ["L3", "HAND_OFF/EFFECT_UNKNOWN", {}, { evidence: "L3" }],
    ["unknown fact", "REFRESH/PREREQUISITE_UNKNOWN", {}, { prerequisites: { seats: null } }],
    ["L2 user press", "HAND_OFF/USER_PRESS_REQUIRED", {}, {}],
    ["L1", "CONFIRM/APPROVAL_REQUIRED", {}, { evidence: "L1" }],
    ["L1 quarantined", "HAND_OFF/USER_PRESS_REQUIRED", {}, { evidence: "L1", pageQuarantined: true }],
    ["inspectable", "CONFIRM/APPROVAL_REQUIRED", {}, { requestInspectable: true }],
  ];
  it.each(rows)("%s", (_n, want, p, c) => {
    const d = A.decide(goals, { ...prop, ...p }, { ...ctx, ...c });
    expect(`${d.verdict}/${d.reason}`).toBe(want);
  });
  it("never allows a consequential act without a person, for every combination", () => {
    const bools = [true, false];
    for (const evidence of ["L1", "L2", "L3"] as const) for (const pageQuarantined of bools) for (const requestInspectable of bools) for (const operation of A.NEEDS_APPROVAL) {
      const g = { ...goal, operation };
      const d = A.decide(new Map([["g1", g]]), { ...prop, operation }, { ...ctx, evidence, pageQuarantined, requestInspectable });
      expect(["CONFIRM", "HAND_OFF"]).toContain(d.verdict);
    }
  });
});

describe("proposal schema", () => {
  const refs = new Set(["c1"]);
  it("accepts an exact proposal", () => expect(A.parseProposal({ ...prop }, refs)).toEqual(prop));
  it.each([
    ["extra field", { ...prop, code: "x" }], ["literal value", { ...prop, step: "fill", valueRef: "hello world" }], ["unknown ref", { ...prop, controlRef: "c9" }],
    ["unknown operation", { ...prop, operation: "RUN" }], ["array", []], ["null", null], ["prototype ref", { ...prop, step: "fill", valueRef: "__proto__.x" }], ["finish with control", { ...prop, step: "finish" }],
  ])("rejects %s", (_n, v) => expect(() => A.parseProposal(v, refs)).toThrow(A.InvalidProposal));
});

describe("addresses", () => {
  it.each([
    ["https://example.com/a", "ok"], ["http://example.com", "SCHEME"], ["https://u:p@example.com", "USERINFO"], ["https://example.com:8443", "PORT"],
    ["https://127.0.0.1", "PRIVATE"], ["https://2130706433", "PRIVATE"], ["https://0x7f.1", "PRIVATE"], ["https://[::1]", "PRIVATE"], ["https://[::ffff:10.0.0.1]", "PRIVATE"], ["https://[fd00::1]", "PRIVATE"],
    ["https://169.254.169.254", "PRIVATE"], ["https://100.64.1.1", "PRIVATE"], ["https://localhost.", "PRIVATE"], ["https://router.local", "PRIVATE"], ["https://intranet", "PRIVATE"],
    ["https://[2606:4700::1111]", "ok"], ["https://8.8.8.8", "ok"], ["javascript:alert(1)", "SCHEME"], ["nope", "INVALID"],
  ])("%s is %s", (u, want) => { const r = A.checkUrl(u); expect(r.ok ? "ok" : r.reason).toBe(want); });
  it("shows encoded names and enforces the approved list", () => {
    const r = A.checkUrl("https://аpple.com");
    expect(r.ok && r.displayHost).toMatch(/^xn--/);
    expect(A.checkUrl("https://a.example.com", { approved: ["https://example.com"] })).toEqual({ ok: false, reason: "NOT_APPROVED" });
  });
});

describe("goal parsing", () => {
  const ops = (s: string) => A.parseRequest(s).goals.map((g) => `${g.operation}:${g.resource}`);
  it("splits, removes secrets and asks", () => {
    expect(ops("Register for CS-401 and drop CS301")).toEqual(["REGISTER_COURSE:CS401", "DROP_COURSE:CS301"]);
    const p = A.parseRequest("log in with password: Hunter#22 and register CS401");
    expect(p.text).not.toContain("Hunter"); expect(p.secretsRemoved).toBe(1); expect(p.goals).toHaveLength(1);
    expect(A.parseRequest("register CS401 or CS402").questions[0]).toContain("CS401, CS402");
    expect(A.parseRequest("").questions).toHaveLength(1);
    expect(ops("add Blue Notebook to my cart")).toEqual(["SELECT_ITEM:Blue Notebook"]);
    expect(ops("show the exam timetable")).toEqual(["READ:exam timetable"]);
  });
  it("matches resources exactly", () => {
    expect(A.mentions("CS 401 Machine Learning", "CS401")).toBe(true);
    expect(A.mentions("CS401L Lab", "CS401")).toBe(false);
    expect(A.mentions("XCS401", "CS401")).toBe(false);
  });
});

function nodeSql(): A.SqlDatabase {
  const db = new DatabaseSync(":memory:");
  return { exec: async (s) => { db.exec(s); }, run: async (s, p) => { db.prepare(s).run(...p); }, all: async (s, p) => db.prepare(s).all(...p) as { value: string }[] };
}
const backends: [string, () => Promise<A.Backend>][] = [
  ["memory", async () => new A.MemoryBackend()],
  ["indexeddb", () => A.IndexedDbBackend.open("t", new IDBFactory())],
  ["sqlite", () => A.SqliteBackend.open(nodeSql())],
];
describe.each(backends)("journal on %s", (_n, open) => {
  const op = (id: string, runId = "r1") => ({ operationId: id, runId, goalId: "g1", operation: "REGISTER_COURSE" as const, resource: "CS401", effectKey: "k", fingerprint: "f", evidence: "L1" as const });
  const ready = async (j: A.Journal) => { await j.prepare(op("o1")); await j.transition("o1", "AWAITING_APPROVAL"); await j.approve("o1", "gr", 1000); };
  it("lets only one of two concurrent uses succeed", async () => {
    const j = new A.Journal(await open(), () => 0); await ready(j);
    expect((await Promise.all([j.consume("gr", "o1", "f"), j.consume("gr", "o1", "f")])).sort()).toEqual([false, true]);
  });
  it("rejects a changed fingerprint, an expired grant and a voided grant", async () => {
    let now = 0; const j = new A.Journal(await open(), () => now); await ready(j);
    expect(await j.consume("gr", "o1", "other")).toBe(false);
    now = 1000; expect(await j.consume("gr", "o1", "f")).toBe(false);
    now = 0; await j.voidUnused("r1"); expect(await j.consume("gr", "o1", "f")).toBe(false);
  });
  it("blocks a repeat in another run and keeps unresolved operations", async () => {
    const j = new A.Journal(await open(), () => 0); await ready(j); await j.consume("gr", "o1", "f");
    await expect(j.prepare(op("o2", "r2"))).rejects.toThrow("PENDING_EFFECT");
    expect(await j.deleteRun("r1")).toBe(false);
    await j.transition("o1", "UNKNOWN"); await expect(j.transition("o1", "CANCELLED")).rejects.toThrow("illegal");
    await j.transition("o1", "VERIFIED"); await j.prepare(op("o2", "r2"));
  });
  it("rolls back a failed transaction", async () => {
    const b = await open();
    await expect(b.tx(async (t) => { await t.put("runs", "x", { a: 1 }); throw new Error("stop"); })).rejects.toThrow("stop");
    expect(await b.tx((t) => t.get("runs", "x"))).toBeUndefined();
  });
});

describe("model adapters", () => {
  const input = { goals: [goal], doneGoals: [], valueRefs: [], viewId: "v", page: "p", controlRefs: new Set(["c1"]), feedback: [] };
  const ok = JSON.stringify(prop);
  const replies: Record<A.ProviderId, unknown> = {
    anthropic: { stop_reason: "end_turn", content: [{ type: "thinking", thinking: "" }, { type: "text", text: ok }], usage: { input_tokens: 5, output_tokens: 7 } },
    openai: { choices: [{ finish_reason: "stop", message: { content: ok } }], usage: { total_tokens: 12 } },
    gemini: { candidates: [{ finishReason: "STOP", content: { parts: [{ text: ok }] } }], usageMetadata: { totalTokenCount: 12 } },
    groq: { choices: [{ finish_reason: "stop", message: { content: ok } }], usage: { total_tokens: 12 } },
    compatible: { choices: [{ finish_reason: "stop", message: { content: "```json\n" + ok + "\n```" } }], usage: { total_tokens: 12 } },
  };
  const cfg = (provider: A.ProviderId): A.ModelConfig => ({ provider, model: "m", apiKey: "KEY", ...(provider === "compatible" ? { baseUrl: "https://llm.example.com/v1" } : {}) });
  const never = new AbortController().signal;
  it.each(Object.keys(replies) as A.ProviderId[])("%s meets the contract", async (p) => {
    let seen: [string, RequestInit] | undefined;
    const r = await A.createPlanner(cfg(p), { fetch: async (u, i) => { seen = [u, i]; return Response.json(replies[p]); } }).propose(input, never);
    expect(r).toEqual({ output: prop, tokens: 12 });
    expect(seen![0]).not.toContain("KEY"); expect(seen![1].body as string).not.toContain("KEY"); expect(seen![1].redirect).toBe("error");
  });
  it.each([[401, "AUTH"], [429, "RATE_LIMIT"], [503, "UNAVAILABLE"], [400, "REJECTED"]])("maps %i to %s", async (status, code) => {
    await expect(A.createPlanner(cfg("anthropic"), { waitMs: 0, fetch: async () => new Response("secret detail", { status }) }).propose(input, never)).rejects.toMatchObject({ code });
  });
  it.each([["refusal", "REFUSED"], ["max_tokens", "TRUNCATED"], ["schema_enforcement_failed", "BAD_OUTPUT"]])("stop reason %s is %s", async (stop_reason, code) => {
    await expect(A.createPlanner(cfg("anthropic"), { fetch: async () => Response.json({ stop_reason, content: [] }) }).propose(input, never)).rejects.toMatchObject({ code });
  });
  it("waits for a short rate limit, and reports a long one", async () => {
    let n = 0;
    const short: A.FetchLike = async () => (n++ === 0 ? new Response("", { status: 429, headers: { "retry-after": "0" } }) : Response.json(replies.groq));
    expect((await A.createPlanner(cfg("groq"), { fetch: short }).propose(input, never)).tokens).toBe(12); expect(n).toBe(2);
    await expect(A.createPlanner(cfg("groq"), { fetch: async () => new Response("", { status: 429, headers: { "retry-after": "3600" } }) }).propose(input, never)).rejects.toMatchObject({ code: "RATE_LIMIT", retryAfterMs: 3_600_000 });
  });
  it("times out", async () => {
    const hang: A.FetchLike = (_u, i) => new Promise((_ok, no) => i.signal!.addEventListener("abort", () => no(new Error("abort"))));
    await expect(A.createPlanner(cfg("openai"), { fetch: hang, timeoutMs: 10 }).propose(input, never)).rejects.toMatchObject({ code: "TIMEOUT" });
  });
  it("accepts only safe custom addresses", () => {
    const base = (baseUrl: string) => () => A.providerBase({ provider: "compatible", model: "m", apiKey: "", baseUrl });
    expect(base("http://localhost:11434/v1")()).toBe("http://localhost:11434/v1");
    expect(base("https://llm.example.com:8443/v1")()).toBe("https://llm.example.com:8443/v1");
    for (const bad of ["http://example.com", "https://192.168.1.5", "https://a:b@example.com", ""]) expect(base(bad)).toThrow();
  });
});

describe("review step after a press", async () => {
  const { reviewStep } = await import("../src/core/engine.js");
  const goal = { goalId: "g1", operation: "REGISTER_COURSE", resource: "OE162", constraints: [], dependsOn: [], params: {} } as const;
  const page = (viewId: string, url: string, heading: string, buttons: string[]) => ({
    viewId, url, title: "", headings: [heading], records: [], texts: [], hiddenTexts: [], unsupported: [],
    signals: { login: false, otp: false, captcha: false, payment: false },
    controls: buttons.map((label, i) => ({ ref: `c${i}`, kind: "submit", label, enabled: true, reachable: true, filled: false, required: false, name: "", autocomplete: "", options: [], href: null, recordRef: null, form: null })),
  }) as never;
  it("continues when the next page asks to confirm the same item", () => {
    expect(reviewStep(goal, page("v1", "/e/oe162", "Digital Marketing OE162", ["Register"]), page("v2", "/e/oe162/confirm", "Register: OE162", ["Confirm registration"]))).toBe("Confirm registration");
  });
  it("does not continue for another item, an unchanged page or a page without a final button", () => {
    const before = page("v1", "/e/oe162", "OE162", ["Register"]);
    expect(reviewStep(goal, before, page("v2", "/x", "Register: OE999", ["Confirm registration"]))).toBeNull();
    expect(reviewStep(goal, before, page("v1", "/e/oe162", "OE162", ["Confirm"]))).toBeNull();
    expect(reviewStep(goal, before, page("v2", "/x", "OE162", ["Back"]))).toBeNull();
    expect(reviewStep(goal, null, page("v2", "/x", "OE162", ["Confirm"]))).toBeNull();
  });
});

describe("result shown by the site's record", () => {
  const goal = { goalId: "g1", operation: "UPDATE_PROFILE", resource: "phone number", constraints: [], dependsOn: [], params: { phone: "+91 61732 69797" } } as never;
  const page = (phone: string, banner: string) => ({
    viewId: phone, url: "/profile", title: "", headings: ["Profile"], texts: banner ? [banner] : [], hiddenTexts: [], unsupported: [], controls: [],
    signals: { login: false, otp: false, captcha: false, payment: false },
    records: [{ ref: "r1", heading: "", text: `Phone ${phone}`, cells: { Phone: phone } }],
  }) as never;
  it("counts a change the record now shows", () => {
    expect(A.verifyOutcome(goal, page("+91 90000 11111", ""), page("+91 61732 69797", "Profile updated.")).state).toBe("APPLIED");
  });
  it("does not count a record that already showed it, or a banner alone", () => {
    expect(A.verifyOutcome(goal, page("+91 61732 69797", ""), page("+91 61732 69797", "Profile updated.")).state).toBe("UNCLEAR");
    expect(A.verifyOutcome(goal, page("+91 90000 11111", ""), page("+91 90000 11111", "Profile updated.")).state).toBe("UNCLEAR");
  });
});

describe("confirm page and refused form", async () => {
  const { reviewStep } = await import("../src/core/engine.js");
  const page = (viewId: string, heading: string, buttons: string[], texts: string[] = []) => ({
    viewId, url: `/${viewId}`, title: "", headings: [heading], records: [], texts, hiddenTexts: [], unsupported: [],
    signals: { login: false, otp: false, captcha: false, payment: false },
    controls: buttons.map((label, i) => ({ ref: `c${i}`, kind: "submit", label, enabled: true, reachable: true, filled: false, required: false, name: "", autocomplete: "", options: [], href: null, recordRef: null, form: null })),
  }) as never;
  it("knows the confirm page by the code of the item the press came from, even when the goal is a description", () => {
    const goal = { goalId: "g1", operation: "SUBMIT_FORM", resource: "Among the open electives", constraints: [], dependsOn: [], params: {} } as never;
    expect(reviewStep(goal, page("a", "Psychology of Everyday Life · OE196", ["Sign up"]), page("b", "Sign up: OE196", ["Submit registration"]))).toBe("Submit registration");
    expect(reviewStep(goal, page("a", "Psychology of Everyday Life · OE196", ["Sign up"]), page("b", "Sign up: OE777", ["Submit registration"]))).toBeNull();
  });
  it("reads 'Please give a reason' after a submit as not accepted", () => {
    const goal = { goalId: "g1", operation: "SUBMIT_LEAVE", resource: "on-duty leave", constraints: [], dependsOn: [], params: {} } as never;
    expect(A.verifyOutcome(goal, page("a", "Leave", ["Send"]), page("b", "Leave", ["Send"], ["Please give a reason."])).state).toBe("NOT_APPLIED");
  });
});

describe("seats and clashes on the record", () => {
  const goal = { goalId: "g1", operation: "REGISTER_COURSE", resource: "open elective", constraints: [], dependsOn: [], params: {} } as never;
  const rec = (cells: Record<string, string>) => ({ ref: "r1", heading: "", text: Object.values(cells).join(" "), cells });
  it("reads 'No clash with your current timetable' as no clash, and a named clash as a clash", () => {
    expect(A.prerequisites(goal, {} as never, rec({ "Clash check": "No clash with your current timetable" }))).toEqual({ noClash: true });
    expect(A.prerequisites(goal, {} as never, rec({ "Clash check": "Clashes with CS459 Compiler Design (Wed 16:00)" }))).toEqual({ noClash: false });
    expect(A.prerequisites(goal, {} as never, rec({ "Seats left": "0", Clash: "Yes" }))).toEqual({ seats: false, noClash: false });
  });
});

describe("answer to a reading task", async () => {
  const { readEvidence } = await import("../src/core/engine.js");
  const row = (ref: string, cells: Record<string, string>) => ({ ref, heading: "", text: Object.values(cells).join(" "), cells });
  const snap = (records: ReturnType<typeof row>[]) => ({ records }) as never;
  const goal = (resource: string) => ({ goalId: "g1", operation: "READ", resource, constraints: [], dependsOn: [], params: {} }) as never;
  const electives = Array.from({ length: 30 }, (_, i) => row(`r${i}`, { Code: `OE${100 + i}`, Title: `Course ${i}`, Seats: String(i) }));
  it("lists a table's cited rows for 'the courses', up to 25", () => {
    const r = readEvidence(goal("open electives"), snap(electives), electives.map((x) => x.ref));
    expect(r).toHaveLength(25);
    expect(r[0]).toContain("OE100");
  });
  it("keeps rows that name the item first, as before", () => {
    expect(readEvidence(goal("OE105"), snap(electives), ["r5", "r6"])).toEqual([electives[5]!.text]);
  });
  it("does not accept rows from different tables, or refs the page does not have", () => {
    const mixed = [row("a", { Code: "OE1", Title: "X" }), row("b", { Fee: "Hostel", Amount: "100" })];
    expect(readEvidence(goal("the courses"), snap(mixed), ["a", "b"])).toEqual([]);
    expect(readEvidence(goal("the courses"), snap(electives), ["zz"])).toEqual([]);
  });
});
