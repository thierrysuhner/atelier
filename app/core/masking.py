"""Secrets out of what we log: the recorder's sessions (step 27) and the agents' tool calls
(step 40) use the same rule."""

import re

from app.tools.gateway_proxy import SECRET_WORDS

MASK = "•••"
# "Authorization: Bearer eyJ…" and "token=Basic dXNl…": the scheme and the credential.
_SCHEME = r"(?:(?:Bearer|Basic|Digest|Token|Negotiate)\s+)?"
_PAIR = re.compile(
    rf'("?)([\w-]*(?:{SECRET_WORDS})[\w-]*)\1(\s*[=:]\s*)("[^"]*"|{_SCHEME}[^\s&,;}}]+)', re.I
)
# A cookie header holds several pairs ("Cookie: a=1; sid=2"): masked to the end of the line.
_COOKIE_LINE = re.compile(r'("?)([\w-]*cookie[\w-]*)\1(\s*:\s*)(?!["\s])([^\r\n]+)', re.I)


def mask_text(text: str) -> str:
    """key=value and "key": "value" pairs whose key looks like a secret; for a credential
    with its scheme (Bearer, Basic) both words, for a cookie header the whole line."""

    def masked(m: re.Match) -> str:
        return f"{m.group(1)}{m.group(2)}{m.group(1)}{m.group(3)}{MASK}"

    return _PAIR.sub(masked, _COOKIE_LINE.sub(masked, text))
