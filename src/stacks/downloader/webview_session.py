"""Request a real WebView2 session from the Windows desktop host."""

from urllib.parse import urlparse
import requests


def solve_with_webview(d, url, timeout=45, proxy_url=None):
    d.last_browser_download_path = None
    d.last_browser_resolved_url = None
    try:
        response = requests.post(
            "http://127.0.0.1:7788/api/browser-session/solve",
            json={"url": url, "timeout": timeout, "proxy_url": proxy_url},
            proxies={"http": None, "https": None},
            # A same-host protected request may wait behind one bounded active
            # session before receiving its own full browser timeout.
            timeout=(timeout * 2) + 35,
        )
        result = response.json()
        if not response.ok or not result.get("success"):
            d.logger.info("Silent WebView2 session was unavailable: %s", result.get("error", "unknown error"))
            return False, {}, ""
        d.last_browser_url = result.get("url") or url
        d.last_browser_download_path = result.get("download_path")
        d.last_browser_resolved_url = result.get("resolved_url")
        cookies = {}
        host = urlparse(url).hostname
        for pair in str(result.get("document_cookie") or "").split(";"):
            name, separator, value = pair.strip().partition("=")
            if separator and name:
                cookies[name] = value
                d.session.cookies.set(name, value, domain=host, path="/")
        for cookie in result.get("cookies") or []:
            name, value = cookie.get("name"), cookie.get("value")
            if name and value is not None:
                cookies[name] = value
                d.session.cookies.set(name, value, domain=cookie.get("domain") or host, path=cookie.get("path") or "/")
        if cookies:
            d.save_cookies_to_cache(cookies, domain=url)
        return True, cookies, result.get("html") or ""
    except Exception as exc:
        d.logger.info("Silent WebView2 session failed: %s", exc)
        return False, {}, ""
