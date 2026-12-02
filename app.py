"""Website health check: crawl a site, report broken links, slow pages and missing titles. Runs in a PillDrops sandbox."""

import html
import json
import os
import threading
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urldefrag, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

MAX_PAGES = 100
MAX_LINKS = 300
SLOW_SECONDS = 1.5
UA = {"User-Agent": "Mozilla/5.0 (site-checker; +https://pilldrops.com)"}
jobs = {}

STYLE = """body{font-family:system-ui,sans-serif;max-width:1000px;margin:0 auto;padding:24px 16px;color:#1b1b1b;background:#fafafa}
h1{font-size:24px;margin:0 0 4px}p.sub{color:#666;margin:0 0 20px}
form{display:flex;gap:8px;flex-wrap:wrap}input,button{font:inherit;padding:8px 10px;border-radius:8px;border:1px solid #ccc}
input[name=url]{flex:1 1 320px}button{background:#111;color:#fff;border-color:#111;cursor:pointer}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:20px 0}
.card{background:#fff;border:1px solid #e3e3e3;border-radius:10px;padding:12px}.card b{display:block;font-size:26px}
.bad b{color:#b00020}.ok b{color:#0a7d32}
table{border-collapse:collapse;width:100%;font-size:13px;background:#fff;margin:8px 0 20px}
th,td{border:1px solid #e3e3e3;padding:5px 8px;text-align:left;word-break:break-all}th{background:#f2f2f2}
#out{overflow-x:auto}"""

PAGE = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Site checker</title><style>{STYLE}</style></head><body>
<h1>Website health check</h1><p class="sub">Crawls a site and reports broken links, slow pages and pages without a title or description. Check only sites you own or may test.</p>
<form id="f"><input name="url" type="url" required placeholder="https://example.com" aria-label="Site URL">
<input name="pages" type="number" min="1" max="{MAX_PAGES}" value="30" aria-label="Pages to crawl" style="width:90px"><button>Check</button></form>
<div id="out"></div>
<script>
const out = document.getElementById('out')
document.getElementById('f').onsubmit = async e => {{
  e.preventDefault()
  const res = await fetch('/start', {{method: 'POST', body: new URLSearchParams(new FormData(e.target))}})
  if (!res.ok) {{ out.textContent = await res.text(); return }}
  const {{id}} = await res.json()
  const poll = async () => {{
    const r = await fetch('/job/' + id)
    out.innerHTML = await r.text()
    if (r.status === 202) setTimeout(poll, 1500)
  }}
  poll()
}}
</script></body></html>"""


def fetch(url, method="GET"):
    start = time.monotonic()
    try:
        res = requests.request(method, url, timeout=15, headers=UA, allow_redirects=True)
        if method == "HEAD" and res.status_code in (403, 405):
            res = requests.get(url, timeout=15, headers=UA, stream=True)
        return res, time.monotonic() - start, ""
    except requests.RequestException as e:
        return None, time.monotonic() - start, type(e).__name__


def crawl(job, root, limit):
    host = urlparse(root).netloc
    queue, seen, pages, found_on = deque([root]), {root}, [], {}
    while queue and len(pages) < limit:
        url = queue.popleft()
        res, secs, err = fetch(url)
        page = {"url": url, "status": res.status_code if res is not None else err, "secs": round(secs, 2),
                "kb": round(len(res.content) / 1024, 1) if res is not None else 0, "title": "", "description": ""}
        pages.append(page)
        job["progress"] = f"Crawled {len(pages)} of up to {limit} pages"
        if res is None or not res.ok or "html" not in res.headers.get("Content-Type", ""):
            continue
        soup = BeautifulSoup(res.text, "html.parser")
        page["title"] = soup.title.get_text(strip=True) if soup.title else ""
        meta = soup.find("meta", attrs={"name": "description"})
        page["description"] = (meta.get("content") or "").strip() if meta else ""
        for tag, attr in (("a", "href"), ("img", "src"), ("link", "href"), ("script", "src")):
            for node in soup.find_all(tag):
                # preconnect and similar <link> hints are not fetchable pages.
                if tag == "link" and not {"stylesheet", "icon"} & set(node.get("rel") or []):
                    continue
                link = urldefrag(urljoin(res.url, node.get(attr) or ""))[0]
                if not link.startswith(("http://", "https://")):
                    continue
                found_on.setdefault(link, url)
                if tag == "a" and urlparse(link).netloc == host and link not in seen:
                    seen.add(link)
                    queue.append(link)

    crawled = {p["url"] for p in pages}
    to_check = [u for u in found_on if u not in crawled][:MAX_LINKS]
    job["progress"] = f"Checking {len(to_check)} links"
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda u: (u, fetch(u, "HEAD")), to_check))
    broken = [{"url": p["url"], "status": p["status"], "on": found_on.get(p["url"], "(start page)")}
              for p in pages if not isinstance(p["status"], int) or p["status"] >= 400]
    for u, (res, _, err) in results:
        status = res.status_code if res is not None else err
        if not isinstance(status, int) or status >= 400:
            broken.append({"url": u, "status": status, "on": found_on[u]})
    return pages, broken, len(to_check)


def table(rows, cols):
    head = "".join(f"<th>{c}</th>" for c, _ in cols)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(r[k]))}</td>" for _, k in cols) + "</tr>" for r in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def report(root, pages, broken, links):
    html_pages = [p for p in pages if p["status"] == 200]
    slow = [p for p in pages if p["secs"] > SLOW_SECONDS]
    untitled = [p for p in html_pages if not p["title"] or not p["description"]]
    avg = sum(p["secs"] for p in pages) / len(pages) if pages else 0

    def card(label, n, bad):
        return f'<div class="card {"bad" if bad and n else "ok"}"><b>{n}</b>{label}</div>'

    parts = [
        f"<h2>{html.escape(root)}</h2><div class=\"cards\">",
        card("pages crawled", len(pages), False), card("links checked", links, False),
        card("broken links", len(broken), True), card(f"slow pages (&gt;{SLOW_SECONDS}s)", len(slow), True),
        card("missing title or description", len(untitled), True),
        f'<div class="card"><b>{avg:.2f}s</b>average response</div></div>',
    ]
    if broken:
        parts.append("<h3>Broken links</h3>" + table(broken, [("Link", "url"), ("Status", "status"), ("Found on", "on")]))
    if slow:
        parts.append("<h3>Slow pages</h3>" + table(sorted(slow, key=lambda p: -p["secs"]), [("Page", "url"), ("Seconds", "secs"), ("KB", "kb")]))
    if untitled:
        parts.append("<h3>Missing title or description</h3>" + table(untitled, [("Page", "url"), ("Title", "title"), ("Description", "description")]))
    parts.append("<h3>All pages</h3>" + table(pages, [("Page", "url"), ("Status", "status"), ("Seconds", "secs"), ("KB", "kb"), ("Title", "title")]))
    return "".join(parts)


def run(job, root, limit):
    try:
        job["html"] = report(root, *crawl(job, root, limit))
    except Exception as e:  # shown on the page instead of a stuck progress line
        job["html"] = f'<p style="color:#b00020">The check failed: {html.escape(str(e))}</p>'
    job["done"] = True


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, ctype="text/html; charset=utf-8"):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            return self.send(200, PAGE)
        job = jobs.get(self.path.removeprefix("/job/"))
        if not job:
            return self.send(404, "not found", "text/plain")
        if not job["done"]:
            return self.send(202, f"<p>{html.escape(job['progress'])}…</p>")
        self.send(200, job["html"])

    def do_POST(self):
        if self.path != "/start":
            return self.send(404, "not found", "text/plain")
        length = min(int(self.headers.get("Content-Length") or 0), 10_000)
        form = {k: v[0].strip() for k, v in parse_qs(self.rfile.read(length).decode()).items()}
        root = form.get("url", "")
        if not root.startswith(("http://", "https://")):
            return self.send(400, "Enter an http or https URL.", "text/plain")
        try:
            limit = max(1, min(MAX_PAGES, int(form.get("pages") or 30)))
        except ValueError:
            limit = 30
        job_id = uuid.uuid4().hex
        jobs[job_id] = {"done": False, "progress": "Starting", "html": ""}
        threading.Thread(target=run, args=(jobs[job_id], root, limit), daemon=True).start()
        self.send(200, json.dumps({"id": job_id}), "application/json")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"Site checker on port {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
