"""Step 39: the browser the Explorer uses, run in the Playwright image (never on this
computer). It reads one command per line on stdin and answers one JSON line on stdout:

    {"do": "open", "path": "/tasks"}            -> the page
    {"do": "fill", "target": "Title", "value": "x"}
    {"do": "click", "target": "Create"}
    {"do": "read_page"}
    {"do": "http", "method": "POST", "path": "/tasks", "form": {...}}  (or "json": ...)
        with the page's cookies (the same visitor); "visitor": "other" sends it as a second
        visitor with cookies of its own, kept between its requests

Every answer has "problems": what went wrong during the command (an answer of 500 or more,
an error in the page, an error in its console, a request that failed). The container is on
the run's isolated network only: it reaches the gateway, nothing else (R10). Standard
library and Playwright only: this file is passed to `python -c`.
"""

import json
import sys

from playwright.sync_api import Error, sync_playwright

BASE = sys.argv[1].rstrip("/")  # http://<gateway>:<port>
TIMEOUT = 10_000  # ms per action
TEXT = 6000  # characters of a page's text
MATCHES = 20  # lines found by read_page with "find"

_FORMS = """() => {
  const label = (el) => {
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) return l.innerText.trim();
    }
    const parent = el.closest('label');
    if (parent) return parent.innerText.trim();
    return el.getAttribute('aria-label') || el.getAttribute('placeholder') || '';
  };
  const field = (el) => {
    const f = {tag: el.tagName.toLowerCase(), name: el.name || '', label: label(el).slice(0, 80)};
    if (el.type) f.type = el.type;
    for (const a of ['required', 'minlength', 'maxlength', 'min', 'max', 'pattern', 'step']) {
      if (el.hasAttribute(a)) f[a] = el.getAttribute(a) || true;
    }
    if (el.tagName === 'SELECT') {
      f.options = [...el.options].map((o) => ({value: o.value, text: o.text.trim()}));
    }
    if (el.value && el.type !== 'password') f.value = String(el.value).slice(0, 60);
    return f;
  };
  const visible = (el) => !(el.type === 'hidden');
  const forms = [...document.forms].map((form) => ({
    action: form.getAttribute('action') || '',
    method: (form.getAttribute('method') || 'get').toUpperCase(),
    fields: [...form.elements].filter((e) => e.name && e.tagName !== 'BUTTON')
      .map((e) => ({...field(e), hidden: !visible(e)})),
    buttons: [...form.querySelectorAll('button, input[type=submit]')]
      .map((b) => (b.innerText || b.value || '').trim()).filter(Boolean),
  }));
  const links = [...document.querySelectorAll('a[href]')].slice(0, 40)
    .map((a) => ({text: a.innerText.trim().slice(0, 60), href: a.getAttribute('href')}));
  const buttons = [...document.querySelectorAll('button')].filter((b) => !b.form)
    .map((b) => b.innerText.trim()).filter(Boolean).slice(0, 30);
  return {forms, links, buttons};
}"""


class Driver:
    def __init__(self, browser):
        self.browser = browser
        self.other = None  # the second visitor's context, made when first used
        self.context = browser.new_context()
        self.context.set_default_timeout(TIMEOUT)
        self.page = self.context.new_page()
        self.problems = []
        self.last_status = None
        self.page.on("console", self._console)
        self.page.on(
            "pageerror",
            lambda e: self.problems.append({"kind": "page-error", "message": str(e)[:300]}),
        )
        self.page.on("response", self._response)
        self.page.on(
            "requestfailed",
            lambda r: self.problems.append(
                {
                    "kind": "request-failed",
                    "url": self._path(r.url),
                    "message": str(r.failure)[:200],
                }
            ),
        )

    def _path(self, url):
        return url[len(BASE) :] or "/" if url.startswith(BASE) else url

    def _console(self, message):
        if message.type == "error":
            self.problems.append({"kind": "console-error", "message": message.text[:300]})

    def _response(self, response):
        if response.request.resource_type == "document":
            self.last_status = response.status
        if response.status >= 500:
            self.problems.append(
                {
                    "kind": "server-error",
                    "status": response.status,
                    "method": response.request.method,
                    "url": self._path(response.url),
                }
            )

    def page_state(self):
        page = self.page
        try:
            full = page.inner_text("body")
        except Error:
            full = ""
        text = full[:TEXT]
        try:
            found = page.evaluate(_FORMS)
        except Error:
            found = {"forms": [], "links": [], "buttons": []}
        return {
            "url": self._path(page.url),
            "status": self.last_status,
            "title": page.title(),
            "text": text,
            "text_length": len(full),
            **found,
        }

    def locate(self, target, for_click=False):
        page = self.page
        target = str(target).strip()
        candidates = []
        if for_click:
            candidates += [
                page.get_by_role("button", name=target, exact=True),
                page.get_by_role("link", name=target, exact=True),
                page.locator(f"input[type=submit][value={json.dumps(target)}]"),
                page.get_by_role("button", name=target),
                page.get_by_role("link", name=target),
            ]
        else:
            candidates += [
                page.get_by_label(target, exact=True),
                page.locator(f"[name={json.dumps(target)}]"),
                page.get_by_placeholder(target, exact=True),
                page.get_by_label(target),
            ]
        for locator in candidates:
            try:
                if locator.count() >= 1:
                    return locator.first
            except Error:
                continue
        return None

    def run(self, command):
        do = command.get("do")
        if do == "open":
            path = str(command.get("path") or "/")
            if not path.startswith("/"):
                return {"error": "Give a path on the app, like /tasks."}
            self.page.goto(BASE + path, wait_until="load")
            return self.page_state()
        if do == "read_page":
            state = self.page_state()
            wanted = str(command.get("find") or "").strip().lower()
            if wanted:  # searched in the whole text, not only the part that is shown
                try:
                    lines = self.page.inner_text("body").splitlines()
                except Error:
                    lines = []
                state["matches"] = [line.strip()[:200] for line in lines if wanted in line.lower()][
                    :MATCHES
                ]
            return state
        if do == "fill":
            field = self.locate(command.get("target"))
            if field is None:
                return {"error": f"No field {command.get('target')!r} on this page."}
            value = str(command.get("value", ""))
            if field.evaluate("e => e.tagName") == "SELECT":
                try:
                    field.select_option(value)
                except Error:
                    try:
                        field.select_option(label=value)
                    except Error:
                        return {"error": f"{value!r} isn't one of the field's options."}
            else:
                field.fill(value)
            return {"filled": command.get("target")}
        if do == "click":
            element = self.locate(command.get("target"), for_click=True)
            if element is None:
                return {"error": f"Nothing to click named {command.get('target')!r} here."}
            element.click()
            try:
                self.page.wait_for_load_state("load")
            except Error:
                pass
            return self.page_state()
        if do == "http":
            method = str(command.get("method", "GET")).upper()
            path = str(command.get("path") or "/")
            if not path.startswith("/"):
                return {"error": "Give a path on the app, like /tasks."}
            options = {}
            if command.get("json") is not None:
                options["data"] = command["json"]
            elif command.get("form") is not None:
                options["form"] = {str(k): str(v) for k, v in command["form"].items()}
            if command.get("visitor") == "other":
                if self.other is None:
                    self.other = self.browser.new_context()
                    self.other.set_default_timeout(TIMEOUT)
                requests = self.other.request
            else:
                requests = self.context.request
            answer = requests.fetch(BASE + path, method=method, max_redirects=0, **options)
            body = answer.text()[:1500]
            if answer.status >= 500:
                self.problems.append(
                    {"kind": "server-error", "status": answer.status, "method": method, "url": path}
                )
            return {
                "status": answer.status,
                "type": answer.headers.get("content-type", "").split(";")[0],
                "location": answer.headers.get("location"),
                "body": body,
            }
        return {"error": f"Unknown command {do!r}."}


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        driver = Driver(browser)
        print(json.dumps({"ready": True}), flush=True)
        for line in sys.stdin:
            if not line.strip():
                continue
            driver.problems = []
            try:
                answer = driver.run(json.loads(line))
            except Error as error:
                answer = {"error": str(error).splitlines()[0][:300]}
            except Exception as error:  # a bad command must not end the browser
                answer = {"error": f"{type(error).__name__}: {error}"[:300]}
            answer["problems"] = driver.problems
            print(json.dumps(answer, ensure_ascii=False), flush=True)
        browser.close()


main()
