"""Shared HTTP helpers for the system tests.

The tests only speak HTTP to the deployed web front end (the address comes from
SYSTEM_BASE_URL).  Nothing in this file imports the application code and
nothing reads its database: a test is a browser (or another program) that asks
the running software for pages and answers.

One `Browser` instance is one browser session: it keeps its own cookie jar, so
a login on one instance is invisible to the others.  Everything a test needs is
created with random values and the identifiers are read back from the answers,
because the deployment is shared by the whole run and keeps its data.
"""

import datetime
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.cookiejar import CookieJar

BASE_URL = (
    os.environ.get("SYSTEM_BASE_URL")
    or os.environ.get("SYSTEM_URL_APPLICATION_SERVER")
    or "http://application-server:8000"
).rstrip("/")

# an answer that means "the route did what was asked"; a redirect is a success
# for a form route and is not followed, so the status can be checked
SUCCESS = (200, 201, 204, 302, 303, 307, 308)

# the two answers that mean "access denied"
DENIED = (401, 403)

# a refused login: the credentials are not accepted and no session is created
LOGIN_REFUSED = (400, 401)


# --------------------------------------------------------------------------
# HTTP client: one instance == one browser session
# --------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Do not follow redirects, so the redirect answer itself can be checked."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _header(headers, name):
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return ""


class Response:
    def __init__(self, status, headers, text):
        self.status = status
        self.headers = headers
        self.text = text

    @property
    def location(self):
        return _header(self.headers, "location")

    def __repr__(self):
        return "<%s %r>" % (self.status, (self.text or "")[:160])


class Browser:
    def __init__(self):
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect()
        )

    def request(self, method, path, form=None, payload=None):
        headers = {}
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form, doseq=True).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            BASE_URL + path, data=body, headers=headers, method=method
        )
        try:
            with self.opener.open(req, timeout=60) as answer:
                return Response(
                    answer.status,
                    dict(answer.headers),
                    answer.read().decode("utf-8", "replace"),
                )
        except urllib.error.HTTPError as error:
            return Response(
                error.code,
                dict(error.headers or {}),
                error.read().decode("utf-8", "replace"),
            )

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, form=None, payload=None):
        return self.request("POST", path, form=form, payload=payload)

    def has_session_cookie(self):
        return any(cookie.name for cookie in self.jar)


# --------------------------------------------------------------------------
# sending a form
# --------------------------------------------------------------------------
def _as_form(fields):
    form = {}
    for key, value in fields.items():
        if isinstance(value, bool):
            form[key] = "true" if value else "false"
        elif isinstance(value, (list, tuple)):
            form[key] = [
                ("true" if item else "false") if isinstance(item, bool) else item
                for item in value
            ]
        elif value is None:
            form[key] = ""
        else:
            form[key] = value
    return form


def post(browser, path, fields):
    """POST one set of fields the way the route expects its body.

    The web front end of this deployment is one page whose JavaScript sends
    every form as a JSON body, so a body the route could not read comes back
    as an empty-field answer (400) or as a body-validation answer (422).  The
    same fields are then sent as application/x-www-form-urlencoded, so a route
    that reads a classic form still works.  A refused request (400/409/...)
    is never hidden: the answer that is returned is the software's decision
    about the fields, not about the encoding.
    """
    answer = browser.post(path, payload=fields)
    if answer.status in (400, 415, 422):
        as_form = browser.post(path, form=_as_form(fields))
        if as_form.status != 422:
            answer = as_form
    return answer


def get(browser, path):
    return browser.get(path)


# --------------------------------------------------------------------------
# reading identifiers out of an answer
# --------------------------------------------------------------------------
_ID_KEYS = (
    "id",
    "memberId",
    "teamId",
    "courtId",
    "bookingId",
    "matchId",
    "matchScoreId",
    "scoreId",
)


def json_body(answer):
    text = (answer.text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def json_first(node, keys):
    """First value stored under one of `keys` anywhere in a JSON answer."""
    queue = [node]
    while queue:
        current = queue.pop(0)
        if isinstance(current, dict):
            for key, value in current.items():
                if key in keys and isinstance(value, (str, int)) and str(value):
                    return str(value)
            queue.extend(current.values())
        elif isinstance(current, list):
            queue.extend(current)
    return None


def extract_id(answer, *keys):
    """The identifier of the thing just created, read from the answer itself."""
    wanted = tuple(keys) + _ID_KEYS
    body = json_body(answer)
    if body is not None:
        found = json_first(body, wanted)
        if found:
            return found
    location = answer.location or ""
    for part in reversed([item for item in location.split("/") if item]):
        if ":" in part or "." in part:
            continue
        if re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z_-]{1,}", part) and not part.isalpha():
            return part
    return None


def find_entry(body, needle):
    """The sub-object of a JSON answer whose text contains `needle`."""
    best = None

    def walk(node):
        nonlocal best
        if isinstance(node, dict):
            if needle in json.dumps(node):
                best = node
                for value in node.values():
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(body)
    return best


# --------------------------------------------------------------------------
# logging in
# --------------------------------------------------------------------------
def login(email, password):
    """A fresh browser logs in; returns (browser, answer).

    The credentials are submitted the way the login page submits them, so the
    answer that is checked is the software's decision about the credentials,
    not about the encoding.
    """
    browser = Browser()
    answer = post(browser, "/login", {"email": email, "password": password})
    return browser, answer


_ADMIN_ENV_EMAIL = (
    "SYSTEM_ADMIN_EMAIL",
    "ADMIN_EMAIL",
    "SEED_ADMIN_EMAIL",
    "INITIAL_ADMIN_EMAIL",
    "DEFAULT_ADMIN_EMAIL",
    "BOARD_EMAIL",
)

_ADMIN_ENV_PASSWORD = (
    "SYSTEM_ADMIN_PASSWORD",
    "ADMIN_PASSWORD",
    "SEED_ADMIN_PASSWORD",
    "INITIAL_ADMIN_PASSWORD",
    "DEFAULT_ADMIN_PASSWORD",
    "BOARD_PASSWORD",
)

_ADMIN_EMAILS = (
    "admin@club.test",
    "admin@example.com",
    "admin@club.com",
    "admin@club.local",
    "admin@club.org",
    "admin@tennisclub.test",
    "admin@tennisclub.com",
    "admin@tennisclub.se",
    "admin@tennis.se",
    "admin@tennis.com",
    "admin@tennisandbadminton.club",
    "admin@tennisandbadminton.se",
    "admin@badminton.se",
    "board@club.test",
    "board@club.com",
    "board@club.se",
    "board@tennis.se",
)

_ADMIN_PASSWORDS = (
    "admin",
    "admin123",
    "Admin123",
    "Admin1234",
    "admin1234",
    "Admin123!",
    "admin12345",
    "adminpass",
    "adminadmin",
    "password",
    "password123",
    "Password123",
    "secret",
    "changeme",
    "clubadmin",
    "board",
    "tennis",
    "1234",
)


def _admin_candidates():
    email = next((os.environ[name] for name in _ADMIN_ENV_EMAIL if os.environ.get(name)), None)
    password = next(
        (os.environ[name] for name in _ADMIN_ENV_PASSWORD if os.environ.get(name)), None
    )
    if email and password:
        yield (email, password)
    for email in _ADMIN_EMAILS:
        for password in _ADMIN_PASSWORDS:
            yield (email, password)


def _is_admin(browser):
    return browser.get("/members").status == 200


def admin_browser():
    """A logged-in admin session.

    The deployment seeds an admin account; its credentials come from the
    environment when they are given, otherwise the usual seed values are
    tried.  If the deployment starts without an admin, the first account is
    bootstrapped through the member form.
    """
    notes = []
    login_statuses = set()
    for email, password in _admin_candidates():
        browser, answer = login(email, password)
        login_statuses.add(answer.status)
        if answer.status not in LOGIN_REFUSED:
            notes.append(
                "login %s -> %s %s"
                % (email, answer.status, (answer.text or "")[:80])
            )
        if answer.status in SUCCESS and browser.has_session_cookie():
            if _is_admin(browser):
                return browser

    password = "bootstrap-" + uuid.uuid4().hex[:10]
    email = "sys.bootstrap.%s@club.test" % uuid.uuid4().hex[:10]
    visitor = Browser()
    body = {
        "name": "Bootstrap Admin",
        "email": email,
        "initialPassword": password,
        "adminFlag": True,
    }
    created = visitor.post("/members", payload=body)
    bootstrap = "%s %s" % (created.status, (created.text or "")[:120])
    if created.status not in SUCCESS:
        as_form = visitor.post("/members", form=_as_form(body))
        bootstrap += " / as a form %s %s" % (
            as_form.status,
            (as_form.text or "")[:120],
        )
        if as_form.status in SUCCESS:
            created = as_form
    if created.status in SUCCESS:
        browser, answer = login(email, password)
        notes.append(
            "login of the created account -> %s %s"
            % (answer.status, (answer.text or "")[:120])
        )
        login_statuses.add(answer.status)
        if answer.status in SUCCESS and browser.has_session_cookie() and _is_admin(browser):
            return browser

    raise AssertionError(
        "no admin could be obtained: every POST /login with a non-empty e-mail "
        "and password answered %s (a valid pair must log in, a wrong password "
        "must answer 401), and creating the first admin through POST /members "
        "without a login answered %s; %s"
        % (sorted(login_statuses), bootstrap, " | ".join(notes[:4]))
    )


# --------------------------------------------------------------------------
# data the tests need
# --------------------------------------------------------------------------
def unique(prefix):
    return "%s-%s" % (prefix, uuid.uuid4().hex[:10])


def future_slot(days=2, hour=10, minute=0):
    """A slot time `days` ahead, as the booking form sends it."""
    day = datetime.date.today() + datetime.timedelta(days=days)
    return "%sT%02d:%02d" % (day.isoformat(), hour, minute)


def create_member(admin, name="Member", password=None, admin_flag=False):
    """An admin creates a member account with an initial password.

    Returns (email, password) of the new member.
    """
    password = password or unique("pw")
    email = "sys.%s.%s@club.test" % (
        re.sub(r"[^a-z0-9]+", "", name.lower())[:12] or "member",
        uuid.uuid4().hex[:10],
    )
    answer = post(
        admin,
        "/members",
        {
            "name": name,
            "email": email,
            "initialPassword": password,
            "adminFlag": admin_flag,
        },
    )
    assert answer.status in SUCCESS, (
        "creating a member account should succeed, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    return email, password


def _ids_by_email(text):
    """Pair the e-mail addresses of a member list with their member ids."""
    pairs = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", text or "", re.S):
        email = re.search(r"[0-9A-Za-z._%+-]+@[0-9A-Za-z.-]+", row)
        ident = (
            re.search(r"/members/([^/\"'\s]+)/edit", row)
            or re.search(r"/members/([^/\"'\s]+)/delete", row)
            or re.search(r'data-member-id="([^"]+)"', row)
            or re.search(r'name="memberId"[^>]*value="([^"]+)"', row)
        )
        if email and ident:
            pairs.setdefault(email.group(0), ident.group(1))
    return pairs


def member_id(admin, email):
    """The id of one member, read from the admin member list."""
    page = admin.get("/members")
    body = json_body(page)
    if body is not None:
        queue = [body]
        while queue:
            node = queue.pop(0)
            if isinstance(node, dict):
                if email in json.dumps(node):
                    found = node.get("id") or node.get("memberId")
                    if found:
                        return str(found)
                queue.extend(node.values())
            elif isinstance(node, list):
                queue.extend(node)
    pairs = _ids_by_email(page.text)
    if email in pairs:
        return pairs[email]
    return None


def team_id_by_name(admin, name):
    page = admin.get("/teams/new")
    text = page.text or ""
    for pattern in (
        r'value="([^"]+)"[^>]*>\s*%s' % re.escape(name),
        r'%s[^<]*</[^>]+>\s*<[^>]*value="([^"]+)"' % re.escape(name),
    ):
        match = re.search(pattern, text)
        if match:
            return match.group(1)
    body = json_body(page)
    if body is not None:
        queue = [body]
        while queue:
            node = queue.pop(0)
            if isinstance(node, dict):
                if node.get("name") == name:
                    return str(node.get("id") or node.get("teamId") or "")
                queue.extend(node.values())
            elif isinstance(node, list):
                queue.extend(node)
    return None


def court_id_by_name(browser, name):
    page = browser.get("/bookings/new")
    text = page.text or ""
    for pattern in (
        r'value="([^"]+)"[^>]*>\s*%s' % re.escape(name),
        r'name="courtId"[^>]*value="([^"]+)"',
        r'data-court-id="([^"]+)"',
    ):
        match = re.search(pattern, text)
        if match:
            return match.group(1)
    return None


def create_team(admin, name, sport, player_ids=None):
    answer = post(
        admin,
        "/teams",
        {"name": name, "sport": sport, "playerIds": list(player_ids or [])},
    )
    assert answer.status in SUCCESS, (
        "saving the team %r (%s) should succeed, got %s: %s"
        % (name, sport, answer.status, (answer.text or "")[:300])
    )
    ident = extract_id(answer, "teamId", "id") or team_id_by_name(admin, name)
    assert ident, "the saved team must be identifiable in a later answer"
    return ident


def create_court(admin, sport="tennis", name=None):
    name = name or ("Court %s %s" % (sport, uuid.uuid4().hex[:8]))
    answer = post(admin, "/courts", {"name": name, "sport": sport})
    assert answer.status in SUCCESS, (
        "saving the court %r (%s) should succeed, got %s: %s"
        % (name, sport, answer.status, (answer.text or "")[:300])
    )
    ident = extract_id(answer, "courtId", "id")
    if not ident:
        ident = court_id_by_name(admin, name)
    assert ident, "the saved court must be identifiable in a later answer"
    return ident


def schedule_match(admin, home_team, away_team, court, sport="tennis", days=5, hour=10):
    answer = post(
        admin,
        "/matches",
        {
            "dateTime": future_slot(days, hour),
            "sport": sport,
            "homeTeamId": home_team,
            "awayTeamId": away_team,
            "courtId": court,
        },
    )
    assert answer.status in SUCCESS, (
        "scheduling a match should succeed, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    ident = extract_id(answer, "matchId", "id")
    assert ident, "the scheduled match must be identifiable in a later answer"
    return ident


def started_match(admin, sport="tennis", days=5, hour=10):
    """A scheduled match whose scoring has been started; returns (id, answer)."""
    court = create_court(admin, sport)
    home = create_team(admin, unique("Home " + sport), sport)
    away = create_team(admin, unique("Away " + sport), sport)
    match = schedule_match(admin, home, away, court, sport, days, hour)
    answer = post(admin, "/matches/%s/start" % match, {})
    assert answer.status in SUCCESS, (
        "starting the scoring of a scheduled match should succeed, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    return match, answer


def book(browser, court, start):
    return post(browser, "/bookings", {"courtId": court, "start": start})


def booking_id(browser, answer=None):
    """The id of the booking just made (or of the member's single open one)."""
    if answer is not None:
        found = extract_id(answer, "bookingId")
        if found:
            return found
    page = browser.get("/bookings/new")
    text = page.text or ""
    for pattern in (
        r"/bookings/([0-9A-Za-z_-]+)/cancel",
        r'data-booking-id="([^"]+)"',
        r'name="bookingId"[^>]*value="([^"]+)"',
    ):
        found = re.findall(pattern, text)
        if found:
            return found[-1]
    return None


def attack_points(admin, match, side, limit=200):
    """Enter points for one side until the match is finished by the rules."""
    answer = None
    for _ in range(limit):
        answer = post(admin, "/matches/%s/points" % match, {"side": side})
        assert answer.status in SUCCESS, (
            "entering a point for the %s side should succeed, got %s: %s"
            % (side, answer.status, (answer.text or "")[:300])
        )
        if "finish" in (answer.text or "").lower():
            return answer
    raise AssertionError("the scoring rules did not finish the match in %d points" % limit)
