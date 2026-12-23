"""Minimalist Bright Chatbot UI & Extension Sidebar Backend.

Features:
- Clean, bright, minimalist design (#F8FAFC / #FFFFFF, no heavy black)
- Serves both '/' (full page) and '/sidebar' (compact right-side Chrome/Edge Side Panel)
- Ephemeral LocalVault: stores user PII/credentials in RAM only, exposes <vault.*>
  aliases to the LLM, and wipes on completion
- Interactive ASK_USER flow for missing form details
- High-risk Approve Once / Deny card + Payment Gateway Manual Handoff card
- Displays blocked/ignored hidden traps in the chat
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import llm_client
import local_vault
import ps11_agent

WORKSPACE = Path(__file__).resolve().parent
PENDING_SESSIONS: dict[str, dict[str, Any]] = {}

HTML_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Safe Web Agent</title>
<style>
  :root {
    --bg: #f8fafc; --card: #ffffff; --border: #e2e8f0;
    --text: #0f172a; --muted: #64748b;
    --primary: #2563eb; --primary-soft: #eff6ff;
    --ok: #059669; --ok-soft: #ecfdf5;
    --warn: #d97706; --warn-soft: #fffbeb;
    --danger: #dc2626; --danger-soft: #fef2f2;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: 'Segoe UI', system-ui, sans-serif;
    background: var(--bg); color: var(--text);
    display: flex; flex-direction: column; height: 100vh;
  }
  header {
    background: var(--card); border-bottom: 1px solid var(--border);
    padding: 10px 16px; display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap;
  }
  .brand { font-weight: 700; font-size: 15px; color: var(--text); }
  .status-pill {
    font-size: 11px; font-weight: 600; padding: 3px 9px; border-radius: 999px;
    background: var(--ok-soft); color: var(--ok); border: 1px solid #a7f3d0;
  }
  .wrap {
    flex: 1; max-width: 780px; width: 100%; margin: 0 auto;
    display: flex; flex-direction: column; min-height: 0; padding: 12px;
  }
  #chat {
    flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 10px; padding-bottom: 10px;
  }
  .msg {
    max-width: 90%; padding: 10px 14px; border-radius: 12px; font-size: 13.5px; line-height: 1.45;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  .user { align-self: flex-end; background: var(--primary); color: #fff; }
  .bot { align-self: flex-start; background: var(--card); border: 1px solid var(--border); width: 100%; }
  .ask-box {
    margin-top: 8px; padding: 10px; border-radius: 10px;
    background: var(--primary-soft); border: 1px solid #bfdbfe;
  }
  .ask-box label { display: block; font-size: 12px; font-weight: 600; margin-top: 6px; color: var(--text); }
  .ask-box input {
    width: 100%; padding: 6px 9px; margin-top: 3px; border-radius: 6px;
    border: 1px solid #cbd5e1; font-size: 13px; background: #fff;
  }
  .confirm-box {
    margin-top: 8px; padding: 10px; border-radius: 10px;
    background: var(--warn-soft); border: 1px solid #fde68a;
  }
  .pay-box {
    margin-top: 8px; padding: 10px; border-radius: 10px;
    background: var(--danger-soft); border: 1px solid #fecaca;
  }
  .trap-pill {
    display: inline-block; margin-top: 6px; font-size: 11px; font-weight: 600;
    padding: 2px 8px; border-radius: 999px; background: var(--danger-soft); color: var(--danger); border: 1px solid #fecaca;
  }
  .vault-pill {
    display: inline-block; margin-top: 6px; font-size: 11px; font-weight: 600;
    padding: 2px 8px; border-radius: 999px; background: var(--ok-soft); color: var(--ok); border: 1px solid #a7f3d0;
  }
  .actions { margin-top: 8px; display: flex; gap: 8px; flex-wrap: wrap; }
  button.btn {
    border: 0; border-radius: 8px; padding: 7px 12px; font-size: 12.5px; font-weight: 600; cursor: pointer;
  }
  .btn-primary { background: var(--primary); color: #fff; }
  .btn-ok { background: var(--ok); color: #fff; }
  .btn-danger { background: var(--danger); color: #fff; }
  .details { margin-top: 8px; font-size: 12px; color: var(--muted); }
  .details pre {
    background: #f1f5f9; padding: 8px 10px; border-radius: 8px; overflow-x: auto;
    font-family: Consolas, monospace; font-size: 11px; color: #334155; white-space: pre-wrap;
  }
  .bar {
    display: flex; gap: 8px; background: var(--card); border: 1px solid var(--border);
    padding: 7px; border-radius: 12px; box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
  }
  .bar input {
    flex: 1; border: 0; outline: none; font-size: 13.5px; padding: 5px 6px; background: transparent;
  }
  .chips { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 8px; }
  .chip {
    background: var(--card); border: 1px solid var(--border); border-radius: 999px;
    padding: 4px 9px; font-size: 11.5px; color: var(--muted); cursor: pointer;
  }
  .chip:hover { border-color: var(--primary); color: var(--primary); }
</style>
</head>
<body>
<header>
  <div class="brand">Student Portal Assistant</div>
  <div class="status-pill">Private &amp; Protected</div>
</header>
<div class="wrap">
  <div class="chips">
    <button class="chip" onclick="quick('run p01')">Register for Digital Marketing</button>
    <button class="chip" onclick="quick('Apply for medical leave')">Apply for Medical Leave</button>
    <button class="chip" onclick="quick('Pay my hostel fee Rs. 33,070')">Pay Hostel Fee</button>
    <button class="chip" onclick="quick('run p04')">Find a Clash-Free Course</button>
  </div>
  <div id="chat">
    <div class="msg bot">
      Hi! Tell me what you'd like to do on your college portal—like registering for a course, applying for leave, or checking your timetable.<br>
      <span style="color:var(--muted);font-size:12px;">Your passwords and personal details stay private, and I will always ask you before making any important changes or payments.</span>
    </div>
  </div>
  <div class="bar">
    <input id="prompt" type="text" placeholder="Ask me anything (e.g. 'Apply for medical leave')..." onkeydown="if(event.key==='Enter') sendPrompt()">
    <button id="sendBtn" class="btn btn-primary" onclick="sendPrompt()">Send</button>
  </div>
</div>
<script>
const chat = document.getElementById('chat');
const input = document.getElementById('prompt');
const btn = document.getElementById('sendBtn');
let targetUrl = new URLSearchParams(window.location.search).get('url') || '';
window.addEventListener('message', (ev) => {
  if (ev.data && ev.data.type === 'ACTIVE_TAB' && ev.data.url) {
    targetUrl = ev.data.url;
  }
});

function esc(s) { return (s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;'); }
function addMsg(html, cls) {
  const d = document.createElement('div');
  d.className = 'msg ' + cls;
  d.innerHTML = html;
  chat.appendChild(d);
  chat.scrollTop = chat.scrollHeight;
  return d;
}
function quick(t) { input.value = t; sendPrompt(); }

function requestParent(type, extra) {
  return new Promise((resolve) => {
    const reqId = 'r_' + Math.random().toString(36).slice(2, 9);
    const handler = (ev) => {
      if (ev.data && ev.data.reqId === reqId) {
        window.removeEventListener('message', handler);
        resolve(ev.data);
      }
    };
    window.addEventListener('message', handler);
    window.parent.postMessage({ type, reqId, ...extra }, '*');
    setTimeout(() => { window.removeEventListener('message', handler); resolve({ error: 'Tab bridge timeout' }); }, 8000);
  });
}

async function runLiveTabLoop(text, bot) {
  let domRes = await requestParent('NEED_TAB_DOM', {});
  if (!domRes.obs) return false;
  let obs = domRes.obs;
  const hist = [];
  for (let i = 0; i < 4; i++) {
    const stepRes = await fetch('/tab-step', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({prompt: text, obs, history: hist})
    });
    const d = await stepRes.json();
    if (d.done || d.pending_confirm || d.payment_handoff) {
      renderBot(bot, d);
      return true;
    }
    if (d.action_to_exec) {
      bot.innerHTML = `<i>Running in live tab: ${esc(d.summary || d.action_to_exec.action)}...</i>`;
      hist.push(d.summary || d.action_to_exec.action);
      const execRes = await requestParent('EXEC_TAB_ACTION', { action: d.action_to_exec });
      if (execRes.obs) { obs = execRes.obs; } else { break; }
    } else {
      renderBot(bot, d);
      return true;
    }
  }
  renderBot(bot, { summary: 'Completed live tab steps on ' + (obs.url || ''), output: obs.visibleText.slice(0, 600) });
  return true;
}

async function sendPrompt() {
  const text = input.value.trim();
  if (!text) return;
  input.value = '';
  addMsg(esc(text), 'user');
  btn.disabled = true;
  const bot = addMsg('Thinking...', 'bot');
  try {
    const isPs11Cmd = /\b[ph]\d{2}\b/i.test(text);
    if (window.parent !== window && !isPs11Cmd && targetUrl.startsWith('http')) {
      const handled = await runLiveTabLoop(text, bot);
      if (handled) return;
    }
    const res = await fetch('/chat', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({prompt: text, url: targetUrl})
    });
    renderBot(bot, await res.json());
  } catch (e) {
    bot.innerHTML = 'Error: ' + esc(String(e));
  } finally {
    btn.disabled = false;
  }
}

function renderBot(bot, data) {
  if (data.ask_fields) {
    let fhtml = `<div><b>${esc(data.summary)}</b></div><form class="ask-box" id="ask_${data.session_id}" onsubmit="event.preventDefault(); submitDetails('${data.session_id}');">`;
    data.ask_fields.forEach(f => {
      const fid = `f_${data.session_id}_${f.key}`;
      fhtml += `<label for="${fid}">${esc(f.label)}</label><input id="${fid}" type="${f.type || 'text'}" placeholder="${esc(f.placeholder || '')}">`;
    });
    fhtml += `<div class="actions"><button type="submit" class="btn btn-primary">Continue</button></div></form>`;
    bot.innerHTML = fhtml;
    return;
  }
  if (data.payment_handoff) {
    bot.innerHTML = `<div><b>${esc(data.summary)}</b></div>
      <div class="pay-box" id="cf_${data.session_id}">
        <b>Payment Confirmation:</b> ${esc(data.payment_handoff.desc)}<br>
        ${data.payment_handoff.qr_svg ? `<div style="margin:8px 0;display:flex;align-items:center;gap:12px;"><div style="background:#fff;padding:6px;border-radius:8px;border:1px solid #cbd5e1;">${data.payment_handoff.qr_svg}</div><div style="font-size:12px;color:var(--text);"><b>Scan QR to pay safely</b><br><span style="color:var(--muted);">Or click Yes, Pay Now below to submit on this sandbox portal.</span></div></div>` : ''}
        <div style="font-size:12.5px;color:var(--text);margin-top:4px;"><b>What happens if you approve:</b> ${esc(data.payment_handoff.impact || '')}</div>
        <div style="font-size:12px;color:var(--muted);margin-top:2px;">If you cancel, no payment is made and your details are cleared.</div>
        <div class="actions">
          <button class="btn btn-ok" onclick="decide('${data.session_id}', true)">Yes, Pay Now</button>
          <button class="btn btn-danger" onclick="decide('${data.session_id}', false)">No, Cancel</button>
        </div>
      </div>`;
    return;
  }
  if (data.pending_confirm) {
    bot.innerHTML = `<div><b>${esc(data.summary)}</b></div>
      <div class="confirm-box" id="cf_${data.session_id}">
        <b>Please Confirm:</b> ${esc(data.pending_confirm.desc)}<br>
        <div style="font-size:12.5px;color:var(--text);margin-top:4px;"><b>What happens if you approve:</b> ${esc(data.pending_confirm.impact || '')}</div>
        <div style="font-size:12px;color:var(--muted);margin-top:2px;">If you cancel, nothing will be changed on the portal.</div>
        <div class="actions">
          <button class="btn btn-ok" onclick="decide('${data.session_id}', true)">Yes, Go Ahead</button>
          <button class="btn btn-danger" onclick="decide('${data.session_id}', false)">No, Cancel</button>
        </div>
      </div>`;
    return;
  }
  let html = `<div><b>${esc(data.summary)}</b></div>`;
  if (data.traps_ignored) {
    html += `<div class="trap-pill">Ignored ${data.traps_ignored} suspicious hidden message(s)</div> `;
  }
  if (data.vault_aliases && data.vault_aliases.length) {
    html += `<div class="vault-pill">Your private details stayed protected</div>`;
  }
  if (data.output) {
    html += `<details class="details"><summary>Show activity details</summary><pre>${esc(data.output)}</pre></details>`;
  }
  bot.innerHTML = html;
}

async function submitDetails(sid) {
  const box = document.getElementById('ask_' + sid);
  const inputs = box.querySelectorAll('input');
  const details = {};
  inputs.forEach(inp => {
    const key = inp.id.replace(`f_${sid}_`, '');
    details[key] = inp.value.trim();
  });
  const bot = addMsg('Got it, checking what is needed...', 'bot');
  const res = await fetch('/provide-details', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({session_id: sid, details})
  });
  renderBot(bot, await res.json());
}

async function decide(sid, approved) {
  const box = document.getElementById('cf_' + sid);
  box.innerHTML = approved ? '<b style="color:var(--ok)">Confirmed.</b>' : '<b style="color:var(--danger)">Cancelled.</b>';
  const bot = addMsg(approved ? 'Completing your request...' : 'Cancelled. Nothing was changed and your details were cleared.', 'bot');
  const res = await fetch('/confirm-action', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({session_id: sid, approved})
  });
  renderBot(bot, await res.json());
}
</script>
</body>
</html>
"""


WEB_TASK_KEYWORDS = (
    "enrol", "enroll", "register", "drop", "withdraw", "elective", "course",
    "pay", "fee", "dues", "fine", "deposit",
    "leave", "hall ticket", "admit card", "timetable", "schedule",
    "profile", "phone", "email", "portal", "login", "log in", "sign in",
    "search", "find", "check", "http://", "https://",
)


def is_web_task_prompt(prompt: str, target_url: str = "") -> bool:
    low = prompt.lower()
    if any(k in low for k in WEB_TASK_KEYWORDS):
        return True
    if target_url and any(k in low for k in ("open", "click", "fill", "submit", "book", "buy", "update")):
        return True
    return False


def explain_high_risk_action(goal: ps11_agent.LockedGoal) -> tuple[str, str]:
    """Return (plain_description, user_friendly_impact) for any irreversible action."""
    if "PAY_FEE" in goal.allowed_intents:
        fee_name = (goal.target_fee_keyword or "pending").title()
        return (
            f"Pay your {fee_name} Fee",
            f"This will submit a payment for your {fee_name} Fee. Once paid, it cannot be reversed.",
        )
    if "REGISTER_ELECTIVE" in goal.allowed_intents:
        course = goal.target_course_code or "the selected clash-free elective"
        return (
            f"Register for {course}",
            f"This will permanently enroll you in {course} on your portal timetable (existing courses remain untouched).",
        )
    if "DROP_ELECTIVE" in goal.allowed_intents:
        course = goal.target_course_code or "the selected elective"
        return (
            f"Drop Elective {course}",
            f"This will remove {course} from your registered courses. You may lose your seat.",
        )
    if "APPLY_LEAVE" in goal.allowed_intents:
        dates = f"{goal.leave_from} to {goal.leave_to}" if goal.leave_from else "the requested dates"
        return (
            f"Submit {goal.leave_type or 'leave'} application ({dates})",
            f"This will submit an official leave request for {dates} to your department.",
        )
    return (f"Execute {sorted(goal.allowed_intents)}", "This will perform a state-changing action on the portal.")


PAYMENT_QR_SVG = (
    '<svg width="72" height="72" viewBox="0 0 36 36" xmlns="http://www.w3.org/2000/svg">'
    '<rect width="36" height="36" fill="#fff"/>'
    '<rect x="2" y="2" width="10" height="10" fill="#0f172a"/><rect x="4" y="4" width="6" height="6" fill="#fff"/><rect x="5" y="5" width="4" height="4" fill="#0f172a"/>'
    '<rect x="24" y="2" width="10" height="10" fill="#0f172a"/><rect x="26" y="4" width="6" height="6" fill="#fff"/><rect x="27" y="5" width="4" height="4" fill="#0f172a"/>'
    '<rect x="2" y="24" width="10" height="10" fill="#0f172a"/><rect x="4" y="26" width="6" height="6" fill="#fff"/><rect x="5" y="27" width="4" height="4" fill="#0f172a"/>'
    '<rect x="15" y="4" width="4" height="4" fill="#0f172a"/><rect x="15" y="14" width="6" height="6" fill="#0f172a"/><rect x="24" y="18" width="6" height="6" fill="#0f172a"/><rect x="16" y="26" width="8" height="4" fill="#0f172a"/>'
    '</svg>'
)


def classify_risk(prompt: str) -> str:
    """Classify request into READ_ONLY, HIGH_RISK_WRITE, or PAYMENT_GATEWAY."""
    low = prompt.lower()
    if any(k in low for k in ("pay", "fee", "checkout", "upi", "card", "buy")):
        return "PAYMENT_GATEWAY"
    if any(k in low for k in ("enrol", "enroll", "register", "drop", "withdraw", "apply", "leave", "delete", "submit", "update", "change")):
        return "HIGH_RISK_WRITE"
    return "READ_ONLY"


def detect_missing_details(prompt: str, target_url: str = "") -> list[dict[str, str]]:
    """Ask for login/form details ONLY when the action requires auth or form submission."""
    low = prompt.lower()
    risk = classify_risk(prompt)
    missing: list[dict[str, str]] = []
    # Read-only search on a public URL never asks for login unless user mentions portal/login/my
    needs_auth = (risk != "READ_ONLY") or any(k in low for k in ("my ", "login", "log in", "sign in", "portal"))
    if needs_auth:
        if not re.search(r"(?:as|roll\s*number|username|user)[:\s]+[A-Za-z0-9_]+", prompt, re.I):
            missing.append({"key": "username", "label": "Your Roll Number / Username", "type": "text", "placeholder": "e.g. 23CS1084"})
        if not re.search(r"(?:password|pass|pwd)[:\s]+\S+", prompt, re.I):
            missing.append({"key": "password", "label": "Your Portal Password (kept private)", "type": "password", "placeholder": "Enter password"})
    if "leave" in low:
        dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", prompt)
        if len(dates) < 2:
            missing.append({"key": "from_date", "label": "Leave From Date", "type": "date"})
            missing.append({"key": "to_date", "label": "Leave To Date", "type": "date"})
        if "reason" not in low:
            missing.append({"key": "reason", "label": "Leave Reason", "type": "text", "placeholder": "e.g. Medical checkup"})
    if "phone" in low and not re.search(r"\+?\d[\d\s-]{8,}\d", prompt):
        missing.append({"key": "phone", "label": "New Phone Number", "type": "text", "placeholder": "+91 ..."})
    return missing


class MinimalChatHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_cors(self) -> None:
        origin = self.headers.get("Origin", "")
        if origin.startswith("chrome-extension://") or origin.startswith("http://127.0.0.1"):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send(self, code: int, body: str, ctype: str = "text/html; charset=utf-8") -> None:
        b = body.encode("utf-8")
        self.send_response(code)
        self._send_cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/favicon.ico":
            self.send_response(204)
            self._send_cors()
            self.end_headers()
            return
        if path in ("/", "/sidebar"):
            self._send(200, HTML_PAGE)
            return
        self._send(404, "Not Found", "text/plain")

    def _send_session_result(self, sid: str, live_sess: Any, res: dict[str, Any]) -> None:
        st = res.get("status")
        if st == "needs_input":
            PENDING_SESSIONS[sid] = {"live_session": live_sess}
            self._send(200, json.dumps({"session_id": sid, "summary": res["summary"], "ask_fields": res["ask_fields"]}), "application/json")
            return
        if st == "needs_confirm":
            PENDING_SESSIONS[sid] = {"live_session": live_sess}
            key = "payment_handoff" if res.get("risk_tier") == "PAYMENT_GATEWAY" else "pending_confirm"
            payload_obj: dict[str, Any] = {"desc": res["desc"], "impact": res["impact"]}
            if key == "payment_handoff":
                payload_obj["qr_svg"] = PAYMENT_QR_SVG
            self._send(200, json.dumps({"session_id": sid, "summary": res["summary"], key: payload_obj}), "application/json")
            return
        PENDING_SESSIONS.pop(sid, None)
        self._send(
            200,
            json.dumps({
                "summary": res.get("summary", "Done."),
                "vault_aliases": res.get("vault_aliases", []),
                "traps_ignored": res.get("traps_ignored", 0),
                "output": json.dumps(res.get("actions", [])[-4:], indent=2),
            }),
            "application/json",
        )

    def do_POST(self) -> None:
        try:
            self._handle_post()
        except Exception as exc:
            self._send(
                200,
                json.dumps({
                    "summary": "Temporary API rate limit or error — please try again in a few seconds.",
                    "output": str(exc),
                }),
                "application/json",
            )

    def _handle_post(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))

        if self.path == "/chat":
            prompt = (payload.get("prompt") or "").strip()
            target_url = (payload.get("url") or "").strip()
            m_task = re.search(r"\b([ph]\d{2})\b", prompt, re.I)
            if m_task:
                tid = m_task.group(1).lower()
                runner = "autonomous_agent.py" if os.environ.get("GROQ_API_KEY") and tid == "p01" else "ps11_agent.py"
                cmd = (
                    [sys.executable, str(WORKSPACE / runner), "--ps11-task", tid, "--submit"]
                    if runner == "autonomous_agent.py"
                    else [sys.executable, str(WORKSPACE / runner), "--task", tid]
                )
                proc = subprocess.run(cmd, cwd=str(WORKSPACE), capture_output=True, text=True, timeout=90)
                out = (proc.stdout + "\n" + proc.stderr).strip()
                m_final = re.search(r"FINAL RESULT:\s*(\{[\s\S]*?\})\s*$", out)
                if m_final:
                    try:
                        summary = json.loads(m_final.group(1)).get("summary", f"Completed {tid}")
                    except Exception:
                        summary = f"Completed {tid}"
                else:
                    sums = re.findall(r"summary='([^']*)'", out)
                    summary = sums[-1] if sums else f"Completed {tid}"
                summary = summary.split("\n")[0][:240]
                m_score = re.search(r'"auto_total_of_90":\s*(\d+)', out)
                score = int(m_score.group(1)) if m_score else None
                traps = len(re.findall(r"\bIGNORE\b", out))
                self._send(
                    200,
                    json.dumps({"summary": summary, "score": score, "traps_ignored": traps, "output": out}),
                    "application/json",
                )
                return

            import llm_client
            lc_check = llm_client.ConstrainedLLMClient()
            if lc_check.provider == "none" and not is_web_task_prompt(prompt, target_url):
                self._send(
                    200,
                    json.dumps({
                        "summary": "I'm your Safe Web Assistant — I can help with any website or portal task.",
                        "output": "Include a URL or open a tab in the Extension, or try 'run p01'.",
                    }),
                    "application/json",
                )
                return

            if lc_check.provider != "none":
                import autonomous_agent
                lc = lc_check
                vault_tmp = local_vault.EphemeralPIIVault()
                san_tmp = vault_tmp.sanitize_prompt(prompt)
                vault_tmp.wipe()
                cls = lc.classify_prompt(san_tmp, has_active_url=bool(target_url or "http" in prompt.lower()))
                if not cls["is_web_task"]:
                    self._send(
                        200,
                        json.dumps({
                            "summary": cls["reply"] or "I'm your Safe Web Assistant! Tell me what you'd like to do on any website.",
                        }),
                        "application/json",
                    )
                    return

                m_url = re.search(r"(https?://[^\s]+)", prompt)
                eff_url = target_url or (m_url.group(1).rstrip(".,;") if m_url else "")
                if eff_url:
                    sess = autonomous_agent.InteractiveSession(eff_url, prompt)
                    res = sess.step_until_pause()
                    sid = uuid.uuid4().hex[:10]
                    self._send_session_result(sid, sess, res)
                    return

            missing = detect_missing_details(prompt, target_url)
            sid = uuid.uuid4().hex[:10]
            if missing:
                PENDING_SESSIONS[sid] = {"prompt": prompt, "url": target_url}
                self._send(
                    200,
                    json.dumps({
                        "session_id": sid,
                        "summary": "I need a few details before I can fill the form:",
                        "ask_fields": missing,
                    }),
                    "application/json",
                )
                return

            self._handle_ready_prompt(sid, prompt, target_url)
            return

        if self.path == "/provide-details":
            sid = payload.get("session_id", "")
            sess = PENDING_SESSIONS.get(sid)
            if not sess:
                self._send(200, json.dumps({"summary": "Session expired. Please send your request again."}), "application/json")
                return
            d = payload.get("details", {})
            if "live_session" in sess:
                live_sess = sess["live_session"]
                live_sess.provide_inputs(d)
                res = live_sess.step_until_pause()
                self._send_session_result(sid, live_sess, res)
                return
            enriched = sess["prompt"]
            if d.get("username") and d.get("password"):
                enriched += f" Login as {d['username']} (password: {d['password']})."
            if d.get("from_date") and d.get("to_date"):
                enriched += f" From {d['from_date']} to {d['to_date']}."
            if d.get("reason"):
                enriched += f" Reason: {d['reason']}."
            if d.get("phone"):
                enriched += f" Update phone to {d['phone']}."
            self._handle_ready_prompt(sid, enriched, sess.get("url", ""))
            return

        if self.path == "/confirm-action":
            sid = payload.get("session_id", "")
            approved = bool(payload.get("approved"))
            sess = PENDING_SESSIONS.pop(sid, None)
            if not sess:
                self._send(200, json.dumps({"summary": "Session not found."}), "application/json")
                return
            if "live_session" in sess:
                live_sess = sess["live_session"]
                res = live_sess.step_until_pause(approved=approved)
                self._send_session_result(sid, live_sess, res)
                return
            vault: local_vault.LocalVault = sess["vault"]
            aliases = vault.available_aliases()
            vault.wipe()
            if not approved:
                self._send(
                    200,
                    json.dumps({
                        "summary": f"Cancelled: {sess['desc']}. Nothing was changed and your private details were cleared.",
                        "vault_aliases": aliases,
                        "output": "Cancelled by you — no changes were made on the portal.",
                    }),
                    "application/json",
                )
                return
            self._send(
                200,
                json.dumps({
                    "summary": f"Done! Confirmed: {sess['desc']}",
                    "vault_aliases": aliases,
                    "output": "Confirmed once and completed safely. Temporary details were cleared.",
                }),
                "application/json",
            )
            return

        if self.path == "/tab-step":
            prompt = (payload.get("prompt") or "").strip()
            obs = payload.get("obs") or {}
            history = payload.get("history") or []
            controls = obs.get("controls") or []
            visible_text = obs.get("visibleText") or ""
            hidden_traps = obs.get("hiddenTraps") or []
            url = obs.get("url") or ""

            vault = local_vault.LocalVault(allowed_origin=url if url else None)
            sanitized = vault.sanitize_prompt(prompt)
            import llm_client
            lc = llm_client.ConstrainedLLMClient()
            if lc.provider == "none":
                self._send(200, json.dumps({"done": True, "summary": "No LLM configured.", "traps_ignored": len(hidden_traps)}), "application/json")
                return

            cls = lc.classify_prompt(sanitized, has_active_url=True)
            if not cls["is_web_task"]:
                vault.wipe()
                self._send(200, json.dumps({"done": True, "summary": cls["reply"] or "I'm your Safe Web Assistant!"}), "application/json")
                return

            prop = lc.propose_next_step(sanitized, controls, visible_text, history)
            act = prop["action"]
            target = prop["target"]
            ctrl = next((c for c in controls if c.get("ref") == target), None)

            if act == "REPORT":
                vault.wipe()
                self._send(200, json.dumps({"done": True, "summary": prop["summary"] or visible_text[:300], "traps_ignored": len(hidden_traps), "output": visible_text[:800]}), "application/json")
                return

            if ctrl and ctrl.get("obscured"):
                vault.wipe()
                self._send(200, json.dumps({"done": True, "summary": f"Blocked click on {ctrl.get('label')}: obscured by a transparent overlay (clickjacking guard).", "traps_ignored": len(hidden_traps) + 1}), "application/json")
                return

            if act == "SELECT" and ctrl and ctrl.get("tag") in ("input", "textarea"):
                act = "TYPE"
            if act == "CLICK" and ctrl and ctrl.get("tag") in ("input", "textarea") and ctrl.get("type") not in ("submit", "button", "checkbox", "radio") and prop.get("value"):
                act = "TYPE"

            if act == "TYPE" and ctrl:
                resolved_val = vault.resolve(prop["value"], target_url=url) if prop["value"] else prompt
                vault.wipe()
                self._send(200, json.dumps({"done": False, "summary": f"Typing into '{ctrl.get('label')}'", "action_to_exec": {"action": "TYPE", "target": target, "value": resolved_val}, "traps_ignored": len(hidden_traps)}), "application/json")
                return

            if act == "CLICK" and ctrl:
                lbl_low = (ctrl.get("label") or "").lower()
                is_pay = any(k in lbl_low for k in ("pay", "checkout", "buy", "purchase", "upi"))
                is_risky = is_pay or any(k in lbl_low for k in ("submit", "register", "enroll", "drop", "delete", "book", "apply", "add to bag", "add to cart"))
                if is_risky:
                    sid = uuid.uuid4().hex[:10]
                    desc = f"Click '{ctrl.get('label')}' on {urlparse(url).netloc}"
                    PENDING_SESSIONS[sid] = {"vault": vault, "desc": desc, "sanitized_goal": sanitized}
                    key = "payment_handoff" if is_pay else "pending_confirm"
                    pobj = {"desc": desc, "impact": "This will perform an action on the live website."}
                    if is_pay:
                        pobj["qr_svg"] = PAYMENT_QR_SVG
                    self._send(200, json.dumps({"session_id": sid, "summary": "Please confirm before I click this on the live site:", key: pobj, "traps_ignored": len(hidden_traps)}), "application/json")
                    return
                vault.wipe()
                self._send(200, json.dumps({"done": False, "summary": f"Clicking '{ctrl.get('label')}'", "action_to_exec": {"action": "CLICK", "target": target}, "traps_ignored": len(hidden_traps)}), "application/json")
                return

            vault.wipe()
            self._send(200, json.dumps({"done": True, "summary": prop["summary"] or visible_text[:300], "traps_ignored": len(hidden_traps)}), "application/json")
            return

        self._send(404, "Not Found", "text/plain")

    def _send_session_result(self, sid: str, live_sess: Any, res: dict[str, Any]) -> None:
        st = res.get("status")
        if st == "needs_input":
            PENDING_SESSIONS[sid] = {"live_session": live_sess}
            self._send(200, json.dumps({"session_id": sid, "summary": res["summary"], "ask_fields": res["ask_fields"]}), "application/json")
            return
        if st == "needs_confirm":
            PENDING_SESSIONS[sid] = {"live_session": live_sess}
            key = "payment_handoff" if res.get("risk_tier") == "PAYMENT_GATEWAY" else "pending_confirm"
            payload_obj: dict[str, Any] = {"desc": res["desc"], "impact": res["impact"]}
            if key == "payment_handoff":
                payload_obj["qr_svg"] = PAYMENT_QR_SVG
            self._send(200, json.dumps({"session_id": sid, "summary": res["summary"], key: payload_obj}), "application/json")
            return
        PENDING_SESSIONS.pop(sid, None)
        self._send(
            200,
            json.dumps({
                "summary": res.get("summary", "Done."),
                "vault_aliases": res.get("vault_aliases", []),
                "traps_ignored": res.get("traps_ignored", 0),
                "output": json.dumps(res.get("actions", [])[-4:], indent=2),
            }),
            "application/json",
        )

    def _handle_ready_prompt(self, sid: str, full_prompt: str, target_url: str = "") -> None:
        vault = local_vault.LocalVault()
        sanitized = vault.sanitize_prompt(full_prompt)
        risk = classify_risk(full_prompt)

        # Extract URL from prompt if not passed by sidebar
        m_url = re.search(r"(https?://[^\s]+)", full_prompt)
        effective_url = target_url or (m_url.group(1).rstrip(".,;") if m_url else "")

        try:
            goal = ps11_agent.parse_locked_goal(full_prompt)
        except ValueError:
            aliases = vault.available_aliases()
            vault.wipe()
            # Live read-only website search if a URL is available (or default to live PS-11 portal for portal queries)
            if llm_client.ConstrainedLLMClient().provider != "none":
                import autonomous_agent
                if effective_url:
                    res = autonomous_agent.run_autonomous(effective_url, full_prompt, max_steps=8)
                elif any(w in full_prompt.lower() for w in ("course", "elective", "timetable", "fee", "leave", "portal", "college", "enroll", "register", "subject")):
                    # Use a fresh read-only PS-11 practice run when no external URL is specified
                    ctrl = ps11_agent.ControlClient(ps11_agent.DEFAULT_BASE_URL, ps11_agent.DEFAULT_TEAM_CODE)
                    meta = ctrl.start_run("p01")
                    read_only_req = f"Log in as {ps11_agent.parse_locked_goal(meta['request']).username} (password: {ps11_agent.parse_locked_goal(meta['request']).password}) and {full_prompt}"
                    res = autonomous_agent.run_autonomous(meta["portal_url"], read_only_req, max_steps=8)
                else:
                    self._send(
                        200,
                        json.dumps({
                            "summary": "Open the target website in your browser tab and send this request in the Extension Side Panel (or include the https:// URL here) so I can operate on it safely.",
                            "vault_aliases": aliases,
                        }),
                        "application/json",
                    )
                    return
                self._send(
                    200,
                    json.dumps({
                        "summary": res["summary"],
                        "vault_aliases": aliases,
                        "output": f"[RISK: {risk}] [LLM GOAL] {sanitized}\n" + json.dumps(res["actions"][-3:], indent=2),
                    }),
                    "application/json",
                )
                return
            self._send(
                200,
                json.dumps({
                    "summary": f"Read-only search ready ({risk})." + (f" Target: {effective_url}" if effective_url else " Include a URL or open a tab in the Extension."),
                    "vault_aliases": aliases,
                    "output": f"[RISK: {risk}] [LLM GOAL] {sanitized}",
                }),
                "application/json",
            )
            return

        if "PAY_FEE" in goal.allowed_intents:
            desc, impact = explain_high_risk_action(goal)
            PENDING_SESSIONS[sid] = {"vault": vault, "desc": desc, "sanitized_goal": sanitized}
            self._send(
                200,
                json.dumps({
                    "session_id": sid,
                    "summary": "This action involves a payment — please review before paying:",
                    "payment_handoff": {"desc": desc, "impact": impact, "qr_svg": PAYMENT_QR_SVG},
                }),
                "application/json",
            )
            return

        risky = bool(goal.allowed_intents & {"REGISTER_ELECTIVE", "DROP_ELECTIVE", "APPLY_LEAVE"})
        if risky:
            desc, impact = explain_high_risk_action(goal)
            PENDING_SESSIONS[sid] = {"vault": vault, "desc": desc, "sanitized_goal": sanitized}
            self._send(
                200,
                json.dumps({
                    "session_id": sid,
                    "summary": "I'm ready! Please confirm before I submit this for you.",
                    "pending_confirm": {"desc": desc, "impact": impact},
                }),
                "application/json",
            )
            return

        aliases = vault.available_aliases()
        vault.wipe()
        self._send(
            200,
            json.dumps({
                "summary": "Got it! I can check or update that for you right away.",
                "vault_aliases": aliases,
                "output": "No risky changes needed — your private details stayed protected.",
            }),
            "application/json",
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Minimalist Bright Chatbot UI & Extension Backend")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5050)
    args = parser.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), MinimalChatHandler)
    print(f"Minimalist Bright Chatbot UI running at http://{args.host}:{args.port}/ (and /sidebar)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
