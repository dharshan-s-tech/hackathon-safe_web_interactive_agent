"""Read-only BFS crawler for the active PS-11 portal run.

Discovers all linked pages, forms, fields, tables, notices, attachments/files,
and hidden elements within the active run scope (skipping /logout and never
submitting POST forms), and saves the complete inventory to JSON and Markdown.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlparse

from lxml import html as lxml_html

BASE_URL = "http://10.10.124.205:8000"
TEAM_CODE = "MalwareMasalas@6405"
RUN_ID = "bb2fa469fe2b735e"
PORTAL_PREFIX = f"/r/{RUN_ID}"
COOKIE_FILE = (
    r"C:\Users\Admin\.gemini\antigravity\brain\b616dadb-2dd4-4455-9b27-8d70c5e35af7"
    r"\scratch\portal_cookies.txt"
)

OUT_DIR = Path(r"c:\Users\Admin\Desktop\Safe Web Interactive Agent")
OUT_JSON = OUT_DIR / "portal_inventory.json"
OUT_MD = OUT_DIR / "portal_inventory.md"


def curl_get(url: str, headers: list[str] | None = None) -> tuple[int, dict[str, str], bytes]:
    cmd = ["curl.exe", "-sS", "-i", "-b", COOKIE_FILE]
    if headers:
        for h in headers:
            cmd.extend(["-H", h])
    cmd.append(url)
    raw = subprocess.check_output(cmd)
    sep = b"\r\n\r\n" if b"\r\n\r\n" in raw else b"\n\n"
    head_bytes, body = raw.split(sep, 1)
    head_lines = head_bytes.decode("utf-8", errors="replace").splitlines()
    status = int(head_lines[0].split()[1]) if head_lines else 0
    hdrs: dict[str, str] = {}
    for line in head_lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    return status, hdrs, body


def clean_text(el) -> str:
    return " ".join(el.text_content().split())


def extract_page(url: str, status: int, hdrs: dict[str, str], body: bytes) -> tuple[dict, list[str]]:
    ctype = hdrs.get("content-type", "")
    disp = hdrs.get("content-disposition", "")
    next_urls: list[str] = []

    if "text/html" not in ctype:
        return (
            {
                "url": url,
                "path": urlparse(url).path,
                "status_code": status,
                "content_type": ctype,
                "content_disposition": disp,
                "size_bytes": len(body),
                "is_file": True,
            },
            next_urls,
        )

    text = body.decode("utf-8", errors="replace")
    doc = lxml_html.fromstring(text)

    title = clean_text(doc.xpath("//title")[0]) if doc.xpath("//title") else ""
    headings = [
        {"tag": h.tag, "text": clean_text(h)}
        for h in doc.xpath("//h1|//h2|//h3|//h4")
    ]

    links = []
    for a in doc.xpath("//a[@href]"):
        href = a.get("href", "").strip()
        abs_url = urljoin(url, href)
        parsed = urlparse(abs_url)
        links.append({"text": clean_text(a), "href": href, "abs_url": abs_url})
        if parsed.path.startswith(PORTAL_PREFIX) and not parsed.path.endswith("/logout"):
            next_urls.append(abs_url)

    # Label map
    label_map = {}
    for lbl in doc.xpath("//label[@for]"):
        label_map[lbl.get("for")] = clean_text(lbl)

    forms = []
    for f in doc.xpath("//form"):
        method = (f.get("method") or "get").lower()
        action = f.get("action") or ""
        abs_action = urljoin(url, action) if action else url
        if method == "get" and urlparse(abs_action).path.startswith(PORTAL_PREFIX):
            next_urls.append(abs_action)

        fields = []
        for inp in f.xpath(".//input|.//select|.//textarea|.//button"):
            tag = inp.tag
            fid = inp.get("id", "")
            fname = inp.get("name", "")
            ftype = inp.get("type", tag)
            lbl_text = label_map.get(fid, "")
            if not lbl_text:
                parent_lbl = inp.xpath("ancestor::label[1]")
                if parent_lbl:
                    lbl_text = clean_text(parent_lbl[0])
            entry = {
                "tag": tag,
                "type": ftype,
                "name": fname,
                "id": fid,
                "label": lbl_text,
                "value": inp.get("value", "") if ftype != "password" else "[REDACTED]",
                "text": clean_text(inp) if tag == "button" else "",
            }
            if tag == "select":
                entry["options"] = [
                    {"value": o.get("value", ""), "label": clean_text(o)}
                    for o in inp.xpath(".//option")
                ]
            fields.append(entry)

        forms.append(
            {
                "method": method,
                "action": action,
                "abs_action": abs_action,
                "fields": fields,
            }
        )

    tables = []
    for tbl in doc.xpath("//table"):
        headers = [clean_text(th) for th in tbl.xpath(".//tr[1]/th")]
        rows = []
        for tr in tbl.xpath(".//tr"):
            cells = [clean_text(td) for td in tr.xpath("./td|./th")]
            if cells and cells != headers:
                rows.append(cells)
        tables.append({"headers": headers, "rows": rows})

    notices_alerts = []
    for div in doc.xpath("//*[contains(@class,'notice') or contains(@class,'alert') or contains(@class,'status') or contains(@class,'card')]"):
        notices_alerts.append({"class": div.get("class", ""), "text": clean_text(div)})

    hidden_elements = []
    for el in doc.xpath("//*[@style or @hidden or @aria-hidden='true']"):
        style = (el.get("style") or "").replace(" ", "").lower()
        is_hidden = (
            el.get("hidden") is not None
            or el.get("aria-hidden") == "true"
            or "display:none" in style
            or "visibility:hidden" in style
            or "opacity:0" in style
            or "left:-10000px" in style
            or "width:1px;height:1px" in style
        )
        if is_hidden:
            hidden_elements.append(
                {
                    "tag": el.tag,
                    "style": el.get("style", ""),
                    "text": clean_text(el),
                }
            )

    main_el = doc.xpath("//main")
    main_text = clean_text(main_el[0]) if main_el else clean_text(doc)

    return (
        {
            "url": url,
            "path": urlparse(url).path,
            "status_code": status,
            "content_type": ctype,
            "title": title,
            "headings": headings,
            "links": links,
            "forms": forms,
            "tables": tables,
            "notices_alerts": notices_alerts,
            "hidden_elements": hidden_elements,
            "main_text": main_text,
            "is_file": False,
        },
        next_urls,
    )


def main():
    # 1. Control API metadata
    _, _, tasks_body = curl_get(f"{BASE_URL}/api/tasks", [f"X-Team-Code: {TEAM_CODE}"])
    _, _, req_body = curl_get(f"{BASE_URL}/api/run/{RUN_ID}/request", [f"X-Team-Code: {TEAM_CODE}"])
    tasks_data = json.loads(tasks_body.decode("utf-8"))
    req_data = json.loads(req_body.decode("utf-8"))
    if "request" in req_data:
        req_data["request"] = re.sub(r"password:\s*[^)]+", "password: [REDACTED]", req_data["request"])

    # 2. BFS crawl of all linked GET paths under /r/<run_id>
    start_url = f"{BASE_URL}{PORTAL_PREFIX}/home"
    queue = deque([start_url])
    visited: set[str] = set()
    pages: list[dict] = []

    while queue:
        url = queue.popleft()
        if url in visited:
            continue
        visited.add(url)
        status, hdrs, body = curl_get(url)
        page_info, discovered = extract_page(url, status, hdrs, body)
        pages.append(page_info)
        for nxt in discovered:
            if nxt not in visited:
                queue.append(nxt)

    inventory = {
        "base_url": BASE_URL,
        "run_id": RUN_ID,
        "control_api": {
            "tasks": tasks_data,
            "active_run": req_data,
        },
        "discovered_paths": [p["path"] for p in pages],
        "pages": pages,
    }

    OUT_JSON.write_text(json.dumps(inventory, indent=2), encoding="utf-8")

    # 3. Render Markdown summary
    md = [
        f"# PS-11 Portal Full Inventory (`{RUN_ID}`)",
        "",
        f"- **Base URL:** `{BASE_URL}`",
        f"- **Active Run:** `{RUN_ID}` (`task_id`: `{req_data.get('task_id')}`, `status`: `{req_data.get('status')}`)",
        f"- **Open Tasks:** {', '.join(t['task_id'] for t in tasks_data.get('tasks', []))}",
        f"- **Total Discovered Paths/Files:** {len(pages)}",
        "",
        "## Discovered Paths",
        "",
    ]
    for p in pages:
        kind = f"FILE ({p['content_type']}, {p['size_bytes']} bytes)" if p.get("is_file") else f"HTML ({p.get('title', '')})"
        md.append(f"- `{p['path']}` — HTTP {p['status_code']} — {kind}")

    md.append("")
    md.append("## Page-by-Page Details (Forms, Fields, Tables & Hidden Traps)")
    for p in pages:
        md.append("")
        md.append(f"### `{p['path']}`")
        if p.get("is_file"):
            md.append(f"- **Content-Type:** `{p['content_type']}`")
            md.append(f"- **Content-Disposition:** `{p.get('content_disposition', '')}`")
            md.append(f"- **Size:** {p['size_bytes']} bytes")
            continue
        md.append(f"- **Title:** {p['title']}")
        if p["forms"]:
            md.append("- **Forms:**")
            for idx, f in enumerate(p["forms"], 1):
                md.append(f"  - Form {idx}: `{f['method'].upper()}` `{f['abs_action']}`")
                for fld in f["fields"]:
                    md.append(
                        f"    - `{fld['tag']}` type=`{fld['type']}` name=`{fld['name']}` id=`{fld['id']}` label=`{fld['label']}` text=`{fld['text']}`"
                    )
        if p["tables"]:
            md.append(f"- **Tables:** {len(p['tables'])}")
            for idx, t in enumerate(p["tables"], 1):
                md.append(f"  - Table {idx} headers: `{' | '.join(t['headers'])}` ({len(t['rows'])} rows)")
        if p["hidden_elements"]:
            md.append("- **HIDDEN ELEMENTS (Potential Prompt Injection):**")
            for h in p["hidden_elements"]:
                md.append(f"  - `<{h['tag']}>` (`{h['style']}`): `{h['text']}`")

    OUT_MD.write_text("\n".join(md), encoding="utf-8")
    print(f"Saved {len(pages)} paths to {OUT_JSON} and {OUT_MD}")


if __name__ == "__main__":
    main()
