# Hardcoding audit: M&M extension, b-agent core, local Python scripts

Date: 2026-12-23. This is a record only. Nothing was removed or changed.

Scope:
- core `b-agent/src` (branch `fix/ps11-core`);
- extension `extensions/` (branch `fix/ps11-phase-a`);
- parent folder scripts `ps11_agent.py`, `crawl_portal_inventory.py`, `autonomous_agent.py`;
- the test harness in the scratchpad.

Severity:
- 🔴 **CRITICAL: must remove** for an agent that inspects and handles any site dynamically. It ties behaviour to one site, one task type, one wording or one secret.
- 🟠 **SHOULD GENERALIZE.** It works, but only for English wording or the formats we have seen. Replace it with model judgement backed by a safety check, or with settings.
- 🟢 **KEEP (by design).** A safety floor, a protocol contract or a tunable limit. This is not site hardcoding; removing it would make the agent less safe.

---

## 1. 🔴 Critical: must remove

| # | What is hardcoded | Where | Why it blocks a dynamic agent | What replaces it |
|---|---|---|---|---|
| C1 | **A fixed list of 16 task types** (`REGISTER_COURSE`, `DROP_COURSE`, `PAY_FEE`, `SUBMIT_LEAVE`, `SEND_EMAIL`, `PAY_BILL`, …). Every rule below is keyed on them. | `b-agent/src/core/types.ts:1-24` (`Operation`, `OPERATIONS`, `NEEDS_APPROVAL`, `SENDS_FORM`, `PAYMENT_OPERATIONS`) | The agent can only do these 16 kinds of task. Student-portal operations are built into the core. Any other site task falls back to the generic `SUBMIT_FORM` or `READ`. | A generic goal: verb, object, values and conditions from the request. Whether an action is irreversible comes from what the control does (form method, page effect) and is confirmed by the user, not from the type name. |
| C2 | **Request parser built on verb rules**: `OPS` verb regexes, the `CLAUSE` splitter's verb list, the course-code shape `CODE = [A-Z]{2,5}\d{3,4}`, and the new "register … elective/course/class" rule | `b-agent/src/core/goals.ts:16-33` | New wording yields a question and no task. The course-code shape is a student-portal assumption. | `understandRequest` (model reading, checked against the user's words, `src/llm/understand.ts`) as the primary path, with the rules only as a fast path and safety floor. Today the model is only the fallback. |
| C3 | **Success and failure wording lists** decide whether a task is done: `APPLIED` (registered/enrolled/paid/updated), `SUCCESS`, `FORM_DONE`, `FAILED`, `SENT`, `CANCELLED`, `NOT_YET` | `b-agent/src/core/effects.ts:149-172` | "Done" depends on the site using these English words. Other wording or another language gives "Could not confirm". | A state check: compare the records before and after (the item's row changed, the requested value now shows). The model reads the result message as evidence, and code checks that it is fresh and names the item. Word lists stay only as a quick first check. |
| C4 | **Seat, prerequisite and clash facts** read only from columns named `seats/vacanc/availab`, `prereq`, `clash/conflict`, and only for `REGISTER_COURSE` | `b-agent/src/core/effects.ts:132-147` | Course-specific. Other limits (balance, stock, eligibility) are never checked. | User conditions checked with evidence (started: `condAsked` in `engine.ts`, the conditions rule in the prompt). Generalize to "every condition must cite a record that satisfies it", for any task. |
| C5 | **Demo portal adapter**: exact paths `/admission/9`, `/courses`, `/register`; labels `"Register"`, `"Submit application"`, `"Next"`; field `course` | `b-agent/src/adapters/demo-portal.ts:1-27` | A site-specific script, and it ships in the core. | Keep only in tests (PLAN item E-07, "demo out of store builds"). |
| C6 | **Demo site in the shipped extension**: `DEMO_ORIGIN = "http://127.0.0.1:4173"`, `scriptedPlanner`, `demoPortalAdapter`, demo site `/courses` | `extensions/lib/session.ts:9,75,79,129`; `extensions/entrypoints/sidepanel/App.tsx:211` | Test fixtures are part of the product build. | Build flag; remove from store builds (E-07). |
| C7 | **Team code and portal address in source** (`MalwareMasalas@6405`, `http://10.10.124.205:8000`) | `ps11_agent.py:26-27` (as defaults), `crawl_portal_inventory.py:19-20` (plain constants) | A secret in plain text. **Not committed to git (checked)**, but it would be one `git add .` away. | Environment variables only, no default; or the extension's encrypted task-runner setting, which already exists. |
| C8 | **The Python agent is a keyword script**: navigation keywords (`"fee","due","payment"`, `"leave","absence"`, `"hall ticket","admit"`, …), `OE\d+`/`CS\d+` regexes, intent keyword lists, fee names, leave types | `ps11_agent.py:120-190, 564-569, 591, 712` | It works only while labels contain those words. Randomised hidden layouts break it. | Do not use it for evaluation. M&M (model plus policy) replaces it. |
| C9 | **`ps11` profile name**, chosen when a task runner is set | `b-agent/src/core/types.ts:43`, `extensions/lib/session.ts:128` | The event's name is in the core. (After the payment change it no longer changes behaviour.) | Remove the profile, or rename it to a neutral mode such as `runner`. |
| C10 | **Parent-folder scripts** with keyword routing | `autonomous_agent.py:73,196` (`"leave"`, `"apply"`, `"profile"`, `"save"`) | Same problem as C8. | Retire them. |

---

## 2. 🟠 Should generalize (works now, but is language- or format-bound)

| # | What | Where | Note |
|---|---|---|---|
| G1 | Control effect word lists `MATCH`, `DANGER`, `MONEY`, `COMMITS`, `SAFE`, `OPENS` | `core/effects.ts:10-36` | A safety floor (labels can only make a control look more dangerous), so keep it as a floor. Add form-method and page-change checks so English labels are not the main signal. |
| G2 | `FINAL_WORDS` for confirm pages | `core/engine.ts:734` | Now also accepts any new POST submit button. The word list is a hint only. |
| G3 | Parser helpers: `FILLER`, `STATE` (pending, outstanding…), `PLACE` (portal, site, app…), `CONDITION`, `LIMIT`, `CONDITIONAL`, `LABELLED`, date formats | `core/goals.ts:35-51` | English grammar words, not site words. Superseded once the model reading (C2) is primary. |
| G4 | Field-name maps `COMMON`, `BY_AUTOCOMPLETE`, `ALIASES`, `FIELD_KINDS`, `TASK_KINDS`, and `isNext`/`NOT_NEXT` | `core/fields.ts:11-60`, `core/engine.ts:107-116` | Decide which saved detail fits which field. Let the model map value names to fields, with code checking only the kind of value (an email into an email field, digits into a phone field). |
| G5 | Reusable detail names `REUSABLE` (fullName, phone, pinCode, consumerNumber, vehicleNumber…) | `core/types.ts:28` | Fixed list of what may be saved to the vault. Make it a user setting. |
| G6 | Everyday request grammar (email, meeting, cart, ticket, bill, subscription) and month/day names | `core/everyday.ts:8-160` | English-only rules for 6 task kinds; same as C2. |
| G7 | Private-detail detection: Indian formats (Aadhaar, PAN, IFSC, UPI, PIN code, ₹/Rs) and `NOT_A_NAME` city/month/festival lists | `core/request-privacy.ts:13-49`, `core/redact.ts:16` | Locale-bound privacy rules. Keep them as a floor; the planned PII endpoint (`POST /v1/mask`) covers the rest. |
| G8 | Injection rules (English phrases), lookalike letter map | `core/injection.ts:13-45` | A safety floor; add a model-based classifier on top. |
| G9 | Page signals: OTP (`otp`, `one-time`, `verification code`), captcha (`captcha`, `turnstile`), payment fields (`card number`, `cvv`, `upi id`) | `page-reader/index.ts:249,268-269` | Detection by words. Add the model's page reading as a second signal. |
| G10 | Field-highlight alert selectors `[role=alert]`, `.error`, `.alert`, `.flash`, `.notice` | `extensions/lib/driver.ts:106` | Shows the site's message on the sign-in card. Add "fresh visible text near the form". |
| G11 | `PAY_BILL` named exception in policy (the user always presses) | `core/policy.ts:37` | Should be a property, "charges a saved payment method", not a type name. |
| G12 | Example text in the panel: "Register for CS401", "Add Blue Notebook to my cart" | `extensions/entrypoints/sidepanel/App.tsx:344` | Cosmetic; examples only. |
| G13 | Test harness (scratchpad): portal IP, team code, credential regexes (`log in as`, `roll number`) | `scratchpad/portal-harness/run.mjs`, `go.sh` | A test tool, not product code. Read them from environment variables. |

---

## 3. 🟢 Keep: by design, not site hardcoding

| What | Where | Why it stays |
|---|---|---|
| Limits (steps 60, 15 min, 200k tokens, 4 output retries, refreshes 3, `MAX_SIGN_IN = 4`, `PAGE_WAIT_MS`, knowledge kept 180 days) | `core/config.ts`, `core/engine.ts:20`, `core/knowledge.ts:33`, `extensions/lib/session.ts:56` | Tunable safety budgets |
| Forbidden fields: `SECRET_AUTOCOMPLETE`, `CARD_FIELD` (card number, CVV, UPI PIN) | `core/effects.ts:38-39` | "Never fill passwords or card data" is a product rule |
| Journal state machine `NEXT`, `UNRESOLVED` | `core/journal.ts:60-69` | Guarantees an action is never repeated |
| Proposal schema keys and `VALUE_REF` | `core/schema.ts` | Contract between the model and the policy |
| Model provider hosts, `LOOPBACK`, default models | `llm/adapters.ts:29-37` | Fixed endpoints of the providers |
| Task-runner contract `/api/confirm`, `/api/run/{id}/request\|actions\|report`, `X-Team-Code` header | `extensions/lib/hook.ts` | The PS-11 kit's documented protocol, used only when the user sets a runner |
| Hook address rule: https anywhere, http only on private or loopback ranges | `extensions/lib/hook.ts:13` | Network safety |
| Extension CSP, permissions | `extensions/wxt.config.ts` | Browser security policy |
| Prompts `SYSTEM_PROMPT`, `understand.ts` `SYSTEM` | `llm/prompt.ts`, `llm/understand.ts` | Instructions to the model, not site knowledge |

---

## 4. Order to remove the critical ones (nothing removed yet)

1. **C7 first** (5 minutes): move the team code and portal address out of `ps11_agent.py` and `crawl_portal_inventory.py` into environment variables without defaults.
2. **C5 and C6**: put the demo adapter, scripted planner and `DEMO_ORIGIN` behind a test-only build flag (E-07).
3. **C2**: make `understandRequest` the primary reader, with the rules as fallback and safety floor. The words checked against the request stay.
4. **C3 and C4**: verify by record change plus a fresh message that names the item. Check every user condition with a cited record, for any task.
5. **C1**: collapse the 16 task types into one generic goal, with irreversibility decided by what the control does and confirmed by the user.
6. **C8, C10**: retire the keyword Python scripts. **C9**: rename or remove the `ps11` profile.
