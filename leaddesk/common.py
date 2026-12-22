import re
from urllib.parse import urlsplit, urlunsplit


class RuleError(ValueError):
    """An operation needs a correction or a new human approval."""


def clean_text(value, limit=500):
    return str(value or "").strip()[:limit]


def valid_email(value):
    value = str(value or "").strip()
    if len(value) > 254 or not value.isascii():
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}", value))


def normalize_url(value):
    value = clean_text(value, 2000)
    if not value:
        raise RuleError("Enter a website address.")
    if "://" not in value:
        value = "https://" + value
    try:
        p = urlsplit(value)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            raise ValueError()
        host = p.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        if p.port not in (None, 80, 443) or any(c.isspace() for c in value):
            raise ValueError()
        if ":" in host:
            host = "[" + host + "]"
        netloc = host + (":" + str(p.port) if p.port else "")
        return urlunsplit((p.scheme, netloc, p.path or "/", p.query, ""))
    except (ValueError, UnicodeError):
        raise RuleError("Use a normal public http or https website address.") from None


def domain_key(url):
    host = urlsplit(normalize_url(url)).hostname.lower()
    return host.removeprefix("www.")


def reserved_email(address):
    host = address.rsplit("@", 1)[-1].lower()
    return any(host == x or host.endswith("." + x) for x in ("example", "invalid", "test", "localhost", "example.com", "example.org", "example.net"))
