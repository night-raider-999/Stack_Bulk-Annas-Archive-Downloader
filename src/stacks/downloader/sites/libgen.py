"""Layout-tolerant extraction and live-domain discovery for Library Genesis."""

import json
import re
import time
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from stacks.constants import CONFIG_PATH


DOMAIN_DIRECTORY_URL = "https://shadowlibraries.github.io/DirectDownloads/libgen/"
FALLBACK_DOMAINS = ("libgen.li", "libgen.vg", "libgen.la", "libgen.bz", "libgen.gl")
DOMAIN_CACHE = CONFIG_PATH.parent / "libgen-domains.json"


def _valid_libgen_host(value):
    host = (urlparse(value).hostname or value or "").lower().strip(".")
    return host if re.fullmatch(r"(?:www\.)?libgen\.[a-z0-9.-]+", host) else None


def discover_libgen_domains(session=None, max_age=86400):
    """Return a validated live list, retaining the last good list offline."""
    now = time.time()
    try:
        cached = json.loads(DOMAIN_CACHE.read_text(encoding="utf-8"))
        domains = [host for value in cached.get("domains", []) if (host := _valid_libgen_host(value))]
        if domains and now - float(cached.get("checked_at", 0)) < max_age:
            return domains
    except Exception:
        domains = []

    try:
        client = session or requests.Session()
        response = client.get(DOMAIN_DIRECTORY_URL, timeout=(4, 8))
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        discovered = []
        for anchor in soup.find_all("a", href=True):
            host = _valid_libgen_host(anchor["href"])
            if host and host not in discovered:
                discovered.append(host)
        if discovered:
            DOMAIN_CACHE.parent.mkdir(parents=True, exist_ok=True)
            temporary = DOMAIN_CACHE.with_suffix(".tmp")
            temporary.write_text(json.dumps({"checked_at": now, "domains": discovered}), encoding="utf-8")
            temporary.replace(DOMAIN_CACHE)
            return discovered
    except Exception:
        pass
    return domains or list(FALLBACK_DOMAINS)


def _valid_isbn(value):
    digits = re.sub(r"[^0-9Xx]", "", str(value or ""))
    if len(digits) == 13 and digits.isdigit():
        return sum((1 if index % 2 == 0 else 3) * int(char) for index, char in enumerate(digits[:-1])) % 10 == (-int(digits[-1])) % 10
    if len(digits) == 10 and re.fullmatch(r"[0-9]{9}[0-9Xx]", digits):
        values = [int(char) for char in digits[:9]] + [10 if digits[-1].lower() == "x" else int(digits[-1])]
        return sum((10 - index) * value for index, value in enumerate(values)) % 11 == 0
    return False


def extract_isbns(text):
    """Return checksum-valid ISBNs in stable order from loosely formatted metadata."""
    found = []
    for candidate in re.findall(r"(?<!\d)(?:97[89][\d -]{10,16}\d|\d[\d -]{7,13}[\dXx])(?!\d)", text or ""):
        normalized = re.sub(r"[^0-9Xx]", "", candidate).upper()
        if _valid_isbn(normalized) and normalized not in found:
            found.append(normalized)
    return found


def expand_libgen_routes(d, links, md5, isbns=(), bibliographic_queries=()):
    """Add current independently testable LibGen hosts for every valid MD5.

    Anna's metadata does not list LibGen for every record even when a current
    LibGen instance can resolve that MD5.  The route is deterministic, so its
    absence from Anna must not suppress this independent fallback family.
    """
    normalized = str(md5 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{32}", normalized):
        return links
    existing = {item.get("url") for item in links}
    expanded = list(links)
    for host in discover_libgen_domains(getattr(d, "session", None)):
        url = f"https://{host}/ads.php?md5={normalized}"
        if url not in existing:
            expanded.append({
                "url": url,
                "domain": host,
                "text": f"LibGen live mirror · {host}",
                "type": "libgen_fallback",
            })
            existing.add(url)
    # Anna occasionally has a byte-level file absent from LibGen while LibGen
    # has the same published work under another MD5. A checksum-valid ISBN is
    # the safest cross-index bridge. These searches stay behind exact routes.
    for isbn in list(isbns or ())[:2]:
        if not _valid_isbn(isbn):
            continue
        query = urlencode([
            ("req", re.sub(r"[^0-9Xx]", "", isbn).upper()),
            ("columns[]", "i"),
            ("objects[]", "f"),
            ("objects[]", "e"),
        ])
        for host in discover_libgen_domains(getattr(d, "session", None)):
            url = f"https://{host}/index.php?{query}"
            if url not in existing:
                expanded.append({
                    "url": url,
                    "domain": host,
                    "text": f"LibGen ISBN fallback · {host}",
                    "type": "libgen_search_fallback",
                })
                existing.add(url)
    for search_term in list(bibliographic_queries or ())[:1]:
        normalized_term = re.sub(r"\s+", " ", str(search_term or "")).strip()
        meaningful_tokens = re.findall(r"[a-z0-9]+", normalized_term.lower())
        meaningful_tokens = [token for token in meaningful_tokens if token not in {"a", "an", "the", "of", "and"}]
        if len(meaningful_tokens) < 3:
            continue
        query = urlencode([
            ("req", normalized_term),
            ("columns[]", "t"),
            ("columns[]", "a"),
            ("objects[]", "f"),
            ("objects[]", "e"),
        ])
        for host in discover_libgen_domains(getattr(d, "session", None)):
            url = f"https://{host}/index.php?{query}"
            if url not in existing:
                expanded.append({
                    "url": url,
                    "domain": host,
                    "text": f"LibGen title/author fallback · {host}",
                    "type": "libgen_search_fallback",
                })
                existing.add(url)
    return expanded


def is_libgen_domain(url):
    host = (urlparse(url).hostname or "").lower()
    return (
        host.startswith("libgen.")
        or ".libgen." in host
        or host.endswith("booksdl.lc")
        or (host.startswith("libgen") and host.endswith(".onion"))
    )


def parse_libgen_download_link(d, html_content, mirror_url, md5):
    """Prefer signed GET routes; ignore MD5-bearing language/navigation links."""
    soup = BeautifulSoup(html_content or "", "html.parser")
    expected = (md5 or "").lower()
    candidates = []
    elements = list(soup.find_all("a", href=True)) + list(soup.find_all(attrs={"data-href": True}))
    for anchor in elements:
        raw_href = anchor.get("href") or anchor.get("data-href") or ""
        href = urljoin(mirror_url, raw_href.strip())
        parsed = urlparse(href)
        query = parse_qs(parsed.query)
        route_md5 = (query.get("md5") or [""])[0].lower()
        path = parsed.path.lower()
        text = anchor.get_text(" ", strip=True).lower()
        signed_get = path.endswith("/get.php") and bool((query.get("key") or [""])[0])
        semantic_download = path.startswith(("/get/", "/download/")) and "download" in text
        if route_md5 == expected and (signed_get or semantic_download):
            candidates.append((0 if signed_get else 1, href))
    if candidates:
        selected = min(candidates)[1]
        d.logger.debug("Found signed Libgen download route: %s", selected)
        return selected
    # Some mirrors moved the signed route into a form action.
    for form in soup.find_all("form", action=True):
        href = urljoin(mirror_url, form["action"].strip())
        parsed = urlparse(href)
        query = parse_qs(parsed.query)
        route_md5 = (query.get("md5") or [""])[0].lower()
        if parsed.path.lower().endswith("/get.php") and route_md5 == expected and (query.get("key") or [""])[0]:
            return href
    return None


def parse_libgen_search_candidates(html_content, mirror_url, search_term, desired_extension=None):
    """Extract same-work candidates without depending on one table layout."""
    normalized_isbn = re.sub(r"[^0-9Xx]", "", str(search_term or "")).upper()
    isbn_search = _valid_isbn(normalized_isbn)
    query_tokens = re.findall(r"[a-z0-9]+", str(search_term or "").lower())
    query_tokens = [token for token in query_tokens if token not in {"a", "an", "the", "of", "and"} and len(token) > 1]
    desired = str(desired_extension or "").lower().lstrip(".")
    soup = BeautifulSoup(html_content or "", "html.parser")
    candidates = []
    seen = set()
    for anchor in soup.find_all("a", href=True):
        href = urljoin(mirror_url, anchor["href"].strip())
        parsed = urlparse(href)
        if not parsed.path.lower().endswith("/ads.php"):
            continue
        candidate_md5 = (parse_qs(parsed.query).get("md5") or [""])[0].lower()
        if not re.fullmatch(r"[0-9a-f]{32}", candidate_md5) or candidate_md5 in seen:
            continue
        container = anchor.find_parent("tr") or anchor.find_parent(["article", "li", "div"]) or anchor.parent
        row_text = container.get_text(" ", strip=True) if container else anchor.get_text(" ", strip=True)
        if isbn_search:
            normalized_row = re.sub(r"[^0-9Xx]", "", row_text).upper()
            if normalized_isbn not in normalized_row:
                continue
        else:
            row_tokens = set(re.findall(r"[a-z0-9]+", row_text.lower()))
            # Title + author fallback is deliberately strict: every meaningful
            # query token must occur in the same result row.
            if len(query_tokens) < 3 or not all(token in row_tokens for token in query_tokens):
                continue
        extension_match = re.search(r"\b(PDF|EPUB|MOBI|AZW3?|DJVU|FB2|RTF|TXT|CBR|CBZ)\b", row_text, re.I)
        extension = extension_match.group(1).lower() if extension_match else ""
        score = 100 + (40 if desired and extension == desired else 0)
        candidates.append((score, href, candidate_md5))
        seen.add(candidate_md5)
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [(href, candidate_md5) for _, href, candidate_md5 in candidates]
