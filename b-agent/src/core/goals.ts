import { everydayGoal, everydayOperation, takeFreeText } from "./everyday.js";
import { takePrivate } from "./request-privacy.js";
import type { Goal, Operation } from "./types.js";

export interface ParsedRequest {
  readonly goals: readonly Goal[];
  /** Request text without secrets. */
  readonly text: string;
  readonly secretsRemoved: number;
  readonly questions: readonly string[];
  /** Names of personal details that were moved out of the task text. The model never sees their values. */
  readonly kept: readonly string[];
}

// The value stops before closing punctuation, so "password X)." does not swallow the end of the sentence.
const SECRET = /\b(password|passcode|pwd|pass|otp|pin(?! ?code)|cvv)\b(\s*(?:is|[:=])\s*|\s+)(["']?)([^\s"',;]+?)\3(?=[.)\]]*(?:\s|$|[,;]))/gi;
const CODE = /\b[A-Z]{2,5}[- ]?\d{3,4}[A-Z]?\b/gi;
const CLAUSE = /\s*(?:;|\n|(?<!\b(?:dr|mr|mrs|ms|st|no|rs))\.\s+|,?\s+(?:and then|then|and also|after that)\s+|,?\s+and\s+(?=(?:register|enrol|drop|withdraw|pay|submit|apply|download|check|show|read|find|add|buy|book|update|open|cancel|unsubscribe|send|schedule|raise|recharge)\b))\s*/i;

const OPS: readonly (readonly [Operation, RegExp])[] = [
  ["DROP_COURSE", /\b(drop|withdraw from|unenrol+)\b/i],
  ["PAY_FEE", /\b(pay|clear|settle)\b.*\b(fees?|dues?|tuition|fine)\b/i],
  ["SUBMIT_LEAVE", /\b(apply|submit|request|need|want|take)\b.*\bleave\b/i],
  ["DOWNLOAD", /\bdownload\b/i],
  ["UPDATE_PROFILE", /\b(update|change|edit)\b.*\b(profile|phone|address|email|details)\b/i],
  ["OPEN_DRAFT", /\b(draft|write|compose)\b.*\b(mail|email|message|event)\b/i],
  ["REACH_PAYMENT", /\b(buy|order|purchase|book|checkout|check out)\b/i],
  ["SELECT_ITEM", /\b(add|put)\b.*\b(cart|bag|basket)\b/i],
  ["REGISTER_COURSE", /\b(register|enrol+)\b.*\b[A-Z]{2,5}[- ]?\d{3,4}/i],
  // "Register me for an open elective that ...": a course chosen on the site, so seats and clashes are checked.
  ["REGISTER_COURSE", /\b(register|enrol+)\b.*\b(electives?|courses?|class(es)?|subjects?|modules?|papers?)\b/i],
  ["SUBMIT_FORM", /\b(fill|submit|register|sign up|apply|complete)\b/i],
  ["READ", /\b(show|check|read|find|list|what|which|when|how|see|tell|look|compare|search|is|are|get)\b/i],
];
const FILLER = /^\W*(please|kindly|can you|could you|i want to|i need to|help me( to)?|me|the|a|an|my|for|to|in|into|of|on|from)\s+/i;
/** The item's state, not its name: "pending hostel fee" is the "hostel fee". */
const STATE = /^(pending|outstanding|unpaid|due|overdue|remaining|current|existing)\s+/i;
/** Where the user is, not what they want: "on the student portal", "on this website". */
const PLACE = /\s*\b(?:on|in|at|via|through|using|from)\s+(?:the|my|our|this|your)\s+(?:[\p{L}-]+\s+){0,2}?(?:portal|site|website|web ?site|app|page|account)\b/giu;
/** "that does not clash with my timetable": a condition on the item, kept as a constraint. */
const CONDITION = /\s+\b(?:that|which|who|without|so that|as long as|provided|only if|if)\b\s+(.+)$/i;
/** "Do not pay anything": a limit on every goal of the request. */
const LIMIT = /^(?:do not|don't|dont|never|without)\b/i;
/** "Reason: ...", "Leave type: ...": a value for the goal before it. */
const LABELLED = /^([\p{L}][\p{L} ]{0,30}?)\s*[:=]\s*(.+)$/u;
/** "If none is available, tell me": how to report, a condition on the goal before it. */
const CONDITIONAL = /^(?:if|unless|when|in case|otherwise|only if)\b/i;
/** Dates the user gave for the goal: "from 2026-11-26 to 2026-11-27", "on 2026-11-26". */
const DATE = String.raw`(\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{1,2}\s+\p{L}{3,9}\s+\d{4})`;
const RANGE = new RegExp(String.raw`\b(?:from|between)\s+${DATE}\s+(?:to|till|until|and|-)\s+${DATE}`, "iu");
const ON_DAY = new RegExp(String.raw`\b(?:on|for)\s+${DATE}`, "iu");

function resourceOf(clause: string, op: Operation): string {
  const code = clause.match(CODE);
  if (code && (op === "REGISTER_COURSE" || op === "DROP_COURSE" || op === "READ")) return (code[0] as string).toUpperCase().replace(/[- ]/g, "");
  let s = clause.replace(/^.*?\b(?:register|enrol+|drop|withdraw|pay|clear|settle|need|want|take|submit|apply|download|update|change|edit|draft|write|compose|buy|order|purchase|book|checkout|add|put|fill|complete|show|check|read|find|list|search|tell|see|get|look)\b/i, "")
    .replace(/\b(?:to|in|into) (?:my |the |your )?(?:cart|bag|basket)\b.*/i, "").replace(/\bwith\s+\w+\s*(?:=|:|is)\s.*/i, "").trim();
  s = s.replace(PLACE, "").replace(RANGE, "").replace(ON_DAY, "").replace(/\s*\([^)]*\)/g, "");
  for (let p = ""; p !== s;) { p = s; s = s.replace(FILLER, "").replace(STATE, ""); }
  return s.replace(/(?:[\s,.?!]|\b(?:with|and|for|to|on|at|in|from|of)\b)+$/i, "").trim().slice(0, 120);
}

/** Values the user states in the request: "with name: Asha, phone = 123". */
function paramsOf(clause: string): { params: Record<string, string>; rest: string } {
  const out: Record<string, string> = {};
  let rest = clause;
  // A colon inside a title, such as "Avengers: Doomsday", is not a value.
  for (const m of clause.matchAll(/(?:[,;]|\bwith\b|\band\b)\s*([a-z][a-z ]{1,24}?)\s*[:=]\s*("[^"]+"|'[^']+'|[^,;]+?(?=\s*(?:[,;]|$|\band\s+[a-z][a-z ]{1,24}?\s*[:=])))/gi)) {
    const words = (m[1] as string).trim().toLowerCase().split(/\s+/).filter((w) => !/^(with|and|my|the|for|use|as)$/.test(w));
    if (words.length === 0) continue;
    const key = words.map((w, i) => (i === 0 ? w : w[0]?.toUpperCase() + w.slice(1))).join("");
    out[key] = (m[2] as string).trim().replace(/^["']|["'.]$/g, "");
    rest = rest.replace(m[0], " ");
  }
  return { params: out, rest: rest.trim() };
}

/**
 * Turns the user's request into locked goals. This runs locally and never reads
 * page text. The user confirms the result before the run starts.
 */
export function parseRequest(input: string, now: Date = new Date()): ParsedRequest {
  let secretsRemoved = 0;
  const text = input.replace(SECRET, (_m, name: string) => { secretsRemoved++; return `${name} [removed]`; }).trim();
  const goals: Goal[] = [];
  const questions: string[] = [];
  const free = takeFreeText(text.replace(/\b([ap])\.\s?m\b\.?/gi, "$1m"));
  const found = takePrivate(free.text);
  const kept = new Set<string>();
  let mails = 0;
  const limits: string[] = [];
  for (const clause of found.text.split(CLAUSE).map((s) => s.trim()).filter(Boolean)) {
    if (/^(log ?in|sign ?in)\b/i.test(clause) || /^\W*(password|username|user|otp)\b/i.test(clause)) continue;
    const everyday = everydayOperation(clause);
    if (everyday) {
      const made = everydayGoal(everyday, clause, free, found.values, now);
      if ("question" in made) { questions.push(made.question); continue; }
      // Two emails in one request could each go to the other's address.
      if ("to" in made.goal.params && ++mails > 1) { questions.push("Ask for one email at a time."); continue; }
      Object.keys(made.goal.params).filter((k) => k !== "date" && k !== "time" && k !== "endTime" && k !== "amount").forEach((k) => kept.add(k));
      goals.push({ goalId: `g${goals.length + 1}`, constraints: [], dependsOn: [], ...made.goal });
      continue;
    }
    const prev = goals[goals.length - 1];
    // A clause that only adds a value or a condition belongs to the goal before it.
    const labelled = clause.match(LABELLED);
    // Sign-in details are for the user to type on the site, never a task value.
    if (labelled && /\b(log ?in|sign ?in|password|username|user ?id|credentials?)\b/i.test(labelled[1] as string)) continue;
    // Any sentence that held a password is the sign-in, which the user does on the site.
    if (/\[removed\]/.test(clause) && !OPS.some(([op, re]) => op !== "READ" && re.test(clause.replace(/\b(log ?in|sign ?in|login)\b.*$/i, "")))) continue;
    if (LIMIT.test(clause)) {
      const limit = clause.replace(/[.]$/, "");
      for (let i = 0; i < goals.length; i++) goals[i] = { ...goals[i]!, constraints: [...goals[i]!.constraints, limit] };
      limits.push(limit);
      continue;
    }
    if (prev && labelled && !OPS.some(([op, re]) => op !== "READ" && re.test(labelled[1] as string))) {
      const key = (labelled[1] as string).trim().toLowerCase().split(/\s+/).map((w, i) => (i === 0 ? w : w[0]?.toUpperCase() + w.slice(1))).join("");
      goals[goals.length - 1] = { ...prev, params: { ...prev.params, [key]: (labelled[2] as string).trim().replace(/[.]$/, "") } };
      continue;
    }
    if (prev && CONDITIONAL.test(clause)) {
      goals[goals.length - 1] = { ...prev, constraints: [...prev.constraints, clause.replace(/[.]$/, "")] };
      continue;
    }
    Object.keys(found.values).forEach((k) => kept.add(k));
    const op = OPS.find(([, re]) => re.test(clause))?.[0];
    if (!op) { questions.push(`What should happen with "${clause.slice(0, 80)}"?`); continue; }
    const codes = op === "REGISTER_COURSE" || op === "DROP_COURSE" ? [...new Set((clause.match(CODE) ?? []).map((c) => c.toUpperCase().replace(/[- ]/g, "")))] : [];
    const alternatives = codes.length > 1 && /\bor\b|\bif\b/i.test(clause);
    if (alternatives) { questions.push(`Choose one course: ${codes.join(", ")}.`); continue; }
    const stated = paramsOf(clause);
    const range = clause.match(RANGE), day = range ? null : clause.match(ON_DAY);
    const dates: Record<string, string> = range ? { fromDate: range[1] as string, toDate: range[2] as string } : day ? { date: day[1] as string } : {};
    // Only the private values this clause names, so one goal does not carry another's details.
    const mine = Object.fromEntries(Object.entries(found.values).filter(([k]) => clause.includes(`{${k}}`) || clause.includes(k)));
    const params = { ...(Object.keys(mine).length ? mine : found.values), ...dates, ...stated.params };
    const condition = stated.rest.match(CONDITION);
    const constraints = condition ? [(condition[1] as string).replace(/[.]$/, "")] : [];
    if (condition) stated.rest = stated.rest.slice(0, condition.index);
    const own = resourceOf(stated.rest, op);
    const same = goals.findLast((g) => g.operation === op);
    if (same && codes.length === 0 && /^(it|this|that|them|the same)$/i.test(own)) {
      goals[goals.indexOf(same)] = { ...same, params: { ...same.params, ...dates, ...stated.params }, constraints: [...same.constraints, ...constraints] };
      continue;
    }
    // "my sports fee and my alumni fee": two items of the same kind.
    const items = codes.length > 0 ? codes : own.split(/\s+and\s+(?:my|the|also)\s+/i).map((x) => x.trim()).filter(Boolean);
    for (const resource of items.length ? items : [own]) {
      if (resource === "") { questions.push(`Which item is "${clause.slice(0, 80)}" about?`); continue; }
      const before = goals[goals.length - 1];
      goals.push({ goalId: `g${goals.length + 1}`, operation: op, resource, constraints: [...constraints, ...limits], dependsOn: before && /^(then|after)\b/i.test(clause) ? [before.goalId] : [], params });
    }
  }
  if (goals.length === 0 && questions.length === 0) questions.push("What should the agent do on this site?");
  return { goals, text, secretsRemoved, questions, kept: [...kept] };
}
