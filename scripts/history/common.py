"""Shared helpers for the historical backfill scripts."""
import sys
import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

# An honest, identifiable user agent. If a site refuses it we do not disguise
# the request; that source is then entered by hand instead.
UA = ("well-being-index-backfill/1.0 (academic research; "
      "+https://github.com/markgsheppard/Well-Being-Index)")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept": "*/*"})
_robots = {}


def allowed(url):
    """True when the site's robots.txt lets a generic crawler read this path."""
    p = urlparse(url)
    base = "%s://%s" % (p.scheme, p.netloc)
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = SESSION.get(base + "/robots.txt", timeout=20)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except Exception:  # noqa: BLE001
            rp.parse([])
        _robots[base] = rp
    return _robots[base].can_fetch(UA, url) and _robots[base].can_fetch("*", url)


def get(url, tries=2, timeout=45, **kw):
    if not allowed(url):
        raise RuntimeError("robots.txt disallows %s" % url)
    last = None
    for i in range(tries):
        try:
            r = SESSION.get(url, timeout=timeout, **kw)
            if r.status_code == 200:
                return r
            last = "HTTP %s" % r.status_code
            if r.status_code in (401, 403, 404):
                break
        except Exception as e:  # noqa: BLE001
            last = repr(e)[:200]
        time.sleep(3 * (i + 1))
    raise RuntimeError("%s -> %s" % (url, last))


def log(*a):
    print(*a, flush=True)
    sys.stdout.flush()
