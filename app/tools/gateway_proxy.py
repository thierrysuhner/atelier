"""The way in to a run (steps 26 and 27): runs inside the gateway container, standard
library only (the pinned python:3.12-slim image).

    python gateway_proxy.py [--recorder <base64 js>] 9000=web:8000 9001=api:3000

Each listening port leads to one service's port on the run's isolated network, nowhere
else. It understands HTTP/1.1 just enough to
- log every request as one JSON line on stdout ("SE_EVENT {...}"): method, path, status,
  time, and short, masked bodies (step 27: what the developer did, for a bug report);
- add the recorder to the pages the browser shows (a <script> from
  /__se_env__/recorder.js; never to a fetch() answer), whose events come back to
  /__se_env__/events and are logged the same way;
- pass websockets through unchanged.
Every connection serves one request (Connection: close), so no response needs to be
framed again except an HTML page the recorder was added to.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import sys
import time

HEAD_LIMIT = 64 * 1024
BODY_LOG = 2000
EVENTS_LIMIT = 256 * 1024
HTML_LIMIT = 8 * 1024 * 1024
# Names of fields and keys whose values are secrets. recorder.js and sessions.py use the
# same words (a test keeps the three equal): pwd, pw, pin and otp were masked in the page
# but logged here in clear text (found in the review of PR #2).
SECRET_WORDS = (
    r"pass|pwd|pw(?![a-z])|pin(?![a-z])|otp(?![a-z])|secret|token|key|auth|cookie|credit"
    r"|card|iban|cvc|cvv"
)
SECRET = re.compile(SECRET_WORDS, re.I)
MASK = "•••"
PREFIX = "/__se_env__/"
SCRIPT = b'<script src="/__se_env__/recorder.js" data-se-env="recorder"></script>'

recorder_js = b""


def emit(event: dict) -> None:
    event.setdefault("time", time.time())
    sys.stdout.write("SE_EVENT " + json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def mask(value):
    """Secrets out of a logged body: values of keys that look like secrets."""
    if isinstance(value, dict):
        return {k: (MASK if SECRET.search(str(k)) else mask(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def body_for_log(data: bytes, content_type: str) -> str | None:
    if not data:
        return None
    text = data[: BODY_LOG * 2].decode("utf-8", "replace")
    if "json" in content_type:
        try:
            return json.dumps(mask(json.loads(data.decode("utf-8", "replace"))))[:BODY_LOG]
        except ValueError:
            pass
    if "x-www-form-urlencoded" in content_type:
        parts = []
        for pair in text.split("&"):
            key, _, value = pair.partition("=")
            parts.append(f"{key}={MASK if SECRET.search(key) else value}")
        return "&".join(parts)[:BODY_LOG]
    if content_type.startswith("text/") or "xml" in content_type or not content_type:
        return text[:BODY_LOG]
    return f"({len(data)} bytes of {content_type})"


def parse_head(head: bytes) -> tuple[str, list[tuple[str, str]]]:
    lines = head.decode("latin-1").split("\r\n")
    headers = []
    for line in lines[1:]:
        if ":" in line:
            name, _, value = line.partition(":")
            headers.append((name.strip(), value.strip()))
    return lines[0], headers


def header(headers: list[tuple[str, str]], name: str) -> str:
    return next((v for k, v in headers if k.lower() == name.lower()), "")


def build_head(first: str, headers: list[tuple[str, str]]) -> bytes:
    return ("\r\n".join([first, *(f"{k}: {v}" for k, v in headers)]) + "\r\n\r\n").encode("latin-1")


async def read_body(reader: asyncio.StreamReader, headers, limit: int) -> bytes:
    if "chunked" in header(headers, "transfer-encoding").lower():
        return await read_chunked(reader, limit)
    length = header(headers, "content-length")
    if length.isdigit():
        return await reader.readexactly(min(int(length), limit))
    return b""


async def read_chunked(reader: asyncio.StreamReader, limit: int) -> bytes:
    data = bytearray()
    while True:
        size_line = await reader.readline()
        size = int(size_line.split(b";")[0].strip() or b"0", 16)
        if size == 0:
            await reader.readline()
            return bytes(data)
        data += await reader.readexactly(size)
        await reader.readexactly(2)
        if len(data) > limit:
            raise ValueError("too large")


def is_page_load(headers: list[tuple[str, str]]) -> bool:
    """A page the browser shows (a navigation), not a fetch() whose answer happens to be
    text/html: only pages get the recorder, an API's answers stay exactly as they were."""
    destination = header(headers, "sec-fetch-dest").lower()
    if destination:
        return destination in ("document", "iframe", "frame")
    return "text/html" in header(headers, "accept").lower()


def inject(html: bytes) -> bytes:
    """The recorder's <script> at the start of <head> (or of the page): it sees every click
    from the first one."""
    match = re.search(rb"<head[^>]*>", html, re.I) or re.search(rb"<html[^>]*>", html, re.I)
    if match:
        return html[: match.end()] + SCRIPT + html[match.end() :]
    return SCRIPT + html


async def pipe(reader, writer) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        writer.close()


async def own(path: str, method: str, reader, writer, headers) -> None:
    """The gateway's own paths: the recorder script, and the events it sends."""
    if path.startswith(PREFIX + "recorder.js"):
        writer.write(
            build_head(
                "HTTP/1.1 200 OK",
                [
                    ("Content-Type", "text/javascript; charset=utf-8"),
                    ("Cache-Control", "no-store"),
                    ("Content-Length", str(len(recorder_js))),
                    ("Connection", "close"),
                ],
            )
            + recorder_js
        )
    elif path.startswith(PREFIX + "events") and method == "POST":
        body = await read_body(reader, headers, EVENTS_LIMIT)
        try:
            events = json.loads(body.decode("utf-8", "replace"))
            for event in events if isinstance(events, list) else []:
                if isinstance(event, dict):
                    emit({**mask(event), "source": "page"})
        except ValueError:
            pass
        writer.write(build_head("HTTP/1.1 204 No Content", [("Connection", "close")]))
    else:
        writer.write(
            build_head("HTTP/1.1 404 Not Found", [("Content-Length", "0"), ("Connection", "close")])
        )
    await writer.drain()
    writer.close()


async def handle(reader, writer, host: str, port: int, service: str) -> None:
    started = time.time()
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except Exception:
        writer.close()
        return
    if len(head) > HEAD_LIMIT:
        writer.close()
        return
    first, headers = parse_head(head)
    parts = first.split(" ")
    method, path = (parts[0], parts[1]) if len(parts) >= 2 else ("", "/")
    if path.startswith(PREFIX):
        await own(path, method, reader, writer, headers)
        return
    try:
        upstream_reader, upstream_writer = await asyncio.open_connection(host, port)
    except Exception as error:
        writer.write(
            build_head(
                "HTTP/1.1 502 Bad Gateway", [("Content-Length", "0"), ("Connection", "close")]
            )
        )
        await writer.drain()
        writer.close()
        emit(
            {
                "source": "http",
                "service": service,
                "method": method,
                "path": path,
                "status": 502,
                "error": f"{type(error).__name__}: the service didn't answer",
            }
        )
        return
    if header(headers, "upgrade").lower() == "websocket":  # passed through unchanged
        upstream_writer.write(head)
        emit(
            {
                "source": "http",
                "service": service,
                "method": method,
                "path": path,
                "websocket": True,
            }
        )
        await asyncio.gather(pipe(reader, upstream_writer), pipe(upstream_reader, writer))
        return
    request_type = header(headers, "content-type").lower()
    body = await read_body(reader, headers, 16 * 1024 * 1024)
    sent = [
        (k, v)
        for k, v in headers
        if k.lower()
        not in (
            "accept-encoding",
            "connection",
            "keep-alive",
            "transfer-encoding",
            "content-length",
            "proxy-connection",
        )
    ]  # plain bytes back, one request per connection
    if body or method in ("POST", "PUT", "PATCH"):
        sent.append(("Content-Length", str(len(body))))
    sent.append(("Connection", "close"))
    upstream_writer.write(build_head(first, sent) + body)
    await upstream_writer.drain()
    event = {
        "time": started,  # when it was asked: in order with the clicks that caused it
        "source": "http",
        "service": service,
        "method": method,
        "path": path,
        "request": body_for_log(body, request_type),
    }
    try:
        response_head = await upstream_reader.readuntil(b"\r\n\r\n")
        status_line, response_headers = parse_head(response_head)
        status = int(status_line.split(" ")[1]) if len(status_line.split(" ")) > 1 else 0
        content_type = header(response_headers, "content-type").lower()
        event.update(status=status, type=content_type.split(";")[0])
        if (
            recorder_js
            and "text/html" in content_type
            and is_page_load(headers)
            and method != "HEAD"
            and status not in (204, 304)
        ):
            if "chunked" in header(response_headers, "transfer-encoding").lower():
                page = await read_chunked(upstream_reader, HTML_LIMIT)
            else:
                page = await upstream_reader.read(HTML_LIMIT)
                while len(page) < HTML_LIMIT and (more := await upstream_reader.read(65536)):
                    page += more
            page = inject(page)
            kept = [
                (k, v)
                for k, v in response_headers
                if k.lower()
                not in (
                    "content-length",
                    "transfer-encoding",
                    "connection",
                    "content-security-policy",
                )
            ]
            writer.write(
                build_head(
                    status_line,
                    [*kept, ("Content-Length", str(len(page))), ("Connection", "close")],
                )
                + page
            )
            await writer.drain()
        else:
            kept = [(k, v) for k, v in response_headers if k.lower() != "connection"]
            writer.write(build_head(status_line, [*kept, ("Connection", "close")]))
            logged = bytearray()
            while data := await upstream_reader.read(65536):
                if len(logged) < BODY_LOG * 2:
                    logged += data[: BODY_LOG * 2]
                writer.write(data)
                await writer.drain()
            if "chunked" not in header(response_headers, "transfer-encoding").lower():
                event["response"] = body_for_log(bytes(logged), content_type)
    except Exception as error:
        event["error"] = f"{type(error).__name__}"
    finally:
        event["ms"] = round((time.time() - started) * 1000)
        emit(event)
        upstream_writer.close()
        writer.close()


async def main(args: list[str]) -> None:
    global recorder_js
    if args[:1] == ["--recorder"]:
        recorder_js = base64.b64decode(args[1])
        args = args[2:]
    for spec in args:
        listen, target = spec.split("=")
        host, port = target.rsplit(":", 1)

        async def serve(r, w, host=host, port=int(port)):
            await handle(r, w, host, port, host)

        await asyncio.start_server(serve, "0.0.0.0", int(listen), limit=HEAD_LIMIT * 2)
    print("ready", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
