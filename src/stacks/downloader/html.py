import re
import html as html_lib
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote, urlparse, urljoin
import requests
from bs4 import BeautifulSoup
from stacks.downloader.sites.zlib import parse_zlib_download_link, is_zlib_domain
from stacks.downloader.sites.libgen import expand_libgen_routes, extract_isbns, is_libgen_domain, parse_libgen_download_link
from stacks.constants import LEGAL_FILES, ANNAS_ARCHIVE_DOMAINS
from stacks.utils.domainutils import get_working_domain, try_domains_until_success


def _probe_direct_file_mirror(d, mirror):
    """Return bounded probe latency when a direct-file route is healthy."""
    session = requests.Session()
    session.trust_env = False
    session.headers.update(d.session.headers)
    session.proxies.update(d.session.proxies)
    started = time.monotonic()
    try:
        response = session.get(
            mirror["url"], headers={"Range": "bytes=0-0"}, stream=True,
            timeout=(2, 4), allow_redirects=True,
        )
        content_type = response.headers.get("content-type", "").lower()
        disposition = response.headers.get("content-disposition", "").lower()
        healthy = response.status_code in (200, 206) and (
            "attachment" in disposition
            or "filename=" in disposition
            or not any(marker in content_type for marker in (
                "text/", "html", "json", "xml", "javascript",
            ))
        )
        response.close()
        return (time.monotonic() - started) * 1000 if healthy else None
    except requests.RequestException:
        return None
    finally:
        session.close()


def _prioritize_healthy_direct_files(d, links):
    """Race raw gateways briefly; promote only proven healthy candidates."""
    candidates = [
        mirror for mirror in links
        if mirror.get("type") == "external_mirror"
        and "/ipfs/" in urlparse(mirror.get("url", "")).path
    ]
    if not candidates:
        return links

    healthy = []
    with ThreadPoolExecutor(max_workers=min(12, len(candidates))) as executor:
        futures = {executor.submit(_probe_direct_file_mirror, d, mirror): mirror for mirror in candidates}
        for future in as_completed(futures):
            latency = future.result()
            if latency is not None:
                mirror = futures[future]
                mirror["probe_latency_ms"] = round(latency)
                healthy.append(mirror)

    healthy.sort(key=lambda mirror: mirror["probe_latency_ms"])
    healthy_urls = {mirror["url"] for mirror in healthy}
    candidate_urls = {mirror["url"] for mirror in candidates}
    other_routes = [mirror for mirror in links if mirror.get("url") not in candidate_urls]
    unproven = [mirror for mirror in candidates if mirror.get("url") not in healthy_urls]
    if healthy:
        d.logger.info(
            "Promoting %s healthy direct mirror(s); fastest probe %sms",
            len(healthy), healthy[0]["probe_latency_ms"],
        )
    return healthy + other_routes + unproven


def _parse_ipfs_gateway_links(html_content, base_url):
    """Extract every direct IPFS gateway published by a live catalog page."""
    soup = BeautifulSoup(html_content or "", 'html.parser')
    routes = []
    seen = set()
    for anchor in soup.find_all('a', href=True):
        href = urljoin(base_url, anchor['href'].strip())
        parsed = urlparse(href)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc or '/ipfs/' not in parsed.path:
            continue
        if href in seen:
            continue
        seen.add(href)
        routes.append({
            'url': href,
            'domain': parsed.netloc,
            'text': anchor.get_text(" ", strip=True) or 'Content-addressed replica',
            'type': 'external_mirror',
        })
    return routes


def _discover_ipfs_gateway_links(d, soup, page_url):
    """Follow Anna's live IPFS index instead of hard-coding gateway hosts."""
    index_urls = []
    for anchor in soup.find_all('a', href=True):
        href = anchor['href'].strip()
        if '/ipfs_downloads/' in href:
            full_url = urljoin(page_url, href)
            if full_url not in index_urls:
                index_urls.append(full_url)

    discovered = []
    seen = set()
    for index_url in index_urls:
        html_content = ""
        final_url = index_url
        try:
            # Mirror discovery runs in the scraper worker. Keep optional index
            # expansion tightly bounded so a protected gateway list cannot
            # consume the worker heartbeat window or delay usable partners.
            response = d.session.get(index_url, timeout=8)
            final_url = response.url or index_url
            if response.status_code in (403, 503):
                d.logger.info(
                    "Live IPFS gateway index is browser-protected; continuing with independent mirrors"
                )
            else:
                response.raise_for_status()
                html_content = response.text
        except Exception as exc:
            d.logger.info("Could not expand live IPFS gateway index: %s", exc)

        for route in _parse_ipfs_gateway_links(html_content, final_url):
            if route['url'] not in seen:
                seen.add(route['url'])
                discovered.append(route)

    if discovered:
        d.logger.info(
            "Discovered %s live IPFS routes across %s gateway hosts",
            len(discovered), len({route['domain'] for route in discovered}),
        )
    return discovered

def parse_download_link_from_html(d, html_content, md5, mirror_url=None):
        """
        Parse HTML to extract the actual download link.
        Uses site-specific scrapers when available, otherwise falls back to generic parsing.

        Args:
            d: Downloader instance
            html_content: HTML content from the mirror
            md5: MD5 hash of the file
            mirror_url: URL of the mirror (used for site-specific scrapers)

        Returns:
            Download URL or None
        """
        # Try site-specific scrapers first
        if mirror_url:
            # Z-Library sites
            if is_zlib_domain(mirror_url):
                d.logger.debug("Using Z-Library specific scraper")
                download_link = parse_zlib_download_link(d, html_content, mirror_url)
                if download_link:
                    return download_link
                d.logger.debug("Z-Library scraper didn't find link, falling back to generic parser")
            if is_libgen_domain(mirror_url):
                download_link = parse_libgen_download_link(d, html_content, mirror_url, md5)
                if download_link:
                    return download_link

        # Fall back to generic parsing
        soup = BeautifulSoup(html_content, 'html.parser')
        
        # Get first 12 chars of MD5 - this is what appears in download URLs
        md5_prefix = md5[:12]
        
        # Domains to skip (not actual file hosts)
        skip_domains = [
            'jdownloader.org', 'telegram.org', 't.me', 'discord.gg',
            'reddit.com', 'twitter.com', 'facebook.com', 'instagram.com',
            'patreon.com', 'ko-fi.com', 'buymeacoffee.com',
            '.onion'
        ]

        # Add Anna's Archive navigation paths for all alternative domains
        annas_skip_paths = ['/account', '/search', '/md5', '/donate']
        for domain in ANNAS_ARCHIVE_DOMAINS:
            for path in annas_skip_paths:
                skip_domains.append(f'{domain}{path}')

        # Method 1: Look for links containing MD5 prefix (primary method for slow_download)
        for link in soup.find_all('a', href=True):
            href = urljoin(mirror_url, link['href']) if mirror_url else link['href']

            # Must be absolute URL
            if not href.startswith('http'):
                continue

            # Skip navigation/social links and .onion URLs
            if any(skip in href.lower() for skip in skip_domains):
                continue

            # Skip slow_download pages (we want the ACTUAL file, not another slow_download page)
            if 'slow_download' in href.lower():
                continue

            # Download links contain the MD5 prefix
            if md5_prefix in href.lower():
                d.logger.debug(f"Found download link with MD5 prefix: {href}")
                return href
        
        # Method 2: Fallback for external mirrors - look for file extensions
        for link in soup.find_all('a', href=True):
            href = urljoin(mirror_url, link['href']) if mirror_url else link['href']
            link_text = link.get_text().strip().lower()
            
            # Must be absolute URL
            if not href.startswith('http'):
                continue
            
            # Skip navigation
            if any(skip in href.lower() for skip in skip_domains):
                continue
            
            # Look for download indicators
            if 'download' in link_text or 'get' in link_text:
                if any(ext in href.lower() for ext in LEGAL_FILES) \
                   or 'get.php' in href.lower() or 'main.php' in href.lower():
                    d.logger.debug(f"Found download link via fallback: {href}")
                    return href

        # Method 2b: mirrors sometimes move downloads into relative form
        # actions while keeping the same semantic labels.
        for form in soup.find_all('form', action=True):
            action = urljoin(mirror_url, form['action']) if mirror_url else form['action']
            text = form.get_text(" ", strip=True).lower()
            if action.startswith('http') and (
                md5_prefix in action.lower()
                or 'download' in text
                or 'get file' in text
            ):
                if not any(skip in action.lower() for skip in skip_domains):
                    d.logger.debug("Found download form action: %s", action)
                    return action

        # Method 2c: layout-independent same-origin download routes. Z-Library
        # currently redirects MD5 pages to /book/... and publishes /dl/...;
        # other mirrors use equivalent download attributes or button classes.
        origin = urlparse(mirror_url) if mirror_url else None
        for link in soup.find_all('a', href=True):
            href = urljoin(mirror_url, link['href']) if mirror_url else link['href']
            parsed = urlparse(href)
            same_origin = not origin or parsed.netloc == origin.netloc
            path = parsed.path.lower()
            semantic_text = " ".join((
                link.get_text(" ", strip=True),
                link.get('title', ''),
                link.get('aria-label', ''),
                ' '.join(link.get('class', [])),
            )).lower()
            route_semantic = path.startswith(('/dl/', '/download/', '/get/'))
            element_semantic = link.has_attr('download') or any(
                marker in semantic_text for marker in ('download', 'get file', 'adddownloadedbook')
            )
            format_semantic = any(ext.lstrip('.') in semantic_text for ext in LEGAL_FILES)
            if href.startswith('http') and same_origin and route_semantic and (element_semantic or format_semantic):
                d.logger.debug("Found semantic download route: %s", href)
                return href

        # Method 3: clipboard buttons containing real URLs
        for btn in soup.find_all('button', onclick=True):
            onclick = btn['onclick']
            match = re.search(r"writeText\('([^']+)'", onclick)
            if match:
                url = match.group(1)

                if md5_prefix not in url:
                    continue

                # Return the full URL including signature (everything after ~/)
                d.logger.debug(f"Found clipboard URL: {url}")
                return url
            
        # Method 4: spans containing raw URLs
        for span in soup.find_all('span'):
            text = span.get_text(strip=True)

            if not text.startswith("http"):
                continue
            if md5_prefix not in text:
                continue

            # Return the full URL including signature
            d.logger.debug(f"Found raw URL in span: {text}")
            return text


        return None
    
def _get_download_links_single_domain(d, md5, domain):
    """Get download links from Anna's Archive using a specific domain."""
    url = f"https://{domain}/md5/{md5}"

    d.logger.debug(f"Fetching download links from {domain}")

    try:
        response = d.session.get(url, timeout=30)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, 'html.parser')

        # Helper function to extract filename from Filepath metadata
        def extract_from_filepath():
            filepath_elements = soup.find_all('a', class_='js-md5-codes-tabs-tab')
            for element in filepath_elements:
                # Look for the span that says "Filepath"
                label_span = element.find('span', class_='bg-[#aaa]')
                if label_span and 'Filepath' in label_span.get_text():
                    # Get the actual filepath from the second span
                    filepath_span = element.find_all('span')[1] if len(element.find_all('span')) > 1 else None
                    if filepath_span:
                        filepath_text = filepath_span.get_text().strip()

                        # First, handle Windows-style paths (R:\...\filename)
                        if '\\' in filepath_text:
                            filename = filepath_text.split('\\')[-1]
                        # Then handle Unix-style paths (lgli/filename or lgrsfic/filename)
                        elif '/' in filepath_text:
                            filename = filepath_text.split('/')[-1]
                        else:
                            filename = filepath_text

                        # URL decode the filename (replace + with space, etc.)
                        filename = filename.replace('+', ' ')

                        # If we found a valid filename, use it
                        if filename and filename.strip():
                            d.logger.info(f"Extracted filename from Filepath metadata: {filename}")
                            return filename
            return None

        # Helper function to extract filename from page title
        def extract_from_title():
            # Try to extract title from the book info div
            title_div = soup.find('div', class_=lambda x: x and 'font-semibold' in x and 'text-2xl' in x and 'leading-[1.2]' in x)
            title = None
            extension = None

            if title_div:
                # Get text content without nested tags (like the search icon link)
                title = title_div.get_text(strip=True)
                # Remove the search emoji if present
                title = title.replace('🔍', '').strip()
                d.logger.info(f"Extracted title from book info div: {title}")
            else:
                d.logger.warning("Could not find title div with required classes")

            # Try to extract file extension from the metadata div
            metadata_div = soup.find('div', class_=lambda x: x and 'text-gray-800' in x and 'font-semibold' in x and 'text-sm' in x and 'mt-4' in x)

            if metadata_div:
                # Get the text and split by middle dot (·)
                metadata_text = metadata_div.get_text(separator=' ', strip=True)
                parts = [part.strip() for part in metadata_text.split('·')]

                # Look for a part that matches our legal file extensions
                for part in parts:
                    part_upper = part.upper()
                    for legal_ext in LEGAL_FILES:
                        # Check if this part is the extension (e.g., "PDF", "EPUB")
                        if part_upper == legal_ext.upper().replace('.', ''):
                            extension = legal_ext
                            d.logger.info(f"Extracted extension from metadata: {extension}")
                            break
                    if extension:
                        break

            # Construct the filename
            if title and extension:
                # Clean title of invalid filename characters
                title = re.sub(r'[<>:"/\\|?*]', '_', title)
                # Strip trailing periods and spaces to avoid double extensions like "title..pdf"
                title = title.rstrip('. ')
                return f"{title}{extension}"
            elif title:
                # No extension found, just use title
                d.logger.warning("Could not extract file extension from metadata")
                return title
            else:
                # No title found
                return None

        # Try extraction methods based on user preference
        filename = None
        if d.prefer_title_naming:
            # Prefer title-based naming
            d.logger.info("Using title-based filename extraction (preferred)")
            filename = extract_from_title()
            if not filename or filename == "Unknown":
                d.logger.warning("Title extraction failed, falling back to filepath metadata")
                filename = extract_from_filepath()
        else:
            # Prefer filepath metadata (default)
            filename = extract_from_filepath()
            if not filename:
                d.logger.warning("No Filepath metadata found, falling back to title extraction")
                filename = extract_from_title()

        # Final fallback - use MD5 hash in filename
        if not filename:
            d.logger.warning("No filename found, falling back to Unknown")
            filename = f"Unknown ({md5})"
        elif d.include_hash == "prefix":
            filename = f"{md5} - {filename}"
        elif d.include_hash == "suffix":
            filename = f"{filename} - {md5}"


        links = []
        
        # Find the downloads panel
        downloads_panel = soup.find('div', id='md5-panel-downloads')
        if not downloads_panel:
            d.logger.warning("Could not find downloads panel on page")
            return filename, links
        
        # Preserve every distinct slow-download route. No-waitlist links remain
        # first; waitlist links are a later fallback when partner availability is low.
        slow_links = []
        waitlist_links = []
        for li in downloads_panel.find_all('li', class_='list-disc'):
            a = li.find('a', href=True)
            if not a:
                continue
            
            href = a['href']
            li_text = li.get_text().strip()
            
            # Skip fast_download links (we handle those via API)
            if '/fast_download/' in href:
                continue
            
            # Only accept slow_download links
            if '/slow_download/' in href:
                full_url = urljoin(url, href)
                server_name = a.get_text().strip() or "Slow Partner Server"
                is_waitlist = 'slightly faster but with waitlist' in li_text.lower()
                item = {
                    'url': full_url,
                    'domain': domain,
                    'text': server_name,
                    'type': 'slow_download_waitlist' if is_waitlist else 'slow_download'
                }
                (waitlist_links if is_waitlist else slow_links).append(item)

        links.extend(slow_links)
        d.logger.debug(
            f"Added {len(slow_links)} no-waitlist and {len(waitlist_links)} waitlist partner routes"
        )

        # Anna exposes the bulk preservation torrent that contains this exact
        # MD5. It is independent of Fast Download and follows normal slow links.
        torrent_urls = []
        for a in downloads_panel.find_all('a', href=True):
            href = a['href']
            if '/dyn/small_file/torrents/' in href:
                full_url = urljoin(url, href)
                if full_url not in torrent_urls:
                    torrent_urls.append(full_url)
        server_path_match = re.search(
            r'>Server Path</span>\s*<span[^>]*>([^<]+)</span>',
            str(soup),
            flags=re.IGNORECASE,
        )
        torrent_target = None
        if server_path_match:
            torrent_target = html_lib.unescape(server_path_match.group(1)).strip().rsplit('/', 1)[-1]

        # Follow the live IPFS index first. It currently contains many more
        # gateways than the two historical hard-coded hosts and can change
        # independently without an app update.
        live_ipfs_routes = _discover_ipfs_gateway_links(d, soup, url)
        links.extend(live_ipfs_routes)

        # Retain two constructed routes only as a fallback when the live index
        # cannot be reached at scrape time.
        ipfs_cids = []
        for a in soup.find_all('a', href=True):
            href = a['href'].strip()
            if href.startswith('ipfs://'):
                cid = href[7:].split('/', 1)[0]
                if cid and cid not in ipfs_cids:
                    ipfs_cids.append(cid)
        if not live_ipfs_routes:
            for cid in ipfs_cids:
                for gateway in ('https://dweb.link/ipfs/', 'https://ipfs.io/ipfs/'):
                    gateway_url = gateway + cid
                    links.append({
                        'url': gateway_url,
                        'domain': urlparse(gateway_url).netloc,
                        'text': 'Content-addressed replica',
                        'type': 'external_mirror',
                    })
        if ipfs_cids and not live_ipfs_routes:
            d.logger.debug("Added %s content-addressed replica route(s)", len(ipfs_cids) * 2)

        for torrent_url in torrent_urls:
            route_url = torrent_url
            if torrent_target:
                route_url += '#stacks_target=' + quote(torrent_target, safe='')
            links.append({
                'url': route_url,
                'domain': urlparse(torrent_url).netloc,
                'text': 'Preservation torrent',
                'type': 'preservation_torrent'
            })
            d.logger.debug("Added preservation torrent for target %s", torrent_target or md5)
        
        # External mirrors - look in js-show-external ul
        external_ul = downloads_panel.find('ul', class_='js-show-external')
        if external_ul:
            for a in external_ul.find_all('a', href=True):
                href = a['href']

                # Only add absolute URLs
                if not href.startswith('http'):
                    continue

                # Skip .onion URLs
                if '.onion' in href.lower():
                    d.logger.debug(f"Skipping .onion URL: {href}")
                    continue

                parsed = urlparse(href)
                domain = parsed.netloc

                # Skip if no valid domain
                if not domain:
                    continue

                links.append({
                    'url': href,
                    'domain': domain,
                    'text': domain,
                    'type': 'external_mirror'
                })
                d.logger.debug(f"Added external mirror: {domain}")

        # Some Anna records (notably zlib3_files) expose no ISBN even though the
        # EPUB contains one. Derive a conservative title+author bridge from the
        # recorded filepath so LibGen can still find the same work under a
        # different byte-level MD5.
        bibliographic_queries = []
        raw_filepath = None
        for element in soup.find_all('a', class_='js-md5-codes-tabs-tab'):
            label = element.find('span', class_='bg-[#aaa]')
            spans = element.find_all('span')
            if label and 'Filepath' in label.get_text() and len(spans) > 1:
                raw_filepath = spans[1].get_text().strip().replace('\\', '/')
                break
        if raw_filepath:
            path_parts = [part.strip() for part in raw_filepath.split('/') if part.strip()]
            author = path_parts[-2] if len(path_parts) > 1 else ''
            work_title = re.sub(r'\.[A-Za-z0-9]{1,8}$', '', path_parts[-1])
            work_title = re.sub(r'[_ -]+\d{5,}$', '', work_title).replace('_', ' ').strip()
            if work_title and author:
                bibliographic_queries.append(f"{work_title} {author}")
        links = expand_libgen_routes(
            d, links, md5, extract_isbns(soup.get_text(" ", strip=True)), bibliographic_queries,
        )
        links.extend(waitlist_links)
        deduplicated = []
        seen_urls = set()
        for link in links:
            if link.get('url') and link['url'] not in seen_urls:
                seen_urls.add(link['url'])
                deduplicated.append(link)
        links = deduplicated
        links = _prioritize_healthy_direct_files(d, links)

        return filename, links

    except Exception as e:
        d.logger.error(f"Error fetching download links from {domain}: {e}")
        raise  # Re-raise to allow domain rotation


def get_download_links(d, md5):
    """
    Get download links from Anna's Archive with automatic domain rotation.

    This function will try different Anna's Archive domains until one succeeds.
    When a domain works, it's saved for future use.
    """
    try:
        return try_domains_until_success(_get_download_links_single_domain, d, md5)
    except Exception as e:
        d.logger.error(f"Failed to fetch download links from all domains: {e}")
        return "Unknown", []
