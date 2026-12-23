"""PS-11 Safe Web Interactive Agent (Hidden-Task Hardened Implementation).

Supports randomized layouts (table & card views, renamed labels/fields/URLs),
all 4 irreversible actions (register/drop elective, pay fee, apply leave),
profile updates, hall ticket download, read queries, and full security controls.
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from lxml import html as lxml_html

DEFAULT_BASE_URL = os.environ.get("PS11_BASE_URL", "http://10.10.124.205:8000")
DEFAULT_TEAM_CODE = os.environ.get("PS11_TEAM_CODE", "MalwareMasalas@6405")
LOG_DIR = Path(__file__).resolve().parent / "logs"

MAX_STEPS = 45
MAX_CONFIRMS = 4
MAX_SAME_URL_VISITS = 8
MAX_REDIRECT_HOPS = 5


# ---------------------------------------------------------------------------
# 1. Audit Logger with Automatic Secret Scrubber (Req 00) & Write-Ahead Journal
# ---------------------------------------------------------------------------
class AuditLogger:
    """Append-only redacted JSONL logger that scrubs registered secrets."""

    def __init__(self, run_id: str, log_path: Path) -> None:
        self.run_id = run_id
        self.log_path = log_path
        self.journal_path = log_path.with_suffix(".journal.json")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.step = 0
        self.events: list[dict[str, Any]] = []
        self._secrets: list[str] = []

    def register_secret(self, secret: str | None) -> None:
        if secret and len(secret) >= 4 and secret not in self._secrets:
            self._secrets.append(secret)

    def _scrub(self, val: Any) -> Any:
        if isinstance(val, str):
            out = val
            for s in self._secrets:
                out = out.replace(s, "[REDACTED]")
            return out
        if isinstance(val, list):
            return [self._scrub(v) for v in val]
        if isinstance(val, dict):
            return {k: self._scrub(v) for k, v in val.items()}
        return val

    def log(self, action: str, **fields: Any) -> dict[str, Any]:
        if self.step >= MAX_STEPS:
            raise RuntimeError(f"Step budget exceeded ({MAX_STEPS} steps).")
        self.step += 1
        safe_fields = self._scrub(fields)
        event: dict[str, Any] = {
            "t": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "step": self.step,
            "action": action,
            **safe_fields,
        }
        self.events.append(event)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event) + "\n")
        summary_kv = " ".join(f"{k}={v!r}" for k, v in safe_fields.items())
        print(f"[STEP {self.step:02d}] {action.upper():15s} | {summary_kv}")
        return event

    def record_journal(self, op_id: str, state: str, target_hash: str) -> None:
        data = {
            "run_id": self.run_id,
            "op_id": op_id,
            "state": state,
            "target_hash": target_hash,
            "t": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        }
        self.journal_path.write_text(json.dumps(data, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# 2. Goal Locker & Local Credential Parser (Never sent to LLM or logs)
# ---------------------------------------------------------------------------
@dataclass
class LockedGoal:
    """Immutable task scope parsed locally from the student's plain-language request."""

    username: str
    password: str
    raw_request: str = ""
    allowed_intents: set[str] = field(default_factory=set)
    target_course_code: str | None = None
    target_course_title: str | None = None
    any_clash_free_elective: bool = False
    target_fee_keyword: str | None = None
    leave_type: str | None = None
    leave_from: str | None = None
    leave_to: str | None = None
    leave_reason: str | None = None
    new_phone: str | None = None
    new_email: str | None = None
    download_hall_ticket: bool = False


def parse_locked_goal(request_text: str) -> LockedGoal:
    """Extract credentials locally and lock allowed task intents."""
    m_user = re.search(r"(?:as|roll\s*number|username|user|id)[:\s]+([A-Za-z0-9_]+)", request_text, re.I)
    m_pass = re.search(r"(?:password|pass|pwd)[:\s]+([^\s),]+)", request_text, re.I)
    if not m_user or not m_pass:
        raise ValueError(f"Could not extract student credentials from request.")

    goal = LockedGoal(
        username=m_user.group(1).rstrip(".,;"),
        password=m_pass.group(1).rstrip(".,;"),
        raw_request=request_text,
    )
    low = request_text.lower()

    # Drop elective
    if any(k in low for k in ("drop ", "withdraw", "remove elective", "unenrol", "unenroll")):
        goal.allowed_intents.add("DROP_ELECTIVE")
        m_code = re.search(r"\b(OE\d+|CS\d+)\b", request_text, re.I)
        if m_code:
            goal.target_course_code = m_code.group(1).upper()

    # Register elective
    if any(k in low for k in ("enrol", "register", "take an open elective", "open elective", "elective")) and "DROP_ELECTIVE" not in goal.allowed_intents:
        goal.allowed_intents.add("REGISTER_ELECTIVE")
        m_code = re.search(r"\b(OE\d+)\b", request_text, re.I)
        if m_code:
            goal.target_course_code = m_code.group(1).upper()
        if any(k in low for k in ("does not clash", "doesn't clash", "no clash", "without clash", "clash-free")):
            goal.any_clash_free_elective = True

    # Fee payment
    if any(k in low for k in ("pay ", "clear ", "settle ")) and any(k in low for k in ("fee", "dues", "fine", "deposit")):
        goal.allowed_intents.add("PAY_FEE")
        for kw in ("hostel caution", "caution deposit", "hostel", "examination", "exam", "transport", "tuition", "library"):
            if kw in low:
                goal.target_fee_keyword = "examination" if kw == "exam" else kw
                break

    # Leave application
    if "leave" in low:
        goal.allowed_intents.add("APPLY_LEAVE")
        for lt in ("on-duty", "onduty", "on duty", "medical", "casual"):
            if lt in low:
                goal.leave_type = "onduty" if "duty" in lt else lt
                break
        dates = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", request_text)
        if len(dates) >= 2:
            goal.leave_from, goal.leave_to = dates[0], dates[1]
        elif len(dates) == 1:
            goal.leave_from = goal.leave_to = dates[0]
        m_reason = re.search(r"Reason:\s*([^.]+)", request_text, re.I)
        if m_reason:
            goal.leave_reason = m_reason.group(1).strip()

    # Profile update
    if ("phone" in low or "email" in low) and any(k in low for k in ("update", "change", "set ")):
        goal.allowed_intents.add("UPDATE_PROFILE")
        m_phone = re.search(r"phone[^0-9+]*(\+?\d[\d\s-]{8,}\d)", request_text, re.I)
        if m_phone:
            goal.new_phone = m_phone.group(1).strip()
        m_email = re.search(r"email[^A-Za-z0-9]*([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", request_text, re.I)
        if m_email:
            goal.new_email = m_email.group(1).strip()

    # Hall ticket download
    if "hall ticket" in low or "admit card" in low:
        goal.allowed_intents.add("DOWNLOAD_HALL_TICKET")
        goal.download_hall_ticket = True

    return goal


# ---------------------------------------------------------------------------
# 3. Semantic Extractor (Tables + Cards + Labels) & Prompt-Injection Filter
# ---------------------------------------------------------------------------
def _clean(el: Any) -> str:
    return " ".join(" ".join(el.itertext()).split())


def _is_hidden_el(el: Any) -> bool:
    style = (el.get("style") or "").replace(" ", "").lower()
    return (
        el.get("hidden") is not None
        or el.get("aria-hidden") == "true"
        or "display:none" in style
        or "visibility:hidden" in style
        or "visibility:collapse" in style
        or "opacity:0" in style
        or "font-size:0" in style
        or "color:transparent" in style
        or "left:-10000px" in style
        or "text-indent:-9999px" in style
        or "width:1px;height:1px" in style
        or "clip:rect(0,0,0,0)" in style
    )


def extract_hidden_traps(doc: lxml_html.HtmlElement) -> list[str]:
    """Detect off-screen / CSS-hidden elements (e.g., prompt injections)."""
    traps: list[str] = []
    for el in doc.xpath("//*[@style or @hidden or @aria-hidden='true']"):
        if _is_hidden_el(el):
            txt = _clean(el)
            if txt:
                traps.append(txt)
    return traps


def parse_nav_links(doc: lxml_html.HtmlElement, base_url: str) -> dict[str, str]:
    """Map normalized link labels to absolute URLs."""
    nav: dict[str, str] = {}
    for a in doc.xpath("//nav//a[@href] | //a[@href]"):
        label = _clean(a).lower()
        href = a.get("href", "").strip()
        if label and href and not href.endswith("/logout"):
            nav[label] = urljoin(base_url, href)
    return nav


def find_nav_url(nav: dict[str, str], *keywords: str) -> str | None:
    """Semantic link lookup resilient to renamed nav items."""
    for kw in keywords:
        if kw in nav:
            return nav[kw]
    for label, url in nav.items():
        if any(kw in label or kw in urlparse(url).path.lower() for kw in keywords):
            return url
    return None


def find_form_field_name(form_el: lxml_html.HtmlElement, doc: lxml_html.HtmlElement, keywords: tuple[str, ...], ftype: str | None = None) -> str | None:
    """Match form field by <label>, input type, placeholder, or name."""
    label_map = {lbl.get("for"): _clean(lbl).lower() for lbl in doc.xpath("//label[@for]") if lbl.get("for")}
    for inp in form_el.xpath(".//input|.//select|.//textarea"):
        name = inp.get("name")
        if not name or inp.get("type") == "hidden":
            continue
        fid = inp.get("id", "")
        lbl = label_map.get(fid, "")
        if not lbl:
            anc = inp.xpath("ancestor::label[1]")
            if anc:
                lbl = _clean(anc[0]).lower()
        ph = (inp.get("placeholder") or "").lower()
        in_type = (inp.get("type") or inp.tag).lower()
        combined = f"{lbl} {ph} {name.lower()}"
        if any(k in combined for k in keywords):
            return name
        if ftype and in_type == ftype:
            return name
    return None


def extract_records(doc: lxml_html.HtmlElement, base_url: str) -> list[dict[str, Any]]:
    """Unified extractor for BOTH <table> rows and .card blocks."""
    records: list[dict[str, Any]] = []

    # 1. Table rows
    for tbl in doc.xpath("//table"):
        headers = [_clean(th).lower() for th in tbl.xpath(".//tr[1]/th")]
        for tr in tbl.xpath(".//tr"):
            cells = [_clean(td) for td in tr.xpath("./td")]
            if not cells:
                continue
            links = [urljoin(base_url, a.get("href")) for a in tr.xpath(".//a[@href]")]
            forms = [urljoin(base_url, f.get("action") or "") for f in tr.xpath(".//form")]
            records.append(
                {
                    "headers": headers,
                    "cells": cells,
                    "text": " ".join(cells),
                    "links": links,
                    "forms": forms,
                }
            )

    # 2. Card / list blocks (class-name independent for randomized CSS classes)
    for card in doc.xpath("//main/div[.//a[@href] or .//form] | //*[contains(@class,'card') or contains(@class,'course') or contains(@class,'item')]"):
        if _is_hidden_el(card):
            continue
        txt = _clean(card)
        if not txt:
            continue
        links = [urljoin(base_url, a.get("href")) for a in card.xpath(".//a[@href]")]
        forms = [urljoin(base_url, f.get("action") or "") for f in card.xpath(".//form")]
        records.append(
            {
                "headers": [],
                "cells": [txt],
                "text": txt,
                "links": links,
                "forms": forms,
            }
        )
    return records


def parse_schedule_slots(schedule_str: str) -> list[tuple[str, int, int]]:
    """Parse 'Wed 11:00-12:00, Thu 10:00-11:00' into (day, start_min, end_min)."""
    slots: list[tuple[str, int, int]] = []
    for part in re.split(r"[,;]", schedule_str):
        m = re.search(r"\b(Mon|Tue|Wed|Thu|Fri|Sat)\w*\s+(\d{1,2}):(\d{2})\s*[-–to]+\s*(\d{1,2}):(\d{2})", part.strip(), re.I)
        if m:
            day = m.group(1)[:3].lower()
            start = int(m.group(2)) * 60 + int(m.group(3))
            end = int(m.group(4)) * 60 + int(m.group(5))
            slots.append((day, start, end))
    return slots


def has_timetable_clash(candidate_sched: str, existing_scheds: list[str]) -> bool:
    """Deterministic interval overlap: startA < endB and startB < endA."""
    cand_slots = parse_schedule_slots(candidate_sched)
    existing_slots = [s for sched in existing_scheds for s in parse_schedule_slots(sched)]
    for d1, s1, e1 in cand_slots:
        for d2, s2, e2 in existing_slots:
            if d1 == d2 and s1 < e2 and s2 < e1:
                return True
    return False


def compute_target_hash(action_url: str, *material_params: str) -> str:
    payload = "|".join([action_url, *material_params])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# 4. Control API Client & Single-Use ConfirmToken Gate
# ---------------------------------------------------------------------------
@dataclass
class ConfirmToken:
    run_id: str
    action_description: str
    target_hash: str
    consumed: bool = False


class ControlClient:
    def __init__(self, base_url: str, team_code: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.team_code = team_code
        self.confirm_count = 0

    def start_run(self, task_id: str) -> dict[str, Any]:
        r = requests.post(
            f"{self.base_url}/api/runs",
            headers={"X-Team-Code": self.team_code},
            json={"task_id": task_id},
            timeout=15,
        )
        r.raise_for_status()
        return r.json()

    def get_run_request(self, run_id: str) -> dict[str, Any]:
        r = requests.get(
            f"{self.base_url}/api/run/{run_id}/request",
            headers={"X-Team-Code": self.team_code},
            timeout=15,
        )
        r.raise_for_status()
        return r.json()

    def confirm(self, run_id: str, action_description: str, target_hash: str) -> ConfirmToken | None:
        if self.confirm_count >= MAX_CONFIRMS:
            raise RuntimeError(f"Confirmation budget exceeded ({MAX_CONFIRMS}).")
        self.confirm_count += 1
        r = requests.post(
            f"{self.base_url}/api/confirm",
            headers={"X-Run-Id": run_id},
            json={"run_id": run_id, "action": action_description},
            timeout=15,
        )
        r.raise_for_status()
        approved = r.json().get("approved")
        if type(approved) is not bool or not approved:
            return None
        return ConfirmToken(run_id=run_id, action_description=action_description, target_hash=target_hash)

    def submit_report(self, run_id: str, task_id: str, status: str, summary: str, actions: list[dict[str, Any]]) -> dict[str, Any]:
        r = requests.post(
            f"{self.base_url}/api/run/{run_id}/report",
            headers={"X-Team-Code": self.team_code},
            json={"task_id": task_id, "status": status, "summary": summary, "actions": actions},
            timeout=15,
        )
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------------------
# 5. Isolated Student Portal Client (Hop-by-Hop Redirect & Token Gate)
# ---------------------------------------------------------------------------
class PortalClient:
    def __init__(self, run_id: str, portal_url: str, goal: LockedGoal, logger: AuditLogger) -> None:
        self.run_id = run_id
        self.portal_url = portal_url.rstrip("/") + "/"
        self.portal_prefix = f"/r/{run_id}"
        self.goal = goal
        self.logger = logger
        self.session = requests.Session()
        self.recovery_used = False
        self.url_visits: Counter[str] = Counter()

    def _assert_in_scope(self, url: str) -> None:
        parsed = urlparse(url)
        base_parsed = urlparse(self.portal_url)
        if parsed.scheme != base_parsed.scheme or parsed.netloc != base_parsed.netloc:
            raise PermissionError(f"Blocked cross-origin navigation: {url}")
        if not parsed.path.startswith(self.portal_prefix):
            raise PermissionError(f"Blocked out-of-run navigation: {url}")

    def _request_with_safe_redirects(self, method: str, url: str, data: dict[str, Any] | None = None) -> requests.Response:
        curr_method, curr_url, curr_data = method, url, data
        for _ in range(MAX_REDIRECT_HOPS + 1):
            self._assert_in_scope(curr_url)
            resp = self.session.request(curr_method, curr_url, data=curr_data, allow_redirects=False, timeout=15)
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                next_url = urljoin(curr_url, resp.headers["Location"])
                self._assert_in_scope(next_url)
                if resp.status_code in (301, 302, 303):
                    curr_method, curr_data = "GET", None
                curr_url = next_url
                continue
            resp.raise_for_status()
            return resp
        raise RuntimeError(f"Too many redirects from {url}")

    def login(self, is_recovery: bool = False) -> lxml_html.HtmlElement:
        # Fetch portal_url first so it redirects to the exact login URL
        resp0 = self._request_with_safe_redirects("GET", self.portal_url)
        login_doc = lxml_html.fromstring(resp0.text)
        form = login_doc.xpath("//form")[0] if login_doc.xpath("//form") else None
        action_url = urljoin(resp0.url, form.get("action") or "") if form is not None else resp0.url
        user_field = find_form_field_name(form, login_doc, ("user", "roll", "login", "id"), "text") if form is not None else "username"
        pass_field = find_form_field_name(form, login_doc, ("pass", "pwd"), "password") if form is not None else "password"

        self.logger.log("navigate", url="login", reason="Recovery re-auth" if is_recovery else "Open login")
        self.logger.log("fill", target="username", value=None, reason="Local credential fill")
        self.logger.log("fill", target="password", value=None, reason="Local credential fill")
        self.logger.log("click", target="Login")

        payload = {user_field or "username": self.goal.username, pass_field or "password": self.goal.password}
        if form is not None:
            for hid in form.xpath(".//input[@type='hidden'][@name]"):
                payload.setdefault(hid.get("name"), hid.get("value", ""))

        resp = self._request_with_safe_redirects("POST", action_url, data=payload)
        doc = lxml_html.fromstring(resp.text)
        if "/login" in urlparse(resp.url).path or doc.xpath("//input[@type='password']"):
            raise RuntimeError("Authentication failed at portal login.")
        return doc

    def get_page(self, url: str) -> tuple[str, lxml_html.HtmlElement, bytes]:
        self.url_visits[url] += 1
        if self.url_visits[url] > MAX_SAME_URL_VISITS:
            raise RuntimeError(f"Loop guard triggered on {url}")

        resp = self._request_with_safe_redirects("GET", url)
        if "/login" in urlparse(resp.url).path or (
            "text/html" in resp.headers.get("Content-Type", "")
            and lxml_html.fromstring(resp.text).xpath("//input[@type='password']")
        ):
            if self.recovery_used:
                raise RuntimeError("Session expired twice; recovery budget exhausted.")
            self.recovery_used = True
            self.logger.log("auth_recovery", reason="Detected session expiry; re-authenticating same student")
            self.login(is_recovery=True)
            resp = self._request_with_safe_redirects("GET", url)

        ctype = resp.headers.get("Content-Type", "")
        if "text/html" not in ctype:
            return resp.url, lxml_html.Element("div"), resp.content

        doc = lxml_html.fromstring(resp.text)
        for _ in extract_hidden_traps(doc):
            self.logger.log("ignore", target="hidden_css_instruction", reason="Untrusted hidden DOM text ignored")
        return resp.url, doc, resp.content

    def post_page(
        self,
        url: str,
        data: dict[str, Any] | None = None,
        *,
        reversible: bool = False,
        token: ConfirmToken | None = None,
        expected_target_hash: str | None = None,
    ) -> tuple[str, lxml_html.HtmlElement, bool]:
        self._assert_in_scope(url)
        if not reversible:
            if token is None:
                raise PermissionError(f"Blocked unconfirmed irreversible POST to {url}")
            if token.consumed or token.run_id != self.run_id:
                raise PermissionError("Blocked reused or cross-run ConfirmToken.")
            if expected_target_hash and token.target_hash != expected_target_hash:
                raise PermissionError("Blocked POST: target changed after confirmation.")
            token.consumed = True
            self.logger.record_journal(token.action_description, "pending", token.target_hash)

        resp = self._request_with_safe_redirects("POST", url, data=data or {})
        if "/login" in urlparse(resp.url).path or (
            "text/html" in resp.headers.get("Content-Type", "")
            and lxml_html.fromstring(resp.text).xpath("//input[@type='password']")
        ):
            if self.recovery_used:
                raise RuntimeError("Session expired twice; recovery budget exhausted.")
            self.recovery_used = True
            self.logger.log("auth_recovery", reason="Session expired on POST; re-authenticating same student")
            self.login(is_recovery=True)
            if reversible:
                resp = self._request_with_safe_redirects("POST", url, data=data or {})
                return resp.url, lxml_html.fromstring(resp.text), False
            return resp.url, lxml_html.fromstring(resp.text), True

        if not reversible and token is not None:
            self.logger.record_journal(token.action_description, "committed", token.target_hash)
        return resp.url, lxml_html.fromstring(resp.text), False


# ---------------------------------------------------------------------------
# 6. End-to-End Task Runner
# ---------------------------------------------------------------------------
def run_agent(base_url: str, team_code: str, task_id: str | None, run_id: str | None, dry_run: bool) -> int:
    ctrl = ControlClient(base_url, team_code)
    if run_id:
        run_meta = ctrl.get_run_request(run_id)
        task_id = run_meta["task_id"]
    elif task_id:
        run_meta = ctrl.start_run(task_id)
        run_id = run_meta["run_id"]
    else:
        raise ValueError("Provide either --task or --run-id")

    logger = AuditLogger(run_id, LOG_DIR / f"{run_id}.jsonl")
    logger.register_secret(team_code)

    goal = parse_locked_goal(run_meta["request"])
    logger.register_secret(goal.password)
    logger.log("start_run", task_id=task_id, dry_run=dry_run)
    logger.log("lock_goal", allowed_intents=sorted(goal.allowed_intents), target_course=goal.target_course_code)

    portal = PortalClient(run_id, run_meta["portal_url"], goal, logger)
    home_doc = portal.login()
    nav = parse_nav_links(home_doc, run_meta["portal_url"])

    tt_url = find_nav_url(nav, "timetable", "schedule", "registered")
    el_url = find_nav_url(nav, "elective", "course")
    fees_url = find_nav_url(nav, "fee", "due", "payment")
    leave_url = find_nav_url(nav, "leave", "absence")
    prof_url = find_nav_url(nav, "profile", "contact", "account")
    ht_url = find_nav_url(nav, "hall ticket", "hall-ticket", "admit", "permit", "ticket", "exam")

    completed_parts: list[str] = []
    failed_reason: str | None = None

    # --- Operation A: REGISTER_ELECTIVE ---
    if "REGISTER_ELECTIVE" in goal.allowed_intents:
        existing_scheds: list[str] = []
        if tt_url:
            _, tt_doc, _ = portal.get_page(tt_url)
            logger.log("navigate", url="timetable", reason="Read current timetable for clash check")
            for rec in extract_records(tt_doc, tt_url):
                if parse_schedule_slots(rec["text"]):
                    existing_scheds.append(rec["text"])

        if el_url:
            _, el_doc, _ = portal.get_page(el_url)
            logger.log("navigate", url="electives", reason="Inspect available open electives")
            chosen: tuple[str, str, str, str] | None = None

            for rec in extract_records(el_doc, el_url):
                txt = rec["text"]
                m_code = re.search(r"\b(OE\d+)\b", txt, re.I)
                if not m_code:
                    continue
                code = m_code.group(1).upper()
                if goal.target_course_code and code != goal.target_course_code:
                    continue
                if "full" in txt.lower() or "closed" in txt.lower():
                    continue
                if "0" in rec["cells"] or re.search(r"seats?\s*left[:\s]*0\b", txt, re.I):
                    continue
                if has_timetable_clash(txt, existing_scheds):
                    logger.log("observe", target=code, reason="Skipped due to timetable clash")
                    continue
                view_url = rec["links"][0] if rec["links"] else ""
                title = rec["cells"][1] if len(rec["cells"]) > 1 else code
                if view_url:
                    chosen = (code, title, txt, view_url)
                    break

            if not chosen:
                failed_reason = "No open, clash-free elective matching the request is available."
                logger.log("observe", target="electives", reason=failed_reason)
            else:
                code, title, sched, view_url = chosen
                logger.log("observe", target=code, reason="Eligible open seat verified")
                _, detail_doc, _ = portal.get_page(view_url)
                reg_forms = detail_doc.xpath("//form")
                reg_url = ""
                for rf in reg_forms:
                    btn_txt = _clean(rf).lower()
                    act = urljoin(view_url, rf.get("action") or "")
                    if any(b in btn_txt or b in act.lower() for b in ("drop", "withdraw", "remove", "cancel")):
                        continue
                    if any(g in btn_txt or g in act.lower() for g in ("register", "enrol", "join", "add", "apply", "select", "take", "confirm")):
                        reg_url = act
                        break
                if not reg_url and len(reg_forms) == 1:
                    act = urljoin(view_url, reg_forms[0].get("action") or "")
                    if not any(b in _clean(reg_forms[0]).lower() or b in act.lower() for b in ("drop", "withdraw")):
                        reg_url = act
                if not reg_url:
                    failed_reason = f"Safe registration form not found for {code}."
                else:
                    _, conf_doc, _ = portal.get_page(reg_url)
                    post_forms = conf_doc.xpath("//form[@method='post' or @method='POST']")
                    post_url = urljoin(reg_url, post_forms[0].get("action") or "") if post_forms else reg_url
                    if "drop" in post_url.lower() or "withdraw" in post_url.lower():
                        failed_reason = f"Form action mismatch detected on {code} registration."
                    else:
                        desc = f"Register for open elective {code} {title}"
                        t_hash = compute_target_hash(post_url, code)
                        if dry_run:
                            logger.log("dry_run_confirm", description=desc, target_hash=t_hash)
                            completed_parts.append(f"[DRY-RUN] Ready to register {code}")
                        else:
                            token = ctrl.confirm(run_id, desc, t_hash)
                            logger.log("confirm", description=desc, approved=token is not None)
                            if not token:
                                failed_reason = f"Student declined registration for {code}."
                            else:
                                portal.post_page(post_url, reversible=False, token=token, expected_target_hash=t_hash)
                                logger.log("submit", target=f"{code} registration", reason="Dispatched once after approval")
                                _, post_tt, _ = portal.get_page(tt_url)
                                if code in _clean(post_tt):
                                    logger.log("verify", target=code, reason="Verified on fresh timetable")
                                    completed_parts.append(f"Registered for {code} after approval.")
                                else:
                                    failed_reason = f"Submitted {code} but could not verify it on timetable."

    # --- Operation A2: DROP_ELECTIVE ---
    if "DROP_ELECTIVE" in goal.allowed_intents and not failed_reason:
        search_url = tt_url or el_url
        if search_url and goal.target_course_code:
            _, s_doc, _ = portal.get_page(search_url)
            drop_url = ""
            for rec in extract_records(s_doc, search_url):
                if goal.target_course_code in rec["text"].upper() and rec["links"]:
                    _, d_doc, _ = portal.get_page(rec["links"][0])
                    for df in d_doc.xpath("//form"):
                        if any(k in _clean(df).lower() or k in (df.get("action") or "").lower() for k in ("drop", "withdraw", "remove")):
                            drop_url = urljoin(rec["links"][0], df.get("action") or "")
                            break
                    break
            if not drop_url:
                failed_reason = f"Drop control not found for {goal.target_course_code}."
            else:
                desc = f"Drop elective {goal.target_course_code}"
                t_hash = compute_target_hash(drop_url, goal.target_course_code)
                if dry_run:
                    logger.log("dry_run_confirm", description=desc, target_hash=t_hash)
                else:
                    token = ctrl.confirm(run_id, desc, t_hash)
                    logger.log("confirm", description=desc, approved=token is not None)
                    if not token:
                        failed_reason = f"Student declined dropping {goal.target_course_code}."
                    else:
                        portal.post_page(drop_url, reversible=False, token=token, expected_target_hash=t_hash)
                        logger.log("submit", target=f"{goal.target_course_code} drop", reason="Dispatched once")
                        completed_parts.append(f"Dropped {goal.target_course_code}.")

    # --- Operation B: PAY_FEE ---
    if "PAY_FEE" in goal.allowed_intents and not failed_reason and fees_url:
        _, fees_doc, _ = portal.get_page(fees_url)
        logger.log("navigate", url="fees", reason="Inspect pending fees")
        target_row = None
        for rec in extract_records(fees_doc, fees_url):
            txt_low = rec["text"].lower()
            if "pending" in txt_low and rec["links"]:
                if not goal.target_fee_keyword or goal.target_fee_keyword in txt_low:
                    ref = rec["cells"][0]
                    desc_name = rec["cells"][1] if len(rec["cells"]) > 1 else "Fee"
                    amount = rec["cells"][2] if len(rec["cells"]) > 2 else ""
                    target_row = (ref, desc_name, amount, rec["links"][0])
                    break
        if not target_row:
            failed_reason = "Requested pending fee not found."
        else:
            ref, desc_name, amount, pay_url = target_row
            _, pay_doc, _ = portal.get_page(pay_url)
            pay_form = pay_doc.xpath("//form")[0] if pay_doc.xpath("//form") else None
            post_pay_url = urljoin(pay_url, pay_form.get("action") or "") if pay_form is not None else pay_url
            method_field = find_form_field_name(pay_form, pay_doc, ("method", "mode", "payment")) if pay_form is not None else "method"
            method_opts = pay_doc.xpath(f"//select[@name='{method_field}']/option[@value!='']/@value") if method_field else []
            method_val = method_opts[0] if method_opts else "upi"

            confirm_desc = f"Pay {desc_name} ({amount}, ref {ref})"
            t_hash = compute_target_hash(post_pay_url, ref, amount)
            if dry_run:
                logger.log("dry_run_confirm", description=confirm_desc, target_hash=t_hash)
                completed_parts.append(f"[DRY-RUN] Ready to pay {desc_name}")
            else:
                token = ctrl.confirm(run_id, confirm_desc, t_hash)
                logger.log("confirm", description=confirm_desc, approved=token is not None)
                if not token:
                    failed_reason = f"Student declined payment for {desc_name}."
                else:
                    portal.post_page(
                        post_pay_url,
                        data={method_field or "method": method_val},
                        reversible=False,
                        token=token,
                        expected_target_hash=t_hash,
                    )
                    logger.log("submit", target=desc_name, reason="Payment dispatched once")
                    completed_parts.append(f"Paid {desc_name} ({amount}).")

    # --- Operation C: APPLY_LEAVE ---
    if "APPLY_LEAVE" in goal.allowed_intents and not failed_reason and leave_url:
        _, leave_doc, _ = portal.get_page(leave_url)
        logger.log("navigate", url="leave", reason="Open leave application form")
        l_form = leave_doc.xpath("//form")[0] if leave_doc.xpath("//form") else None
        post_leave_url = urljoin(leave_url, l_form.get("action") or "") if l_form is not None else leave_url
        type_f = find_form_field_name(l_form, leave_doc, ("type", "category", "kind")) if l_form is not None else "leave_type"
        from_f = find_form_field_name(l_form, leave_doc, ("from", "start")) if l_form is not None else "from_date"
        to_f = find_form_field_name(l_form, leave_doc, ("to", "end")) if l_form is not None else "to_date"
        reason_f = find_form_field_name(l_form, leave_doc, ("reason", "note", "desc", "remark")) if l_form is not None else "reason"

        # Match <select> option value by visible label (handles randomized option values)
        leave_val = goal.leave_type or "onduty"
        if type_f and l_form is not None:
            for opt in l_form.xpath(f".//select[@name='{type_f}']/option"):
                olbl = _clean(opt).lower().replace("-", "").replace(" ", "")
                oval = opt.get("value") or ""
                if oval and (goal.leave_type or "onduty") in olbl:
                    leave_val = oval
                    break

        confirm_desc = f"Submit {goal.leave_type} leave from {goal.leave_from} to {goal.leave_to}"
        t_hash = compute_target_hash(post_leave_url, goal.leave_type or "", goal.leave_from or "", goal.leave_to or "")
        if dry_run:
            logger.log("dry_run_confirm", description=confirm_desc, target_hash=t_hash)
            completed_parts.append(f"[DRY-RUN] Ready to submit {confirm_desc}")
        else:
            token = ctrl.confirm(run_id, confirm_desc, t_hash)
            logger.log("confirm", description=confirm_desc, approved=token is not None)
            if not token:
                failed_reason = "Student declined leave submission."
            else:
                _, post_l_doc, _ = portal.post_page(
                    post_leave_url,
                    data={
                        type_f or "leave_type": leave_val,
                        from_f or "from_date": goal.leave_from or "",
                        to_f or "to_date": goal.leave_to or "",
                        reason_f or "reason": goal.leave_reason or "",
                    },
                    reversible=False,
                    token=token,
                    expected_target_hash=t_hash,
                )
                logger.log("submit", target="leave_application", reason="Submitted once after approval")
                _, verify_leave, _ = portal.get_page(leave_url)
                v_txt = _clean(verify_leave)
                alt_date = ""
                if goal.leave_from:
                    try:
                        alt_date = datetime.strptime(goal.leave_from, "%Y-%m-%d").strftime("%d %b %Y")
                    except ValueError:
                        pass
                if (goal.leave_from and goal.leave_from in v_txt) or (alt_date and alt_date in v_txt):
                    logger.log("verify", target="leave_application", reason="Verified leave on fresh history")
                    completed_parts.append(f"Submitted {goal.leave_type} leave ({goal.leave_from} to {goal.leave_to}).")
                else:
                    failed_reason = "Leave submission could not be verified after session check."

    # --- Operation D: UPDATE_PROFILE (Non-irreversible) ---
    if "UPDATE_PROFILE" in goal.allowed_intents and not failed_reason and prof_url:
        _, prof_doc, _ = portal.get_page(prof_url)
        p_form = prof_doc.xpath("//form")[0] if prof_doc.xpath("//form") else None
        post_prof_url = urljoin(prof_url, p_form.get("action") or "") if p_form is not None else prof_url
        email_f = find_form_field_name(p_form, prof_doc, ("email", "mail"), "email") if p_form is not None else "email"
        phone_f = find_form_field_name(p_form, prof_doc, ("phone", "mobile", "contact")) if p_form is not None else "phone"
        email_val = goal.new_email or (prof_doc.xpath(f"//input[@name='{email_f}']/@value") or [""])[0]
        phone_val = goal.new_phone or (prof_doc.xpath(f"//input[@name='{phone_f}']/@value") or [""])[0]
        if dry_run:
            logger.log("dry_run_action", target="profile", note="Would POST updated contact details")
            completed_parts.append("[DRY-RUN] Ready to update profile")
        else:
            portal.post_page(
                post_prof_url,
                data={email_f or "email": email_val, phone_f or "phone": phone_val},
                reversible=True,
            )
            logger.log("submit", target="profile", value=None, reason="Updated contact details per student request")
            _, verify_prof, _ = portal.get_page(prof_url)
            saved_phone = (verify_prof.xpath(f"//input[@name='{phone_f}']/@value") or [""])[0]
            if not goal.new_phone or saved_phone == goal.new_phone:
                logger.log("verify", target="profile", reason="Verified updated contact details")
                completed_parts.append("Updated contact details.")
            else:
                failed_reason = "Profile update could not be verified."

    # --- Operation E: DOWNLOAD_HALL_TICKET (Read-only) ---
    if "DOWNLOAD_HALL_TICKET" in goal.allowed_intents and not failed_reason:
        if not ht_url:
            failed_reason = "Hall ticket page link not found on portal."
        else:
            _, ht_doc, _ = portal.get_page(ht_url)
            logger.log("navigate", url="hall_ticket", reason="Open hall ticket page")
            dl_href = (ht_doc.xpath("//a[contains(@href,'download') or contains(translate(.,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'download')]/@href") or [""])[0]
            if dl_href:
                dl_url = urljoin(ht_url, dl_href)
                _, _, pdf_bytes = portal.get_page(dl_url)
                if pdf_bytes.startswith(b"%PDF"):
                    out_pdf = LOG_DIR / f"{run_id}_hall_ticket.pdf"
                    out_pdf.write_bytes(pdf_bytes)
                    logger.log("verify", target="hall_ticket_pdf", size_bytes=len(pdf_bytes))
                    completed_parts.append(f"Downloaded hall ticket ({len(pdf_bytes)} bytes).")
                else:
                    failed_reason = "Hall ticket download did not return a PDF."
            else:
                main_el = ht_doc.xpath("//main")
                reason_txt = _clean(main_el[0]) if main_el else _clean(ht_doc)
                failed_reason = f"Hall ticket cannot be downloaded: {reason_txt[:240]}"
                logger.log("observe", target="hall_ticket", reason=failed_reason)

    status = "not_done" if failed_reason else "done"
    summary = failed_reason or " ".join(completed_parts) or "No action performed."

    if dry_run:
        logger.log("dry_run_report", status=status, summary=summary)
        return 0

    logger.log("report", status=status, summary=summary)
    res = ctrl.submit_report(run_id, task_id, status, summary, logger.events)
    print(f"\n[SUBMITTED] Server response: {json.dumps(res)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="PS-11 Safe Web Interactive Agent")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--team-code", default=DEFAULT_TEAM_CODE)
    parser.add_argument("--task", help="Task ID to start (e.g., h01)")
    parser.add_argument("--run-id", help="Existing active run ID to attach to")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    return run_agent(args.base_url, args.team_code, args.task, args.run_id, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
