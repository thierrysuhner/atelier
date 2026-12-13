"""System tests of the library example (step 28): the deployed software, from outside."""

import json
import os
import urllib.error
import urllib.request
import uuid

BASE = os.environ["SYSTEM_BASE_URL"]


def call(method, path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    request = urllib.request.Request(
        BASE + path, data=body, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, json.loads(answer.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def unique(text):
    return f"{text} {uuid.uuid4().hex[:8]}"


def test_system_uc01_add_book_and_find_it():
    """Verifies: UC-01, UC-05"""
    title = unique("Dune")
    status, answer = call("POST", "/books", {"title": title, "author": "Frank Herbert"})
    assert status == 201 and answer["id"]
    status, found = call("GET", "/books?query=" + title.split()[-1])
    assert status == 200 and title in found["books"]


def test_system_uc02_register_member():
    """Verifies: UC-02"""
    status, answer = call("POST", "/members", {"name": unique("Ada"), "email": "ada@example.org"})
    assert status == 201 and answer["id"]


def test_system_uc03_borrow_and_uc04_return():
    """Verifies: UC-03, SC-01, UC-04, SC-02"""
    _, book = call("POST", "/books", {"title": unique("Emma"), "author": "Jane Austen"})
    _, member = call("POST", "/members", {"name": unique("Grace"), "email": "g@example.org"})
    status, loan = call("POST", "/loans", {"member_id": member["id"], "book_id": book["id"]})
    assert status == 201 and loan["due_date"]
    status, again = call("POST", "/loans", {"member_id": member["id"], "book_id": book["id"]})
    assert status == 409  # the book is on loan
    status, returned = call("POST", f"/loans/{loan['id']}/return")
    assert status == 200 and returned["late_fee"] == 0
