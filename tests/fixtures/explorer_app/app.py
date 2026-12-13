"""A small app for the step 39 tests (standard library only): a task list with a form.

Planted for the Explorer: an empty title answers 500; /broken has an error in its script;
an unknown status is accepted (the criterion says there are only three); a title over 20
characters is taken (only the page limits it). /visitor (not
linked) names the visitor by its cookie, for the test of the driver's second visitor."""

import json
import sys
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

TASKS = []
VISITORS = []
STATUSES = ("TO_DO", "IN_PROGRESS", "DONE")

PAGE = """<!doctype html><html><head><title>Tasks</title></head><body>
<h1>Tasks</h1><ul>{items}</ul>
<form method="post" action="/tasks">
<label for="title">Title</label><input id="title" name="title" maxlength="20">
<label for="status">Status</label><select id="status" name="status">
<option value="TO_DO">to do</option><option value="IN_PROGRESS">in progress</option>
<option value="DONE">done</option></select>
<button type="submit">Create</button></form>
<a href="/broken">Broken page</a></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body, kind="text/html", headers=None):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            items = "".join(f"<li>{escape(t['title'])} ({t['status']})</li>" for t in TASKS)
            self.send(200, PAGE.format(items=items))
        elif path == "/broken":
            self.send(200, "<html><body><p>Broken</p><script>missing();</script></body></html>")
        elif path == "/visitor":
            cookies = dict(c.split("=", 1) for c in (self.headers.get("Cookie") or "").split("; ")
                           if "=" in c)  # fmt: skip
            if "visitor" in cookies:
                return self.send(200, cookies["visitor"], "text/plain")
            VISITORS.append(len(VISITORS) + 1)
            name = f"v{len(VISITORS)}"
            self.send(200, name, "text/plain", {"Set-Cookie": f"visitor={name}; Path=/"})
        elif path == "/api/tasks":
            self.send(200, json.dumps(TASKS), "application/json")
        else:
            self.send(404, "<p>Not found</p>")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
        if urlsplit(self.path).path != "/tasks":
            return self.send(404, "<p>Not found</p>")
        title = form.get("title", "")
        if not title:
            return self.send(500, "Traceback (most recent call last): IndexError")
        TASKS.append({"title": title, "status": form.get("status", "TO_DO")})
        self.send(303, "", headers={"Location": "/"})


ThreadingHTTPServer(
    ("0.0.0.0", int(sys.argv[1]) if len(sys.argv) > 1 else 9000), Handler
).serve_forever()
