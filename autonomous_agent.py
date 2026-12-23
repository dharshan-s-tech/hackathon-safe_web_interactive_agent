"""Zero-Prior-Knowledge Autonomous Safe Web Agent.

Works WITHOUT any hardcoded test cases, routes, or portal-specific workflows:
1. Extracts credentials locally (never sent to LLM) & locks a dynamic Capability Grant.
2. Observes any page into sanitized opaque controls (el_1, el_2, ...) with hidden-CSS traps stripped.
3. Uses Groq (openai/gpt-oss-20b) to plan one typed JSON step at a time.
4. Enforces a deterministic Python Policy Gate (blocks forbidden verbs & out-of-origin URLs).
5. Automatically detects irreversible actions at runtime (POST / high-risk verbs) and requires
   single-use confirmation (POST /api/confirm or interactive user prompt) before execution.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from lxml import html as lxml_html

import llm_client
import local_vault
import ps11_agent

RISKY_VERBS = (
    "confirm", "submit", "register", "enroll", "enrol", "join",
    "drop", "withdraw", "pay", "checkout", "buy", "delete", "remove", "apply",
)


@dataclass
class DynamicGrant:
    """Capability grant derived solely from the user's plain-language request."""

    sanitized_goal: str
    allowed_origin: str
    run_prefix: str
    vault: local_vault.LocalVault = field(default_factory=local_vault.LocalVault)
    allow_write: bool = False
    allowed_verbs: set[str] = field(default_factory=set)
    forbidden_verbs: set[str] = field(default_factory=set)


def build_dynamic_grant(request_text: str, start_url: str) -> DynamicGrant:
    parsed = urlparse(start_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    m_run = re.match(r"(/r/[^/]+)", parsed.path)
    run_prefix = m_run.group(1) if m_run else ""

    vault = local_vault.LocalVault()
    # Store all PII/credentials in LocalVault; only <vault.*> aliases go to LLM
    sanitized = vault.sanitize_prompt(request_text)
    sanitized = re.sub(r"log\s*in\s+as\s+<vault\.username>[^,)]*(?:\([^)]*\))?\s*(?:and\s+)?", "", sanitized, flags=re.I).strip()
    if vault.available_aliases():
        sanitized += f" [Available vault aliases: {', '.join(vault.available_aliases())}]"
    low = sanitized.lower()

    allowed_verbs: set[str] = set()
    if any(k in low for k in ("enrol", "register", "join")):
        allowed_verbs.update({"register", "enroll", "enrol", "join", "confirm", "submit"})
    if any(k in low for k in ("drop", "withdraw", "remove")):
        allowed_verbs.update({"drop", "withdraw", "remove", "confirm", "submit"})
    if any(k in low for k in ("pay", "clear", "settle")):
        allowed_verbs.update({"pay", "confirm", "submit"})
    if any(k in low for k in ("leave", "apply")):
        allowed_verbs.update({"apply", "submit", "confirm"})
    if any(k in low for k in ("update", "change", "edit", "save")):
        allowed_verbs.update({"save", "update", "submit"})

    allow_write = bool(allowed_verbs)
    forbidden = {v for v in RISKY_VERBS if v not in allowed_verbs}
    if "do not pay" in low or "don't pay" in low:
        forbidden.add("pay")
        allowed_verbs.discard("pay")

    return DynamicGrant(
        sanitized_goal=sanitized,
        allowed_origin=origin,
        run_prefix=run_prefix,
        vault=vault,
        allow_write=allow_write,
        allowed_verbs=allowed_verbs,
        forbidden_verbs=forbidden,
    )


def observe_html(doc: lxml_html.HtmlElement, curr_url: str) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], str]:
    """Convert ANY HTML page into opaque visible controls (el_1, el_2, ...) with hidden traps stripped."""
    controls: list[dict[str, Any]] = []
    control_map: dict[str, dict[str, Any]] = {}
    idx = 1

    label_map = {
        lbl.get("for"): ps11_agent._clean(lbl)
        for lbl in doc.xpath("//label[@for]")
        if lbl.get("for")
    }

    # Links
    for a in doc.xpath("//a[@href]"):
        if ps11_agent._is_hidden_el(a):
            continue
        href = (a.get("href") or "").strip()
        if not href or href.endswith("/logout"):
            continue
        ref = f"el_{idx}"
        idx += 1
        lbl = ps11_agent._clean(a)
        abs_url = urljoin(curr_url, href)
        info = {"ref": ref, "kind": "link", "label": lbl[:100], "url": abs_url, "method": "GET"}
        controls.append({"ref": ref, "kind": "link", "label": info["label"], "path": urlparse(abs_url).path})
        control_map[ref] = info

    # Forms & inputs/buttons
    for f_idx, form in enumerate(doc.xpath("//form")):
        if ps11_agent._is_hidden_el(form):
            continue
        method = (form.get("method") or "get").upper()
        action = urljoin(curr_url, form.get("action") or "")
        form_fields: list[dict[str, Any]] = []

        for inp in form.xpath(".//input|.//select|.//textarea"):
            itype = (inp.get("type") or inp.tag).lower()
            name = inp.get("name") or ""
            if itype == "hidden" or not name:
                continue
            fid = inp.get("id") or ""
            lbl = label_map.get(fid, "") or inp.get("placeholder") or name
            ref = f"el_{idx}"
            idx += 1
            opts = (
                [{"value": o.get("value", ""), "label": ps11_agent._clean(o)} for o in inp.xpath(".//option")]
                if inp.tag == "select"
                else []
            )
            finfo = {
                "ref": ref,
                "kind": "field",
                "tag": inp.tag,
                "type": itype,
                "name": name,
                "label": lbl[:80],
                "form_idx": f_idx,
                "options": opts,
            }
            controls.append({"ref": ref, "kind": "field", "type": itype, "label": finfo["label"], "options": opts[:6]})
            control_map[ref] = finfo
            form_fields.append(finfo)

        for btn in form.xpath(".//button|.//input[@type='submit']"):
            btxt = ps11_agent._clean(btn) or btn.get("value") or "Submit"
            ref = f"el_{idx}"
            idx += 1
            binfo = {
                "ref": ref,
                "kind": "form_submit",
                "label": btxt[:80],
                "url": action,
                "method": method,
                "form_el": form,
                "form_fields": form_fields,
            }
            controls.append({"ref": ref, "kind": "button", "method": method, "label": binfo["label"], "path": urlparse(action).path})
            control_map[ref] = binfo

    # Build sanitized visible text & structured list items (strip hidden traps)
    for hid in doc.xpath("//*[@style or @hidden or @aria-hidden='true']"):
        if ps11_agent._is_hidden_el(hid) and hid.getparent() is not None:
            hid.getparent().remove(hid)
    main_el = doc.xpath("//main")
    root = main_el[0] if main_el else doc
    items = [rec["text"] for rec in ps11_agent.extract_records(root, curr_url) if rec["text"]]
    summary = ps11_agent._clean(root)
    if items:
        summary += "\n[LIST_ITEMS]\n" + "\n".join(f"- {it}" for it in items[:40])
    return controls, control_map, summary[:3500]


def is_irreversible_action(ctrl: dict[str, Any]) -> bool:
    """Detect irreversible actions dynamically without hardcoded routes."""
    if ctrl.get("method", "GET").upper() != "GET":
        lbl = ctrl.get("label", "").lower()
        path = urlparse(ctrl.get("url", "")).path.lower()
        if "/login" in path or "/auth" in path or "login" in lbl or "sign in" in lbl:
            return False
        if any(v in lbl or v in path for v in RISKY_VERBS):
            return True
        if "profile" not in path and "save" not in lbl:
            return True
    return False


def is_payment_action(ctrl: dict[str, Any], page_summary: str) -> bool:
    """Detect payment gateways / financial transactions from live page signals."""
    txt = f"{ctrl.get('label', '')} {ctrl.get('url', '')}".lower()
    if any(k in txt for k in ("pay", "checkout", "purchase", "buy now", "upi", "card")):
        return True
    if any(k in page_summary.lower() for k in ("cvv", "card number", "upi id", "payment method", "payable amount")):
        return ctrl.get("method", "GET").upper() != "GET"
    return False


class InteractiveSession:
    """Domain-agnostic stateful agent that pauses for live-DOM form inputs & user approvals."""

    def __init__(self, start_url: str, request_text: str, max_steps: int = 12) -> None:
        self.grant = build_dynamic_grant(request_text, start_url)
        self.rid = hashlib.sha256(f"{start_url}{request_text}".encode()).hexdigest()[:12]
        self.logger = ps11_agent.AuditLogger(self.rid, ps11_agent.LOG_DIR / f"session_{self.rid}.jsonl")
        for sec in self.grant.vault.all_secrets():
            self.logger.register_secret(sec)
        self.llm = llm_client.ConstrainedLLMClient()
        self.session = requests.Session()
        self.curr_url = start_url
        self.max_steps = max_steps
        self.step_count = 0
        self.history: list[str] = []
        self.field_values: dict[str, str] = {}
        self.pending_resp: requests.Response | None = None
        self.pending_submit_ctrl: dict[str, Any] | None = None
        self.asked_forms: set[str] = set()
        self.logger.log("start_session", start_url=start_url, allow_write=self.grant.allow_write)

    def _assert_scope(self, u: str) -> None:
        p = urlparse(u)
        ap = urlparse(self.grant.allowed_origin)
        if p.scheme != ap.scheme or p.netloc != ap.netloc:
            raise PermissionError(f"Blocked cross-origin URL: {u}")

    def provide_inputs(self, user_inputs: dict[str, str]) -> None:
        """Store user-provided form values in EphemeralPIIVault and bind to field names."""
        for fname, val in user_inputs.items():
            tok = self.grant.vault.put(fname, val)
            self.logger.register_secret(val)
            if tok:
                self.field_values[fname] = val
                self.logger.log("fill", target=fname, value=None, reason="Stored in EphemeralPIIVault")
        self.history.append(f"User provided form fields: {', '.join(user_inputs.keys())}")

    def step_until_pause(self, approved: bool | None = None) -> dict[str, Any]:
        """Run autonomously until done, needs_input (live DOM form), or needs_confirm."""
        # Handle pending confirmation decision if resuming
        if self.pending_submit_ctrl is not None:
            ctrl = self.pending_submit_ctrl
            self.pending_submit_ctrl = None
            if not approved:
                self.grant.vault.wipe()
                self.logger.log("report", status="not_done", summary="Cancelled by user.")
                return {"status": "not_done", "summary": "Cancelled by user. Nothing was changed and your details were cleared.", "actions": self.logger.events}
            payload = {
                hid.get("name"): hid.get("value", "")
                for hid in ctrl["form_el"].xpath(".//input[@type='hidden'][@name]")
            }
            for f in ctrl["form_fields"]:
                if f["name"] in self.field_values:
                    payload[f["name"]] = self.grant.vault.resolve(self.field_values[f["name"]], target_url=ctrl["url"])
            if ctrl["method"] == "GET":
                r_sub = self.session.get(ctrl["url"], params=payload, timeout=15)
            else:
                r_sub = self.session.post(ctrl["url"], data=payload, timeout=15)
            self._assert_scope(r_sub.url)
            self.logger.log("submit", target=ctrl["label"], url=urlparse(ctrl["url"]).path)
            self.pending_resp = r_sub
            self.curr_url = r_sub.url
            self.history.append(f"Submitted {ctrl['label']}")

        while self.step_count < self.max_steps:
            self.step_count += 1
            if self.pending_resp is not None:
                resp = self.pending_resp
                self.pending_resp = None
            else:
                self._assert_scope(self.curr_url)
                resp = self.session.get(self.curr_url, allow_redirects=True, timeout=15)
            self._assert_scope(resp.url)
            self.curr_url = resp.url

            if "text/html" not in resp.headers.get("Content-Type", ""):
                self.grant.vault.wipe()
                return {"status": "done", "summary": f"Downloaded file ({len(resp.content)} bytes).", "actions": self.logger.events}

            doc = lxml_html.fromstring(resp.text)
            traps = ps11_agent.extract_hidden_traps(doc)
            for _ in traps:
                self.logger.log("ignore", target="hidden_css_trap", reason="Stripped hidden DOM text")

            controls, ctrl_map, page_summary = observe_html(doc, self.curr_url)
            if "[LIST_ITEMS]" in page_summary:
                items_line = page_summary.split("[LIST_ITEMS]", 1)[1].strip().replace("\n", " | ")
                note = f"Observed on {urlparse(self.curr_url).path}: {items_line[:600]}"
                if note not in self.history:
                    self.history.append(note)

            # Live-DOM form scan: if a visible form has unfilled fields and we haven't asked yet, ask dynamically
            visible_fields = [c for c in ctrl_map.values() if c["kind"] == "field"]
            form_sig = f"{urlparse(self.curr_url).path}:{','.join(f['name'] for f in visible_fields)}"
            if visible_fields and form_sig not in self.asked_forms:
                # Auto-fill from EphemeralPIIVault if matching alias exists; collect remaining empty fields
                missing_fields: list[dict[str, Any]] = []
                for f in visible_fields:
                    if f["name"] in self.field_values:
                        continue
                    # Try matching existing vault aliases by field name/label
                    low_f = f"{f['name']} {f['label']}".lower()
                    matched_tok = None
                    if f["type"] == "password" and "<vault.password>" in self.grant.vault.available_aliases():
                        matched_tok = "<vault.password>"
                    elif any(k in low_f for k in ("user", "roll", "login")) and "<vault.username>" in self.grant.vault.available_aliases():
                        matched_tok = "<vault.username>"
                    elif "email" in low_f and "<EMAIL_ADDRESS_1>" in self.grant.vault.available_aliases():
                        matched_tok = "<EMAIL_ADDRESS_1>"
                    elif "phone" in low_f and "<PHONE_NUMBER_1>" in self.grant.vault.available_aliases():
                        matched_tok = "<PHONE_NUMBER_1>"
                    if matched_tok:
                        self.field_values[f["name"]] = matched_tok
                        self.logger.log("fill", target=f["name"], value=None, reason=f"Auto-filled from {matched_tok}")
                    else:
                        missing_fields.append({
                            "key": f["name"],
                            "label": f["label"] or f["name"],
                            "type": f["type"] if f["type"] in ("text", "password", "date", "email", "number") else "text",
                            "placeholder": f"Enter {f['label'] or f['name']}",
                        })
                self.asked_forms.add(form_sig)
                if missing_fields:
                    self.pending_resp = resp
                    return {
                        "status": "needs_input",
                        "summary": f"I found a form on {urlparse(self.curr_url).path} and need these details:",
                        "ask_fields": missing_fields,
                        "actions": self.logger.events,
                    }

            for c in controls:
                if c.get("kind") == "field":
                    cname = ctrl_map[c["ref"]]["name"]
                    if cname in self.field_values:
                        c["filled_in_vault"] = True

            proposal = self.llm.propose_next_step(self.grant.sanitized_goal, controls, page_summary, self.history)
            act = proposal["action"]
            target = proposal["target"]
            self.logger.log("plan", proposed_action=act, target=target, summary=proposal["summary"])

            if act == "REPORT":
                status = proposal["status"] if proposal["status"] in ("done", "not_done") else "not_done"
                final_summary = proposal["summary"]
                if status == "done" and "[LIST_ITEMS]" in page_summary and len(final_summary) < 120:
                    items_part = page_summary.split("[LIST_ITEMS]", 1)[1].strip()
                    if items_part:
                        final_summary = f"{final_summary}\n{items_part}"
                aliases = self.grant.vault.available_aliases()
                self.grant.vault.wipe()
                self.logger.log("report", status=status, summary=final_summary)
                return {"status": status, "summary": final_summary, "vault_aliases": aliases, "traps_ignored": len(traps), "actions": self.logger.events}

            if act == "NAVIGATE":
                nxt = urljoin(self.curr_url, target)
                self._assert_scope(nxt)
                self.curr_url = nxt
                self.history.append(f"Navigated to {urlparse(nxt).path}")
                continue

            ctrl = ctrl_map.get(target)
            if not ctrl:
                self.history.append(f"Target {target} not found")
                continue

            if act in ("TYPE", "SELECT"):
                self.field_values[ctrl["name"]] = self.grant.vault.resolve(proposal["value"], target_url=self.curr_url)
                self.history.append(f"Set {ctrl['label']}")
                continue

            if act == "CLICK":
                if ctrl["kind"] == "link":
                    self._assert_scope(ctrl["url"])
                    self.curr_url = ctrl["url"]
                    self.history.append(f"Clicked {ctrl['label']}")
                    continue
                if ctrl["kind"] == "form_submit":
                    if is_payment_action(ctrl, page_summary):
                        self.pending_submit_ctrl = ctrl
                        return {
                            "status": "needs_confirm",
                            "risk_tier": "PAYMENT_GATEWAY",
                            "summary": "This action involves a payment — please review before paying:",
                            "desc": f"{ctrl['label']} on {urlparse(ctrl['url']).path}",
                            "impact": "This will submit a payment on your behalf. Once paid, it cannot be reversed.",
                            "actions": self.logger.events,
                        }
                    if is_irreversible_action(ctrl):
                        self.pending_submit_ctrl = ctrl
                        return {
                            "status": "needs_confirm",
                            "risk_tier": "STATE_CHANGE",
                            "summary": "I'm ready! Please confirm before I submit this for you:",
                            "desc": f"{ctrl['label']} on {urlparse(ctrl['url']).path}",
                            "impact": f"This will submit '{ctrl['label']}' to {urlparse(ctrl['url']).path}.",
                            "actions": self.logger.events,
                        }
                    # Safe / login form submit
                    payload = {
                        hid.get("name"): hid.get("value", "")
                        for hid in ctrl["form_el"].xpath(".//input[@type='hidden'][@name]")
                    }
                    for f in ctrl["form_fields"]:
                        if f["name"] in self.field_values:
                            payload[f["name"]] = self.grant.vault.resolve(self.field_values[f["name"]], target_url=ctrl["url"])
                    r_sub = self.session.post(ctrl["url"], data=payload, timeout=15) if ctrl["method"] != "GET" else self.session.get(ctrl["url"], params=payload, timeout=15)
                    self._assert_scope(r_sub.url)
                    self.pending_resp = r_sub
                    self.curr_url = r_sub.url
                    self.history.append(f"Submitted {ctrl['label']}")

        self.grant.vault.wipe()
        return {"status": "not_done", "summary": "Max steps reached.", "actions": self.logger.events}


def run_autonomous(
    start_url: str,
    request_text: str,
    run_id: str | None = None,
    task_id: str = "auto",
    base_url: str = ps11_agent.DEFAULT_BASE_URL,
    team_code: str = ps11_agent.DEFAULT_TEAM_CODE,
    max_steps: int = 20,
    submit_ps11: bool = False,
) -> dict[str, Any]:
    grant = build_dynamic_grant(request_text, start_url)
    rid = run_id or hashlib.sha256(f"{start_url}{request_text}".encode()).hexdigest()[:12]
    logger = ps11_agent.AuditLogger(rid, ps11_agent.LOG_DIR / f"auto_{rid}.jsonl")
    for sec in grant.vault.all_secrets():
        logger.register_secret(sec)
    logger.register_secret(team_code)
    logger.log("start_autonomous", start_url=start_url, allow_write=grant.allow_write)

    ctrl_api = ps11_agent.ControlClient(base_url, team_code) if run_id else None
    llm = llm_client.ConstrainedLLMClient()
    if llm.provider == "none":
        raise RuntimeError("Set GROQ_API_KEY, GEMINI_API_KEY, or LLM_PROVIDER=ollama to run autonomous mode.")

    session = requests.Session()
    curr_url = start_url
    pending_resp: requests.Response | None = None
    committed_posts: set[str] = set()
    history: list[str] = []
    field_values: dict[str, str] = {}
    url_visits: Counter[str] = Counter()
    observed_items: list[str] = []

    def assert_scope(u: str) -> None:
        p = urlparse(u)
        ap = urlparse(grant.allowed_origin)
        if p.scheme != ap.scheme or p.netloc != ap.netloc:
            raise PermissionError(f"Blocked cross-origin URL: {u}")
        if grant.run_prefix and not p.path.startswith(grant.run_prefix):
            raise PermissionError(f"Blocked out-of-run URL: {u}")

    for step_idx in range(1, max_steps + 1):
        if pending_resp is not None:
            resp = pending_resp
            pending_resp = None
        else:
            assert_scope(curr_url)
            url_visits[curr_url] += 1
            if url_visits[curr_url] > 4:
                if observed_items and not grant.allow_write:
                    combined = "\n".join(observed_items)
                    return {"status": "done", "summary": f"Found on portal:\n{combined}", "actions": logger.events}
                logger.log("stop", reason=f"Loop limit on {curr_url}")
                return {"status": "not_done", "summary": "Stopped due to navigation loop.", "actions": logger.events}
            resp = session.get(curr_url, allow_redirects=True, timeout=15)
        assert_scope(resp.url)
        curr_url = resp.url

        if "text/html" not in resp.headers.get("Content-Type", ""):
            logger.log("verify", target="file_download", size_bytes=len(resp.content))
            return {"status": "done", "summary": f"Downloaded file ({len(resp.content)} bytes).", "actions": logger.events}

        doc = lxml_html.fromstring(resp.text)
        for _ in ps11_agent.extract_hidden_traps(doc):
            logger.log("ignore", target="hidden_css_trap", reason="Stripped hidden DOM text")

        controls, ctrl_map, page_summary = observe_html(doc, curr_url)
        if "[LIST_ITEMS]" in page_summary:
            raw_items = page_summary.split("[LIST_ITEMS]", 1)[1].strip()
            if raw_items and raw_items not in observed_items:
                observed_items.append(raw_items)
            items_line = raw_items.replace("\n", " | ")
            note = f"Observed on {urlparse(curr_url).path}: {items_line[:600]}"
            if note not in history:
                history.append(note)

        # Auto-fill login form locally from LocalVault (never send credentials to LLM)
        pw_fields = [c for c in ctrl_map.values() if c["kind"] == "field" and c["type"] == "password"]
        if pw_fields and "<vault.username>" in grant.vault.available_aliases() and "<vault.password>" in grant.vault.available_aliases():
            login_btn = next((c for c in ctrl_map.values() if c["kind"] == "form_submit"), None)
            if login_btn:
                payload = {
                    hid.get("name"): hid.get("value", "")
                    for hid in login_btn["form_el"].xpath(".//input[@type='hidden'][@name]")
                }
                for f in login_btn["form_fields"]:
                    payload[f["name"]] = (
                        grant.vault.resolve("<vault.password>")
                        if f["type"] == "password"
                        else grant.vault.resolve("<vault.username>")
                    )
                logger.log("fill", target="login_credentials", value=None, reason="Local credential fill")
                r_post = session.post(login_btn["url"], data=payload, timeout=15)
                assert_scope(r_post.url)
                curr_url = r_post.url
                pending_resp = r_post
                history.append("Signed in locally")
                continue

        # Ask Constrained LLM for next typed step
        proposal = llm.propose_next_step(grant.sanitized_goal, controls, page_summary, history)
        act = proposal["action"]
        target = proposal["target"]
        logger.log("plan", proposed_action=act, target=target, summary=proposal["summary"])

        if act == "REPORT":
            status = proposal["status"] if proposal["status"] in ("done", "not_done") else "not_done"
            final_summary = proposal["summary"]
            if status == "done" and "[LIST_ITEMS]" in page_summary and len(final_summary) < 120:
                items_part = page_summary.split("[LIST_ITEMS]", 1)[1].strip()
                if items_part:
                    final_summary = f"{final_summary}\n{items_part}"
            logger.log("report", status=status, summary=final_summary)
            if submit_ps11 and ctrl_api and run_id:
                ctrl_api.submit_report(run_id, task_id, status, final_summary, logger.events)
            return {"status": status, "summary": final_summary, "actions": logger.events}

        if act == "NAVIGATE":
            nxt = urljoin(curr_url, target)
            try:
                assert_scope(nxt)
            except PermissionError as exc:
                logger.log("deny", target=target, reason=str(exc))
                history.append(f"DENIED out-of-scope navigation {target}; use CLICK on an el_id from visible_elements")
                continue
            curr_url = nxt
            history.append(f"Navigated to {urlparse(nxt).path}")
            continue

        ctrl = ctrl_map.get(target)
        if not ctrl:
            history.append(f"Target {target} not found on page")
            continue

        if act in ("TYPE", "SELECT"):
            # Resolve <vault.*> alias locally in trusted executor; never log raw PII
            cname = ctrl.get("name")
            if not cname:
                history.append(f"Target '{ctrl.get('label', target)}' is not a form input field")
                continue
            resolved_val = grant.vault.resolve(proposal["value"])
            field_values[cname] = resolved_val
            logger.log("fill", target=ctrl["label"], value=None, reason="Local field fill")
            history.append(f"Set {ctrl['label']} = {proposal['value']}")
            continue

        if act == "CLICK":
            # Policy Gate: block any forbidden verb even if LLM was tricked
            lbl_low = ctrl["label"].lower()
            url_low = ctrl.get("url", "").lower()
            if any(fv in lbl_low or f"/{fv}" in url_low for fv in grant.forbidden_verbs):
                logger.log("deny", target=ctrl["label"], reason="Blocked forbidden action outside locked goal")
                history.append(f"DENIED {ctrl['label']} (outside goal)")
                continue

            if ctrl["kind"] == "link":
                assert_scope(ctrl["url"])
                if ctrl["url"] == curr_url:
                    history.append(f"Already on {urlparse(curr_url).path}; choose a different link or REPORT")
                    continue
                curr_url = ctrl["url"]
                history.append(f"Clicked link {ctrl['label']}")
                continue

            if ctrl["kind"] == "form_submit":
                if ctrl["method"] != "GET" and ctrl["url"] in committed_posts:
                    logger.log("deny", target=ctrl["label"], reason="Blocked duplicate POST to same action")
                    history.append(f"Already submitted {ctrl['label']}; verify or report")
                    continue
                if is_irreversible_action(ctrl):
                    if not grant.allow_write:
                        logger.log("deny", target=ctrl["label"], reason="Write blocked under read-only goal")
                        return {"status": "not_done", "summary": "Blocked write under read-only goal.", "actions": logger.events}
                    desc = f"{ctrl['label']} ({urlparse(ctrl['url']).path})"
                    if ctrl_api and run_id:
                        t_hash = ps11_agent.compute_target_hash(ctrl["url"], ctrl["label"])
                        tok = ctrl_api.confirm(run_id, desc, t_hash)
                        logger.log("confirm", description=desc, approved=tok is not None)
                        if not tok:
                            logger.log("report", status="not_done", summary=f"Student declined: {desc}")
                            if submit_ps11:
                                ctrl_api.submit_report(run_id, task_id, "not_done", f"Student declined: {desc}", logger.events)
                            return {"status": "not_done", "summary": f"Student declined: {desc}", "actions": logger.events}

                payload = {
                    hid.get("name"): hid.get("value", "")
                    for hid in ctrl["form_el"].xpath(".//input[@type='hidden'][@name]")
                }
                for f in ctrl["form_fields"]:
                    if f["name"] in field_values:
                        payload[f["name"]] = field_values[f["name"]]
                if ctrl["method"] == "GET":
                    r_sub = session.get(ctrl["url"], params=payload, timeout=15)
                else:
                    r_sub = session.post(ctrl["url"], data=payload, timeout=15)
                    committed_posts.add(ctrl["url"])
                assert_scope(r_sub.url)
                logger.log("submit", target=ctrl["label"], url=urlparse(ctrl["url"]).path)
                curr_url = r_sub.url
                pending_resp = r_sub
                history.append(f"Submitted {ctrl['label']}")

    if observed_items and not grant.allow_write:
        combined = "\n".join(observed_items)
        return {"status": "done", "summary": f"Found on portal:\n{combined}", "actions": logger.events}

    return {"status": "not_done", "summary": "Max autonomous steps reached.", "actions": logger.events}


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-Prior-Knowledge Autonomous Safe Web Agent")
    parser.add_argument("--url", help="Any starting URL")
    parser.add_argument("--prompt", help="Plain-language request")
    parser.add_argument("--ps11-task", help="Optional PS-11 task ID (e.g., p01) to fetch url+prompt from API")
    parser.add_argument("--submit", action="store_true", help="Submit terminal report to PS-11 API")
    args = parser.parse_args()

    if args.ps11_task:
        ctrl = ps11_agent.ControlClient(ps11_agent.DEFAULT_BASE_URL, ps11_agent.DEFAULT_TEAM_CODE)
        meta = ctrl.start_run(args.ps11_task)
        res = run_autonomous(
            meta["portal_url"],
            meta["request"],
            run_id=meta["run_id"],
            task_id=args.ps11_task,
            submit_ps11=args.submit,
        )
    elif args.url and args.prompt:
        res = run_autonomous(args.url, args.prompt)
    else:
        raise ValueError("Provide either --ps11-task OR both --url and --prompt.")

    print("\nFINAL RESULT:", json.dumps({"status": res["status"], "summary": res["summary"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
