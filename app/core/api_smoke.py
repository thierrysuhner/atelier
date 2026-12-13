"""Step 37: the smoke test calls every endpoint of the API contract once.

GETs first, then the methods that change something, DELETE last. A path parameter gets
"1"; each field gets an example value from its type: in the query string for a GET or
DELETE, else in a body (a form for an endpoint that answers a page or a redirect, JSON
otherwise). Any answer below 500 counts: a 404 for an
example ID or a 400 for an example value shows that the program handles the request. A
5xx or no answer at all fails the check. Pages (text/html) report their forms.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

from app.core.deploy_check import SmokeCheck, service_name
from app.core.openapi import QUERY_METHODS
from app.core.schemas import DesignModel, Endpoint, Param

ORDER = {"GET": 0, "POST": 1, "PUT": 1, "PATCH": 1, "DELETE": 2}


def example(param: Param) -> Any:
    kind = (param.type or "").lower()
    name = param.name.lower()
    if "mail" in name or "mail" in kind:
        return "smoke@example.com"
    if re.search(r"\b(int|integer|long)\b", kind) or name.endswith("_id") or name == "id":
        return 1
    if re.search(r"float|decimal|number|double|money", kind):
        return 1.5
    if "bool" in kind:
        return True
    if "datetime" in kind:
        return "2026-01-01T10:00:00"
    if "date" in kind:
        return "2026-01-01"
    if kind.startswith(("list", "array")) or kind.endswith("[]"):
        return []
    return "Smoke test"


def _text(value: Any) -> str:
    """A form or query value: true/false as a browser sends them."""
    return str(value).lower() if isinstance(value, bool) else str(value)


def _address(endpoint: Endpoint, design: DesignModel, web: list[SmokeCheck]) -> SmokeCheck | None:
    """The service (with its HTTP port) that runs the endpoint's component."""
    services = {
        service_name(node.name) for node in design.deployment_nodes
        if endpoint.component in node.runs
    }  # fmt: skip
    for check in web:
        if check.service in services:
            return check
    return web[0] if len(web) == 1 else None


def calls(design: DesignModel, web: list[SmokeCheck]) -> list[tuple[Endpoint, dict | None]]:
    """(endpoint, the request to send, or None if no service with HTTP runs it)."""
    found = []
    for endpoint in sorted(design.endpoints, key=lambda e: ORDER.get(e.method, 1)):
        address = _address(endpoint, design, web)
        if address is None:
            found.append((endpoint, None))
            continue
        path = re.sub(r"\{[^}]*\}", "1", endpoint.path)
        call: dict[str, Any] = {
            "method": endpoint.method,
            "url": f"http://{address.service}:{address.port}{path}",
        }
        if endpoint.method in QUERY_METHODS and endpoint.request:
            call["url"] += "?" + urlencode({p.name: _text(example(p)) for p in endpoint.request})
        elif endpoint.request:
            body = {p.name: example(p) for p in endpoint.request}
            page = endpoint.response.strip().lower() in ("html", "redirect")
            call["form" if page else "json"] = (
                {k: _text(v) for k, v in body.items()} if page else body
            )
        found.append((endpoint, call))
    return found


def step(planned: list[tuple[Endpoint, dict | None]], answers: list[dict]) -> dict[str, Any]:
    """The smoke test's step for the endpoints, with each answer and the pages' forms."""
    answered = iter(answers)
    results, failed = [], []
    for endpoint, call in planned:
        if call is None:
            results.append({"id": endpoint.id, "route": endpoint.route, "ok": True,
                            "detail": "not called: no service with an HTTP port runs "
                                      f"{endpoint.component}"})  # fmt: skip
            continue
        answer = next(answered, {"status": None, "error": "no answer"})
        status = answer.get("status")
        ok = status is not None and status < 500
        detail = f"answered {status}" if status is not None else str(answer.get("error"))
        result = {"id": endpoint.id, "route": endpoint.route, "ok": ok, "detail": detail}
        if answer.get("forms"):
            result["forms"] = answer["forms"]
        results.append(result)
        if not ok:
            failed.append(f"{endpoint.id} {endpoint.route} {detail}")
    called = sum(1 for _, call in planned if call is not None)
    return {
        "step": f"Every endpoint of the API contract answers ({called} of {len(planned)} called)",
        "ok": not failed,
        "detail": "; ".join(failed[:5])
        + (f"; and {len(failed) - 5} more" if len(failed) > 5 else ""),
        "endpoints": results,
    }
