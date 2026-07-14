"""App-only Tor routing for onion-capable and network-blocked mirrors."""

from contextlib import contextmanager
from urllib.parse import urlparse, urlunparse
import requests
import time


TOR_PROXY = "socks5h://127.0.0.1:19050"
ZLIB_ONIONS = (
    "bookszlibb74ugqojhzhg2a63w5i2atv5bqarulgczawnbmsb6s6qead.onion",
)


def _ensure_tor(d):
    try:
        response = requests.post(
            "http://127.0.0.1:7788/api/services/tor/ensure", json={}, timeout=85,
            proxies={"http": None, "https": None},
        )
        result = response.json()
        if response.ok and result.get("success"):
            return True
        d.logger.info("Tor route unavailable: %s", result.get("error", "unknown error"))
    except Exception as exc:
        d.logger.info("Tor route unavailable: %s", exc)
    return False


def _new_tor_identity(d):
    for control_attempt in range(2):
        try:
            response = requests.post(
                "http://127.0.0.1:7788/api/services/tor/new-identity", json={}, timeout=15,
                proxies={"http": None, "https": None},
            )
            result = response.json()
            if response.ok and result.get("success"):
                if result.get("changed"):
                    d.logger.info("Tor switched subsequent requests to clean circuits")
                    return True
                retry_after = float(result.get("retry_after") or 0)
                if result.get("rate_limited") and control_attempt == 0 and retry_after <= 10:
                    time.sleep(max(.2, retry_after + .2))
                    continue
                return True
            d.logger.info("Tor circuit refresh unavailable: %s", result.get("error", "unknown error"))
        except Exception as exc:
            d.logger.info("Tor circuit refresh unavailable: %s", exc)
        break
    return False


def _tor_urls(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    urls = []
    if "z-lib" in host or "zlibrary" in host or host.startswith("1lib."):
        for onion in ZLIB_ONIONS:
            urls.append(urlunparse(("http", onion, parsed.path, parsed.params, parsed.query, parsed.fragment)))
    urls.append(url)
    return list(dict.fromkeys(urls))


@contextmanager
def tor_session(d):
    original = dict(d.session.proxies)
    d.session.proxies.update({"http": TOR_PROXY, "https": TOR_PROXY})
    try:
        yield
    finally:
        d.session.proxies.clear()
        d.session.proxies.update(original)


def try_via_tor(d, mirror_url, mirror_type, md5, title, resume_attempts, subfolder):
    if mirror_type == "preservation_torrent" or not _ensure_tor(d):
        return None
    from stacks.downloader.mirrors import download_from_mirror
    if hasattr(d, "status_callback"):
        d.status_callback("Trying a private Tor route...")
    with tor_session(d):
        for candidate in _tor_urls(mirror_url):
            for circuit_attempt in range(2):
                _new_tor_identity(d)
                d.logger.info(
                    "Trying mirror through Tor%s (circuit %s/2)",
                    " onion service" if ".onion" in candidate else "",
                    circuit_attempt + 1,
                )
                result = download_from_mirror(
                    d, candidate, mirror_type, md5, title=title,
                    resume_attempts=resume_attempts, subfolder=subfolder, allow_tor=False,
                )
                if result:
                    return result
    return None
