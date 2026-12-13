"""System tests for UC-10 "Enter match score as referee" (REQ-012 - REQ-015).

A logged-in admin starts the scoring of a scheduled match, enters points one by
one and undoes the last entry; the scoring rules finish the match on their own.
Everything is done over HTTP: the score state comes back as the answer of the
scoring routes, so the tests compare those answers instead of the database.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import SUCCESS  # noqa: E402

# keys that change on every answer without describing the score itself
_IGNORED = {
    "updatedat",
    "updated_at",
    "createdat",
    "created_at",
    "timestamp",
    "lastupdated",
    "last_updated",
    "history",
    "entries",
    "log",
}


def _clean(node):
    if isinstance(node, dict):
        return {
            key: _clean(value)
            for key, value in node.items()
            if key.lower() not in _IGNORED
        }
    if isinstance(node, list):
        return [_clean(item) for item in node]
    return node


def _state(answer):
    body = H.json_body(answer)
    assert body is not None, (
        "the scoring routes must answer with the score state, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    return json.dumps(_clean(body), sort_keys=True)


def test_system_uc10_referee_starts_match_and_enters_point(admin):
    """Verifies: UC-10, SC-11, REQ-012-AC1"""
    match, start_answer = H.started_match(admin, "tennis")
    before = _state(start_answer)

    point = H.post(admin, "/matches/%s/points" % match, {"side": "HOME"})
    assert point.status in SUCCESS, (
        "entering a point for the home side must succeed, got %s: %s"
        % (point.status, (point.text or "")[:300])
    )
    assert _state(point) != before, (
        "the match score must be updated by the entered point"
    )


def test_system_uc10_undo_restores_the_state_before_the_entry(admin):
    """Verifies: UC-10, SC-12, REQ-012-AC2"""
    match, start_answer = H.started_match(admin, "tennis")
    before = _state(start_answer)

    point = H.post(admin, "/matches/%s/points" % match, {"side": "HOME"})
    assert point.status in SUCCESS
    assert _state(point) != before

    undo = H.post(admin, "/matches/%s/undo" % match, {})
    assert undo.status in SUCCESS, (
        "undoing the last entry must succeed, got %s: %s"
        % (undo.status, (undo.text or "")[:300])
    )
    assert _state(undo) == before, (
        "after the undo the score must be back to its state before that entry"
    )


def test_system_uc10_point_on_a_scheduled_match_updates_the_score(admin):
    """Verifies: UC-10, ACT-02, REQ-012-AC1"""
    court = H.create_court(admin, "tennis")
    home = H.create_team(admin, H.unique("Home tennis"), "tennis")
    away = H.create_team(admin, H.unique("Away tennis"), "tennis")
    match = H.schedule_match(admin, home, away, court, "tennis")

    answer = H.post(admin, "/matches/%s/points" % match, {"side": "HOME"})
    assert answer.status in SUCCESS, (
        "a point entered by the referee on a scheduled match must be stored, "
        "got %s: %s" % (answer.status, (answer.text or "")[:300])
    )
    body = H.json_body(answer)
    assert body is not None, (
        "the scoring route must answer with the score state, got %s"
        % (answer.text or "")[:300]
    )
    # the points are a JSON document stored as a string, so unescape it first
    state = json.dumps(body).lower().replace('\\"', '"')
    assert "in_progress" in state, (
        "entering the first point must put the match in progress, got %s"
        % json.dumps(body)[:300]
    )
    points = body.get("points")
    assert isinstance(points, list) and len(points) == 2, (
        "the score state must carry the points of both sides, got %s"
        % json.dumps(body)[:300]
    )
    assert points[0] == 1 and points[1] == 0, (
        "the point entered for the home side must be added to the home side's "
        "score (points are [home, away]), got %s" % json.dumps(body)[:300]
    )


def test_system_uc10_point_for_unknown_side_rejected(admin):
    """Verifies: UC-10, REQ-012-AC1"""
    match, _ = H.started_match(admin, "tennis", days=8, hour=9)

    answer = H.post(admin, "/matches/%s/points" % match, {"side": "middle"})
    assert answer.status == 400, (
        "a side other than home or away must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc10_normal_member_cannot_enter_a_point(admin):
    """Verifies: UC-10, REQ-012-AC3"""
    match, _ = H.started_match(admin, "tennis", days=9, hour=9)

    email, password = H.create_member(admin, "Referee Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    answer = H.post(member, "/matches/%s/points" % match, {"side": "HOME"})
    assert answer.status in (401, 403), (
        "a normal member must not enter a match score, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )

    start = member.post("/matches/%s/start" % match, form={})
    assert start.status in (401, 403), (
        "a normal member must not act as referee, got %s: %s"
        % (start.status, (start.text or "")[:300])
    )


def test_system_uc10_tennis_match_finishes_automatically(admin):
    """Verifies: UC-10, REQ-013-AC3, REQ-015-AC1"""
    match, _ = H.started_match(admin, "tennis", days=10, hour=9)

    final = H.attack_points(admin, match, "HOME")

    # best of 3 sets: two sets are enough to decide the match
    board = H.get(H.Browser(), "/api/scoreboard")
    assert board.status == 200
    entry = H.find_entry(H.json_body(board), match)
    assert entry is not None, "the match being scored must be on the scoreboard"
    assert "finish" in json.dumps(entry).lower(), (
        "a match the scoring rules have decided must be shown as finished, got %s"
        % json.dumps(entry)[:300]
    )


def test_system_uc10_badminton_match_finishes_automatically(admin):
    """Verifies: UC-10, REQ-014-AC3, REQ-015-AC1"""
    match, start_answer = H.started_match(admin, "badminton", days=11, hour=9)
    assert _state(start_answer)

    H.attack_points(admin, match, "HOME")

    board = H.get(H.Browser(), "/api/scoreboard")
    assert board.status == 200
    entry = H.find_entry(H.json_body(board), match)
    assert entry is not None, "the badminton match being scored must be on the scoreboard"
    assert "finish" in json.dumps(entry).lower(), (
        "a badminton match won twice 21-0 must be finished by the scoring rules, "
        "got %s" % json.dumps(entry)[:300]
    )
