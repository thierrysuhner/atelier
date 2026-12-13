"""Step 37: `design/openapi.yaml`, generated from the design's API contract.

Written by our code from the model, never by a model, so it can't drift from the design.
Types of the design ("Book", "list[Book]", "int") become JSON schemas; a class of the
design becomes a component schema with its attributes. An endpoint that answers a page is
`text/html`.
"""

from __future__ import annotations

import copy
import re
from typing import Any

import yaml

from app.core.schemas import DesignModel, Endpoint

OPENAPI_FILE = "design/openapi.yaml"
QUERY_METHODS = ("GET", "DELETE")

_SIMPLE = {
    "str": {"type": "string"}, "string": {"type": "string"}, "text": {"type": "string"},
    "int": {"type": "integer"}, "integer": {"type": "integer"}, "number": {"type": "number"},
    "float": {"type": "number"}, "decimal": {"type": "number"}, "double": {"type": "number"},
    "bool": {"type": "boolean"}, "boolean": {"type": "boolean"},
    "date": {"type": "string", "format": "date"},
    "datetime": {"type": "string", "format": "date-time"},
    "email": {"type": "string", "format": "email"}, "uuid": {"type": "string", "format": "uuid"},
}  # fmt: skip
_LIST = re.compile(r"^(?:list|List|Array|array|Sequence|Iterable)\s*[\[<](.+)[\]>]$|^(.+)\[\]$")
_OPTIONAL = re.compile(r"^(?:Optional\[(.+)\]|(.+?)\s*\|\s*None|(.+?)\s*\|\s*null|(.+)\?)$")


def schema_of(type_text: str | None, classes: set[str]) -> dict[str, Any]:
    """A JSON schema for a type as the design writes it."""
    text = (type_text or "").strip()
    if not text or text.lower() in ("any", "object", "dict", "json"):
        return {"type": "object"}
    optional = _OPTIONAL.match(text)
    if optional:
        inner = next(g for g in optional.groups() if g)
        return {**schema_of(inner, classes), "nullable": True}
    many = _LIST.match(text)
    if many:
        return {"type": "array", "items": schema_of(next(g for g in many.groups() if g), classes)}
    if text in classes:
        return {"$ref": f"#/components/schemas/{text}"}
    return dict(_SIMPLE.get(text.lower(), {"type": "string"}))


def _parameters(path: str) -> list[dict[str, Any]]:
    return [
        {"name": name, "in": "path", "required": True, "schema": {"type": "string"}}
        for name in re.findall(r"\{([^}]+)\}", path)
    ]


def _status(error: str) -> tuple[str, str]:
    found = re.match(r"\s*([1-5]\d\d)\b[\s:–-]*(.*)", error)
    if not found:
        return "default", error.strip() or "Error"
    return found.group(1), found.group(2).strip() or "Error"


def _operation(endpoint: Endpoint, classes: set[str]) -> dict[str, Any]:
    operation: dict[str, Any] = {
        "operationId": endpoint.id.replace("-", "_"),
        "summary": endpoint.summary,
        "tags": [endpoint.component],
        "x-handler": endpoint.handler,
        "x-use-cases": endpoint.use_case_ids,
    }
    parameters = _parameters(endpoint.path)
    in_query = endpoint.method in QUERY_METHODS  # a GET's fields are its query string
    if in_query:
        parameters += [
            {"name": p.name, "in": "query", "required": False, "schema": schema_of(p.type, classes)}
            for p in endpoint.request
        ]
    if parameters:
        operation["parameters"] = parameters
    if endpoint.request and not in_query:
        body = {
            "type": "object",
            "properties": {p.name: schema_of(p.type, classes) for p in endpoint.request},
        }
        operation["requestBody"] = {  # copies: one object twice would be a YAML anchor
            "content": {
                "application/json": {"schema": copy.deepcopy(body)},
                "application/x-www-form-urlencoded": {"schema": copy.deepcopy(body)},
            }
        }
    response = endpoint.response.strip().lower()
    if response == "html":
        ok = {"description": "A page", "content": {"text/html": {"schema": {"type": "string"}}}}
        responses = {"200": ok}
    elif response == "redirect":
        responses = {"303": {"description": "Redirects to a page"}}
    elif response in ("none", ""):
        responses = {"204": {"description": "No content"}}
    else:
        schema = schema_of(endpoint.response, classes)
        status = "201" if endpoint.method == "POST" else "200"
        content = {"application/json": {"schema": schema}}
        responses = {status: {"description": endpoint.response, "content": content}}
    for error in endpoint.errors:
        status, text = _status(error)
        responses.setdefault(status, {"description": text})
    operation["responses"] = responses
    return operation


def openapi(design: DesignModel, title: str) -> dict[str, Any]:
    classes = {c.name for c in design.classes}
    paths: dict[str, dict[str, Any]] = {}
    used: set[str] = set()
    for endpoint in design.endpoints:
        operation = _operation(endpoint, classes)
        used |= set(re.findall(r"#/components/schemas/(\w+)", str(operation)))
        paths.setdefault(endpoint.path, {})[endpoint.method.lower()] = operation
    schemas: dict[str, Any] = {}
    pending = sorted(used)
    while pending:  # the classes the answers use, and the classes those use
        name = pending.pop()
        cls = next(c for c in design.classes if c.name == name)
        properties = {a.name: schema_of(a.type, classes) for a in cls.attributes}
        schemas[name] = {"type": "object", "properties": properties}
        for nested in re.findall(r"#/components/schemas/(\w+)", str(properties)):
            if nested not in schemas and nested not in pending:
                pending.append(nested)
    document: dict[str, Any] = {
        "openapi": "3.0.3",
        "info": {
            "title": title,
            "version": "1.0.0",
            "description": "Generated from design/design.json by the environment. "
            "Don't edit: change the design instead.",
        },
        "paths": paths,
    }
    if schemas:
        document["components"] = {"schemas": dict(sorted(schemas.items()))}
    return document


def render(design: DesignModel, title: str = "API") -> str:
    return yaml.safe_dump(openapi(design, title), sort_keys=False, allow_unicode=True)
