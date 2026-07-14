import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse


def _is_ipfs_gateway_url(url):
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc) and "/ipfs/" in parsed.path


def _is_direct_file_response(response):
    content_type = response.headers.get("content-type", "").lower()
    disposition = response.headers.get("content-disposition", "").lower()
    document_types = ("text/", "html", "json", "xml", "javascript")
    return (
        response.status_code in (200, 206)
        and (
            "attachment" in disposition
            or "filename=" in disposition
            or not any(marker in content_type for marker in document_types)
        )
    )


def _looks_challenged_html(html):
    lowered = (html or "").lower()
    title_match = re.search(r"<title[^>]*>(.*?)</title>", lowered, re.I | re.S)
    title = title_match.group(1) if title_match else ""
    visible = re.sub(r"<(?:script|style)[^>]*>.*?</(?:script|style)>", " ", lowered, flags=re.I | re.S)
    visible = re.sub(r"<[^>]+>", " ", visible)
    visible = re.sub(r"\s+", " ", visible)[:12000]
    return (
        any(marker in title for marker in ("ddos-guard", "checking your browser", "just a moment"))
        or any(marker in visible for marker in (
            "checking your browser before accessing", "complete the security check",
            "verify you are human", "service temporarily unavailable", "503 service",
        ))
        or ("hcaptcha" in lowered and "h-captcha" in lowered and len(visible) < 3000)
    )


def _challenge_solve_available(d, mirror_url):
    cooldowns = getattr(d, '_flaresolverr_cooldowns', None)
    if cooldowns is None:
        cooldowns = {}
        d._flaresolverr_cooldowns = cooldowns
    parsed = urlparse(mirror_url)
    route = "tor" if any(str(value).startswith("socks") for value in d.session.proxies.values()) else "direct"
    # A failed protected page must cool down only that exact route. Anna's
    # numbered partner pages are independent, and a Tor circuit is independent
    # from the direct connection; poisoning the whole hostname discarded every
    # healthy sibling mirror after one transient failure.
    challenge_key = f"{route}:{parsed.scheme}://{parsed.netloc}{parsed.path}"
    return cooldowns.get(challenge_key, 0) <= time.monotonic(), challenge_key, cooldowns


def _solve_browser_challenge(d, url):
    """Prefer the native browser session, then retain FlareSolverr as fallback."""
    tor_proxy = d.session.proxies.get("https") or d.session.proxies.get("http")
    if tor_proxy and str(tor_proxy).startswith("socks"):
        from stacks.downloader.webview_session import solve_with_webview
        browser_timeout = 40 if ".onion" in urlparse(url).netloc.lower() else 25
        success, cookies, html_content = solve_with_webview(
            d, url, timeout=browser_timeout, proxy_url=tor_proxy,
        )
        if success:
            d.logger.info("Tor browser challenge completed with an isolated WebView2 session")
            return success, cookies, html_content
        return False, {}, ""
    if getattr(d, "browser_helper_first", True):
        from stacks.downloader.trusted_browser import solve_with_trusted_browser
        success, cookies, html_content = solve_with_trusted_browser(d, url, timeout=75)
        if success:
            return success, cookies, html_content
    from stacks.downloader.webview_session import solve_with_webview
    success, cookies, html_content = solve_with_webview(d, url, timeout=45)
    if success:
        d.logger.info("Browser challenge completed with the native WebView2 session")
        return success, cookies, html_content
    if d.flaresolverr_url:
        return d.solve_with_flaresolverr(url)
    return False, {}, ""


def download_from_mirror(d, mirror_url, mirror_type, md5, title=None, resume_attempts=3, subfolder=None, allow_tor=True):
    """
    Download from any mirror with stale cookie handling.

    Logic:
    - slow_download: Use pre-warmed cookies with direct HTTP requests
    - external_mirror: Try direct, use FlareSolverr on 403 (with cookie refresh)

    Args:
        subfolder: Subfolder path to save file to (optional)
    """
    try:
        if mirror_type == 'preservation_torrent':
            from stacks.downloader.torrent import download_from_torrent
            return download_from_torrent(d, mirror_url, md5, title=title, subfolder=subfolder)

        if mirror_type in ('libgen_fallback', 'libgen_search_fallback') and allow_tor:
            # These deterministic routes exist specifically for records where
            # Anna did not list LibGen. Current LibGen frontends are protected
            # or blocked directly on many networks, while Tor is the proven
            # high-hit-rate route; skip the expensive direct/WebView detour.
            from stacks.downloader.tor_route import try_via_tor
            return try_via_tor(
                d, mirror_url, mirror_type, md5, title,
                resume_attempts, subfolder,
            )

        if mirror_type == 'libgen_search_fallback':
            from stacks.downloader.sites.libgen import parse_libgen_search_candidates
            isbn = (parse_qs(urlparse(mirror_url).query).get('req') or [''])[0]
            desired_extension = Path(title or '').suffix
            response = d.session.get(mirror_url, timeout=(8, 30))
            response.raise_for_status()
            candidates = parse_libgen_search_candidates(
                response.text, response.url or mirror_url, isbn, desired_extension,
            )
            if not candidates:
                d.logger.info("LibGen has no same-ISBN candidate on %s", urlparse(mirror_url).netloc)
                return None
            for candidate_url, candidate_md5 in candidates[:6]:
                d.logger.info("Trying same-ISBN LibGen copy %s", candidate_md5)
                result = download_from_mirror(
                    d, candidate_url, 'external_mirror', candidate_md5,
                    title=title, resume_attempts=resume_attempts,
                    subfolder=subfolder, allow_tor=False,
                )
                if result:
                    # Preserve the requested identity in history: this is a
                    # speed-first bibliographic copy, not an exact checksum.
                    d.last_actual_md5 = candidate_md5
                    d.last_checksum_match = candidate_md5.lower() == str(md5 or '').lower()
                    return result
            return None

        if mirror_type in ('slow_download', 'slow_download_waitlist'):
            d.logger.debug("Accessing slow download (via cookies)")

            # Try to load cached cookies for this domain (uses current working domain)
            d.load_cached_cookies()

            if callable(getattr(d, 'status_callback', None)):
                d.status_callback("Accessing slow download page...")

            try:
                # Try to fetch the slow_download page with cookies
                response = d.session.get(mirror_url, timeout=(8, 30))

                # If we get a challenge page (403/503), solve it with FlareSolverr
                response_html = response.text
                if response.status_code in [403, 503] or _looks_challenged_html(response_html):
                    can_solve, challenge_route, cooldowns = _challenge_solve_available(d, mirror_url)
                    if not can_solve:
                        d.logger.info("Skipping repeated browser challenge for %s", challenge_route)
                        return None

                    d.logger.warning(f"Got {response.status_code}, solving challenge with FlareSolverr...")

                    if callable(getattr(d, 'status_callback', None)):
                        d.status_callback("Solving browser challenge...")

                    # Solve challenge for THIS specific URL
                    success, cookies, html_content = _solve_browser_challenge(d, mirror_url)

                    if not success:
                        cooldowns[challenge_route] = time.monotonic() + 600
                        d.logger.error("Protected browser route failed")
                        if allow_tor:
                            from stacks.downloader.tor_route import try_via_tor
                            return try_via_tor(d, mirror_url, mirror_type, md5, title, resume_attempts, subfolder)
                        return None

                    cooldowns.pop(challenge_route, None)

                    if callable(getattr(d, 'status_callback', None)):
                        d.status_callback("Extracting download link...")

                    browser_url = getattr(d, 'last_browser_url', None) or mirror_url
                    download_link = (
                        getattr(d, 'last_browser_resolved_url', None)
                        or d.parse_download_link_from_html(html_content, md5, browser_url)
                    )

                    if callable(getattr(d, 'status_callback', None)):
                        d.status_callback("Downloading file...")

                    d.logger.info("Found download URL via FlareSolverr, downloading...")
                    browser_download = getattr(d, 'last_browser_download_path', None)
                    if browser_download:
                        from stacks.downloader.direct import adopt_browser_download
                        return adopt_browser_download(
                            d, browser_download, download_link or browser_url, title=title, md5=md5,
                            subfolder=subfolder, allow_md5_mismatch=not getattr(d, 'require_exact_md5', False),
                        )
                    if not download_link:
                        d.logger.warning("Could not find download link")
                        return None
                    return d.download_direct(download_link, title=title, resume_attempts=resume_attempts, md5=md5, subfolder=subfolder)

                response.raise_for_status()

                if callable(getattr(d, 'status_callback', None)):
                    d.status_callback("Extracting download link...")

                download_link = d.parse_download_link_from_html(response_html, md5, mirror_url)
                if not download_link:
                    d.logger.warning("Could not find download link")
                    return None

                if callable(getattr(d, 'status_callback', None)):
                    d.status_callback("Downloading file...")

                d.logger.info("Found download URL, downloading...")
                return d.download_direct(download_link, title=title, resume_attempts=resume_attempts, md5=md5, subfolder=subfolder)

            except Exception as e:
                d.logger.error(f"Error accessing slow_download page: {e}")
                if allow_tor:
                    from stacks.downloader.tor_route import try_via_tor
                    return try_via_tor(d, mirror_url, mirror_type, md5, title, resume_attempts, subfolder)
                return None
        
        else:  # external_mirror
            d.logger.debug(f"Accessing external mirror: {mirror_url}")
            tolerate_mismatch = not getattr(d, 'require_exact_md5', False)

            # IPFS gateway URLs are already direct file routes. Treating their
            # binary response as HTML discards a healthy mirror and can also
            # buffer a large book in memory before failing to find an <a> tag.
            if _is_ipfs_gateway_url(mirror_url):
                result = d.download_direct(
                    mirror_url, title=title, resume_attempts=resume_attempts,
                    md5=md5, subfolder=subfolder, allow_md5_mismatch=tolerate_mismatch,
                )
                if result or not allow_tor:
                    return result
                from stacks.downloader.tor_route import try_via_tor
                return try_via_tor(d, mirror_url, mirror_type, md5, title, resume_attempts, subfolder)

            # Try to load cached cookies for this mirror
            d.load_cached_cookies(domain=mirror_url)

            try:
                response = d.session.get(mirror_url, timeout=(8, 30), stream=True)

                # Future mirror layouts may redirect straight to bytes instead
                # of an HTML landing page. Detect that by response semantics,
                # not by a site-specific DOM layout.
                if _is_direct_file_response(response):
                    direct_url = response.url or mirror_url
                    response.close()
                    return d.download_direct(
                        direct_url, title=title, resume_attempts=resume_attempts,
                        md5=md5, subfolder=subfolder, allow_md5_mismatch=tolerate_mismatch,
                    )

                # Browser-protected sites commonly use either 403 or 503.
                response_html = response.text
                if response.status_code in (403, 503) or _looks_challenged_html(response_html):
                    d.logger.warning("Got %s - opening a silent native browser session", response.status_code)
                    if callable(getattr(d, 'status_callback', None)):
                        d.status_callback("Solving browser challenge...")
                    success, cookies, html_content = _solve_browser_challenge(d, mirror_url)
                    if success:
                        browser_url = getattr(d, 'last_browser_url', None) or mirror_url
                        download_link = (
                            getattr(d, 'last_browser_resolved_url', None)
                            or d.parse_download_link_from_html(html_content, md5, browser_url)
                        )
                        browser_download = getattr(d, 'last_browser_download_path', None)
                        if browser_download:
                            from stacks.downloader.direct import adopt_browser_download
                            return adopt_browser_download(
                                d, browser_download, download_link or browser_url, title=title, md5=md5,
                                subfolder=subfolder, allow_md5_mismatch=tolerate_mismatch,
                            )
                        if download_link:
                            return d.download_direct(download_link, title=title, resume_attempts=resume_attempts, md5=md5, subfolder=subfolder, allow_md5_mismatch=tolerate_mismatch)
                    d.logger.warning("Browser challenge could not be completed")
                    if allow_tor:
                        from stacks.downloader.tor_route import try_via_tor
                        return try_via_tor(d, mirror_url, mirror_type, md5, title, resume_attempts, subfolder)
                    return None

                response.raise_for_status()

                if callable(getattr(d, 'status_callback', None)):
                    d.status_callback("Extracting download link...")

                download_link = d.parse_download_link_from_html(response_html, md5, mirror_url)
                if not download_link:
                    d.logger.warning("Could not find download link")
                    return None

                if callable(getattr(d, 'status_callback', None)):
                    d.status_callback("Downloading file...")

                return d.download_direct(download_link, title=title, resume_attempts=resume_attempts, md5=md5, subfolder=subfolder, allow_md5_mismatch=tolerate_mismatch)

            except Exception as e:
                d.logger.error(f"Error accessing external mirror: {e}")
                if allow_tor:
                    from stacks.downloader.tor_route import try_via_tor
                    return try_via_tor(d, mirror_url, mirror_type, md5, title, resume_attempts, subfolder)
                return None
    
    except Exception as e:
        d.logger.error(f"Error downloading from mirror: {e}")
        return None
