"""System tests for UC-11 "View live scoreboard" (REQ-016).

The scoreboard is public: the tests open it with a browser that never logged in
and poll the JSON endpoint, the way the scoreboard page polls it.  A point
entered by a referee must show up on the next poll without a reload, and a
finished result must stay visible.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import SUCCESS, Browser  # noqa: E402


def test_system_uc11_visitor_opens_the_public_scoreboard():
    """Verifies: UC-11, SC-13, REQ-016-AC1"""
    visitor = Browser()

    page = visitor.get("/scoreboard")
    assert page.status == 200, (
        "a visitor without a login must get the scoreboard page, got %s: %s"
        % (page.status, (page.text or "")[:300])
    )
    assert "score" in page.text.lower(), "the scoreboard page must show scores"

    data = visitor.get("/api/scoreboard")
    assert data.status == 200, (
        "the scoreboard JSON must be public as well, got %s: %s"
        % (data.status, (data.text or "")[:300])
    )
    assert H.json_body(data) is not None, (
        "the scoreboard endpoint must answer with JSON, got %s"
        % ((data.text or "")[:300],)
    )


def test_system_uc11_new_point_is_visible_on_the_next_poll(admin):
    """Verifies: UC-11, REQ-016-AC2"""
    match, _ = H.started_match(admin, "tennis", days=12, hour=9)

    visitor = Browser()
    before = H.json_body(visitor.get("/api/scoreboard"))
    assert before is not None, "the scoreboard must answer the poll with JSON"

    point = H.post(admin, "/matches/%s/points" % match, {"side": "HOME"})
    assert point.status in SUCCESS, (
        "entering the point must succeed, got %s: %s"
        % (point.status, (point.text or "")[:300])
    )

    after = H.json_body(visitor.get("/api/scoreboard"))
    assert after is not None, "the scoreboard must answer the poll with JSON"

    entry = H.find_entry(after, match)
    assert entry is not None, (
        "the match being scored must be visible to an anonymous visitor"
    )
    previous = H.find_entry(before, match)
    assert json.dumps(entry, sort_keys=True) != json.dumps(previous, sort_keys=True), (
        "the new point must be visible on the next poll, without a manual reload"
    )


def test_system_uc11_finished_result_stays_visible(admin):
    """Verifies: UC-11, REQ-016-AC3, REQ-016-AC1"""
    match, _ = H.started_match(admin, "tennis", days=13, hour=9)
    H.attack_points(admin, match, "HOME")

    visitor = Browser()
    body = H.json_body(visitor.get("/api/scoreboard"))
    assert body is not None

    entry = H.find_entry(body, match)
    assert entry is not None, (
        "a finished match must stay visible on the public scoreboard"
    )
    assert "finish" in json.dumps(entry).lower(), (
        "the finished result must be shown as finished, got %s"
        % json.dumps(entry)[:300]
    )
