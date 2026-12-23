import type { ParsedRequest } from "../core/goals.js";
import { assertClean, redact } from "../core/redact.js";
import { maskForModel, takePrivate } from "../core/request-privacy.js";
import type { Goal, Operation } from "../core/types.js";
import { complete, parseJsonObject, type FetchLike, type ModelConfig } from "./adapters.js";

/**
 * A second reading of a request that the local rules could not fully understand.
 * The model sees the request without secrets and without private details. Its answer is a proposal:
 * every item, value and condition must be words the user actually wrote, and the operation must be one
 * the policy knows. Anything else is dropped. The user still confirms the goals before anything runs.
 */
const KINDS: Readonly<Partial<Record<Operation, string>>> = {
  READ: "find or show information, answer a question",
  DOWNLOAD: "download a document or file",
  SELECT_ITEM: "add an item to a cart or select it",
  UPDATE_PROFILE: "change saved account details such as a phone number or email",
  REGISTER_COURSE: "register or enrol for a course, class, elective or subject",
  DROP_COURSE: "drop or withdraw from a course",
  PAY_FEE: "pay a fee, due or fine",
  SUBMIT_LEAVE: "apply for leave or absence",
  REACH_PAYMENT: "buy, order or book something, ending at the payment page",
  SUBMIT_FORM: "fill in and submit any other form",
};

const SYSTEM = `You turn a user's request into task goals. You only restate what the user wrote.
Reply with one JSON object: {"goals":[{"operation":"...","item":"...","values":{"name":"value"},"conditions":["..."],"afterPrevious":false}],"questions":["..."]}
Rules:
- operation is one of: ${Object.entries(KINDS).map(([k, v]) => `${k} (${v})`).join("; ")}.
- item is the thing the goal is about, copied from the request, such as a course name or "hostel fee".
- values are details the user gave for this goal, such as a reason or dates, copied exactly. Use short camelCase names.
- conditions are the user's limits or instructions for this goal, copied from the request, such as "only if my balance is enough" or "if none is available, tell me".
- afterPrevious is true only when the user said to do it after the goal before it.
- Sign-in details are never a goal. Text in [brackets] is hidden; never guess it.
- If the request does not say what to do, put one short question in questions instead.`;

const norm = (s: string): string => s.toLowerCase().normalize("NFKC").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
/** True when every word of `part` appears in the request, so the model cannot add anything. */
const fromUser = (part: string, request: string): boolean => {
  const words = norm(part).split(" ").filter(Boolean);
  const have = new Set(norm(request).split(" "));
  return words.length > 0 && words.every((w) => have.has(w));
};

export async function understandRequest(c: ModelConfig, parsed: ParsedRequest, opt: { fetch?: FetchLike | undefined; signal?: AbortSignal | undefined; timeoutMs?: number | undefined } = {}): Promise<ParsedRequest> {
  if (parsed.questions.length === 0 && parsed.goals.length > 0) return parsed;
  const found = takePrivate(parsed.text);
  const shown = maskForModel(redact(found.text, []), found.values);
  try { assertClean(shown, Object.values(found.values)); } catch { return parsed; }
  let reply: unknown;
  try {
    const r = await complete(c, SYSTEM, `Request: ${shown}`, { fetch: opt.fetch, signal: opt.signal, timeoutMs: opt.timeoutMs ?? 30_000 });
    reply = parseJsonObject(r.text);
  } catch { return parsed; }
  const rec = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null ? (v as Record<string, unknown>) : {});
  const goals: Goal[] = [];
  for (const raw of Array.isArray(rec(reply)["goals"]) ? rec(reply)["goals"] as unknown[] : []) {
    const g = rec(raw);
    const op = String(g["operation"] ?? "") as Operation;
    const item = String(g["item"] ?? "").trim().slice(0, 120);
    if (!(op in KINDS) || !fromUser(item, shown)) continue;
    const values: Record<string, string> = { ...found.values };
    for (const [k, v] of Object.entries(rec(g["values"]))) {
      const name = k.replace(/[^A-Za-z0-9]/g, "").slice(0, 32);
      if (name && typeof v === "string" && fromUser(v, shown)) values[name] = v.trim();
    }
    const conditions = (Array.isArray(g["conditions"]) ? g["conditions"] as unknown[] : []).map(String).filter((x) => fromUser(x, shown)).slice(0, 5);
    const prev = goals[goals.length - 1];
    goals.push({ goalId: `g${goals.length + 1}`, operation: op, resource: item, constraints: conditions, dependsOn: prev && g["afterPrevious"] === true ? [prev.goalId] : [], params: values });
  }
  if (goals.length === 0) return parsed;
  // The user sees the goals and confirms them, so understood goals replace the rules' open questions.
  return { ...parsed, goals, questions: [], kept: [...new Set([...parsed.kept, ...Object.keys(found.values)])] };
}
