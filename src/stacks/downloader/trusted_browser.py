"""Use an installed browser helper without reading or copying its profile."""

from urllib.parse import urlparse

import requests


def solve_with_trusted_browser(d, url, timeout=75):
    d.last_browser_download_path = None
    d.last_browser_resolved_url = None
    try:
        response = requests.post(
            "http://127.0.0.1:7788/api/browser-helper/solve",
            json={"url": url, "timeout": timeout},
            timeout=timeout + 15,
            proxies={"http": None, "https": None},
        )
        result = response.json()
        if not response.ok or not result.get("success"):
            d.logger.info("Trusted Chrome session was unavailable: %s", result.get("error", "unknown error"))
            return False, {}, ""
        d.last_browser_url = result.get("url") or url
        d.last_browser_download_path = result.get("download_path")
        d.last_browser_resolved_url = result.get("resolved_url")
        if result.get("download_error"):
            d.logger.info("Chrome transfer note: %s", result["download_error"])
        d.logger.info("Protected page completed in the existing Chrome session for %s", urlparse(url).hostname)
        return True, {}, result.get("html") or ""
    except Exception as exc:
        d.logger.info("Trusted Chrome session failed: %s", exc)
        return False, {}, ""
