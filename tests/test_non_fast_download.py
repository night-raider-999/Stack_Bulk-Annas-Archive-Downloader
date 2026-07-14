import unittest
import json
import sqlite3
import tempfile
import hashlib
import logging
import threading
import time
from pathlib import Path
from unittest.mock import patch
from bs4 import BeautifulSoup

from stacks.coordinator.download_worker import _build_mirrors_to_try
from stacks.coordinator.database import SCHEMA_SQL
from stacks.coordinator.queue_ops import QueueOperations
from stacks.downloader.torrent import (
    _made_download_progress,
    _prepare_work_root,
    _torrent_target,
)
from stacks.downloader.mirrors import (
    _is_direct_file_response,
    _is_ipfs_gateway_url,
    download_from_mirror,
)
from stacks.downloader.html import (
    _discover_ipfs_gateway_links,
    _parse_ipfs_gateway_links,
    _prioritize_healthy_direct_files,
)
from stacks.downloader.html import parse_download_link_from_html
from stacks.downloader.tor_route import _tor_urls
from stacks.downloader.direct import adopt_browser_download, download_direct, _normalize_filename
from stacks.downloader.sites.libgen import (
    discover_libgen_domains,
    expand_libgen_routes,
    extract_isbns,
    parse_libgen_download_link,
    parse_libgen_search_candidates,
)
from stacks.windows import BrowserSessionBroker
from stacks.browser_helper import TrustedBrowserBroker
from stacks.coordinator.mirror_health import health_ranks, record_result, route_key


def bstring(value: bytes) -> bytes:
    return str(len(value)).encode() + b":" + value


class NonFastFallbackTests(unittest.TestCase):
    def test_trusted_browser_job_returns_completed_browser_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            transfer = root / "Stacks Browser Transfers"
            transfer.mkdir()
            broker = TrustedBrowserBroker(download_roots=lambda: [root])
            result = {}

            def run():
                result.update(broker.solve("https://annas.example/slow_download/hash/0/0", timeout=15))

            with patch.object(broker, "_launch"):
                thread = threading.Thread(target=run)
                thread.start()
                deadline = time.monotonic() + 2
                token = None
                while time.monotonic() < deadline and not token:
                    with broker._lock:
                        token = next(iter(broker._jobs), None)
                    time.sleep(0.01)
                self.assertIsNotNone(token)
                self.assertIsNotNone(broker.claim(token))
                path = transfer / f"{token}.download"
                path.write_bytes(b"PK\x03\x04book")
                self.assertTrue(broker.complete(token, {
                    "success": True, "html": "<html>book</html>",
                    "download_name": f"Stacks Browser Transfers/{token}.download",
                }))
                thread.join(3)
            self.assertEqual(str(path.resolve()), result.get("download_path"))

    def test_live_libgen_directory_expands_every_valid_host(self):
        class Response:
            text = """
                <a href="https://libgen.li">one</a>
                <a href="https://libgen.vg">two</a>
                <a href="https://not-libgen.example">unsafe</a>
            """
            def raise_for_status(self): return None

        class Session:
            def get(self, *_args, **_kwargs): return Response()

        with tempfile.TemporaryDirectory() as directory, patch(
            "stacks.downloader.sites.libgen.DOMAIN_CACHE", Path(directory) / "domains.json"
        ):
            self.assertEqual(["libgen.li", "libgen.vg"], discover_libgen_domains(Session(), max_age=0))
            downloader = type("Downloader", (), {"session": Session()})()
            # Anna supplied no LibGen mirror for this record. Stacks must still
            # synthesize the deterministic routes from the live directory.
            links = []
            expanded = expand_libgen_routes(downloader, links, "a" * 32)
            self.assertEqual({"libgen.li", "libgen.vg"}, {
                item["domain"] for item in expanded if item.get("domain")
            })

    def test_trusted_browser_returns_a_resolved_signed_url(self):
        broker = TrustedBrowserBroker(download_roots=lambda: [])
        result = {}

        def run():
            result.update(broker.solve("https://annas.example/slow_download/hash/0/0", timeout=15))

        with patch.object(broker, "_launch"):
            thread = threading.Thread(target=run)
            thread.start()
            deadline = time.monotonic() + 2
            token = None
            while time.monotonic() < deadline and not token:
                with broker._lock:
                    token = next(iter(broker._jobs), None)
                time.sleep(0.01)
            self.assertIsNotNone(token)
            broker.claim(token)
            broker.complete(token, {
                "success": True,
                "resolved_url": "https://signed.example/file.epub?token=one-time",
                "html": "<html>partner page</html>",
            })
            thread.join(3)
        self.assertEqual(
            "https://signed.example/file.epub?token=one-time",
            result.get("resolved_url"),
        )

    def test_validated_route_telemetry_promotes_success_and_demotes_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "health.db"

            def connection():
                conn = sqlite3.connect(database)
                conn.row_factory = sqlite3.Row
                conn.executescript(SCHEMA_SQL)
                return conn

            healthy = {"url": "https://libgen.li/ads.php?md5=x", "type": "external_mirror"}
            failing = {"url": "https://dead.example/book/x", "type": "external_mirror"}
            with patch("stacks.coordinator.mirror_health.get_connection", connection):
                record_result(healthy, True, 2.0)
                record_result(failing, False, 8.0)
                ranks = health_ranks([failing, healthy])
            self.assertEqual(0, ranks[route_key(healthy)][0])
            self.assertEqual(3, ranks[route_key(failing)][0])

    def test_libgen_signed_get_beats_md5_language_navigation(self):
        class Downloader:
            logger = logging.getLogger("test")

        md5 = "1d2cdaacfb97aa1b307a69b47409328a"
        html = f"""
            <a href="setlang.php?md5={md5}&lang=ru">RU</a>
            <a href="get.php?md5={md5}&key=FR1VLOP7QS27NWX9">GET</a>
        """
        self.assertEqual(
            f"https://libgen.li/get.php?md5={md5}&key=FR1VLOP7QS27NWX9",
            parse_libgen_download_link(Downloader(), html, f"https://libgen.li/ads.php?md5={md5}", md5),
        )

    def test_libgen_isbn_fallback_is_checksum_valid_and_format_aware(self):
        isbn = "9780399588181"
        self.assertEqual([isbn], extract_isbns("ISBN 978-0-399-58818-1"))
        self.assertEqual([], extract_isbns("ISBN 978-0-399-58818-2"))
        pdf_md5 = "a" * 32
        epub_md5 = "b" * 32
        html = f"""
          <table>
            <tr><td>Born a Crime {isbn} PDF</td><td><a href="ads.php?md5={pdf_md5}">details</a></td></tr>
            <tr><td>Born a Crime {isbn} EPUB</td><td><a href="ads.php?md5={epub_md5}">details</a></td></tr>
            <tr><td>Different book 9780000000002 EPUB</td><td><a href="ads.php?md5={'c' * 32}">details</a></td></tr>
          </table>
        """
        self.assertEqual(
            (f"https://libgen.li/ads.php?md5={epub_md5}", epub_md5),
            parse_libgen_search_candidates(html, "https://libgen.li/index.php", isbn, ".epub")[0],
        )

    def test_libgen_title_author_fallback_requires_every_meaningful_token(self):
        query = "Born a Crime Trevor Noah"
        matching = "d" * 32
        wrong_author = "e" * 32
        html = f"""
          <table>
            <tr><td>Born a Crime — Trevor Noah — EPUB</td><td><a href="ads.php?md5={matching}">details</a></td></tr>
            <tr><td>Born a Crime — Another Author — EPUB</td><td><a href="ads.php?md5={wrong_author}">details</a></td></tr>
          </table>
        """
        self.assertEqual(
            [(f"https://libgen.li/ads.php?md5={matching}", matching)],
            parse_libgen_search_candidates(html, "https://libgen.li/index.php", query, ".epub"),
        )

    def test_protected_optional_ipfs_index_is_skipped_without_browser_wait(self):
        class Response:
            status_code = 403
            url = "https://catalog.example/ipfs_downloads/md5:test/"

        class Session:
            def get(self, _url, timeout):
                self.timeout = timeout
                return Response()

        class Downloader:
            session = Session()
            logger = logging.getLogger("test")

        soup = BeautifulSoup(
            '<a href="/ipfs_downloads/md5:test/">IPFS</a>', "html.parser",
        )
        self.assertEqual([], _discover_ipfs_gateway_links(Downloader(), soup, "https://catalog.example/md5/test"))
        self.assertEqual(8, Downloader.session.timeout)

    def test_zlibrary_browser_waits_for_real_download_control(self):
        url = "http://bookszlib.example.onion/book/current"
        self.assertFalse(BrowserSessionBroker._page_ready(url, "<html>" + ("skeletal " * 200) + "</html>"))
        self.assertTrue(BrowserSessionBroker._page_ready(
            url, "<html>" + ("book " * 200) + '<a href="/dl/session-token">Download</a></html>',
        ))

    def test_anna_script_comment_does_not_create_false_challenge(self):
        html = """
            <html><head><title>Download from partner website - Anna's Archive</title></head>
            <body><script>// text/css for DDOS-GUARD caching</script>
            <a href="https://partner.example/file.epub">Download now</a>
            <main>{}</main></body></html>
        """.format("book details " * 200)
        self.assertTrue(BrowserSessionBroker._page_ready(
            "https://annas-archive.gl/slow_download/hash/0/4", html,
        ))

    def test_browser_proxy_is_restricted_to_local_socks(self):
        self.assertEqual(
            "http://127.0.0.1:19052",
            BrowserSessionBroker._validated_proxy("socks5h://localhost:19050"),
        )
        with self.assertRaises(RuntimeError):
            BrowserSessionBroker._validated_proxy("socks5://remote.example:9050")

    def test_human_format_label_overrides_decimal_version_suffix(self):
        filename, guessed = _normalize_filename(
            "Delores Fossen - Veiled Intentions (v5.0) (epub)",
            "https://mirror.example/download",
        )
        self.assertEqual("Delores Fossen - Veiled Intentions (v5.0).epub", filename)
        self.assertFalse(guessed)

    def _direct_downloader(self, directory, payload):
        class Response:
            status_code = 200
            headers = {"Content-Length": str(len(payload))}
            def iter_content(self, chunk_size=8192):
                yield payload

        class Session:
            def get(self, *_args, **_kwargs):
                return Response()

        class Downloader:
            output_dir = Path(directory) / "downloads"
            incomplete_dir = Path(directory) / "incomplete"
            session = Session()
            logger = logging.getLogger("test")
            progress_callback = None
            last_actual_md5 = None
            last_checksum_match = None
            def get_unique_filename(self, path):
                return path

        Downloader.output_dir.mkdir()
        Downloader.incomplete_dir.mkdir()
        return Downloader()

    def test_plausible_direct_file_can_be_kept_before_exact_md5_search(self):
        payload = b"PK\x03\x04" + (b"book-data" * 300)
        with tempfile.TemporaryDirectory() as directory:
            downloader = self._direct_downloader(directory, payload)
            result = download_direct(
                downloader, "https://mirror.example/book.epub", title="book.epub",
                md5="0" * 32, allow_md5_mismatch=True,
            )
            self.assertTrue(result.is_file())
            self.assertFalse(downloader.last_checksum_match)
            self.assertEqual(hashlib.md5(payload).hexdigest(), downloader.last_actual_md5)

    def test_protected_browser_file_is_validated_and_published(self):
        payload = b"PK\x03\x04" + (b"browser-book" * 300)
        with tempfile.TemporaryDirectory() as directory:
            downloader = self._direct_downloader(directory, payload)
            source = Path(directory) / "browser.download"
            source.write_bytes(payload)
            result = adopt_browser_download(
                downloader, source, "https://mirror.example/dl/token",
                title="Browser Book (epub)", md5=hashlib.md5(payload).hexdigest(),
            )
            self.assertTrue(result.is_file())
            self.assertEqual(payload, result.read_bytes())
            self.assertTrue(downloader.last_checksum_match)

    def test_browser_error_page_is_never_kept_as_mismatched_book(self):
        payload = b"<!doctype html><html><title>Access denied</title></html>" * 30
        with tempfile.TemporaryDirectory() as directory:
            downloader = self._direct_downloader(directory, payload)
            result = download_direct(
                downloader, "https://mirror.example/book.epub", title="book.epub",
                md5="0" * 32, allow_md5_mismatch=True,
            )
            self.assertIsNone(result)
            self.assertFalse(any(downloader.output_dir.iterdir()))

    def test_exact_search_failure_preserves_fast_file(self):
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "queue.db"
            fallback = Path(directory) / "fast.epub"
            fallback.write_bytes(b"usable fast copy")

            def connect():
                connection = sqlite3.connect(database_path)
                connection.row_factory = sqlite3.Row
                return connection

            connection = connect()
            connection.executescript(SCHEMA_SQL)
            connection.execute(
                """INSERT INTO downloads
                   (md5, status, success, added_at, completed_at, filepath,
                    actual_md5, checksum_match)
                   VALUES (?, 'completed', 1, ?, ?, ?, ?, 0)""",
                ("c950deb5aaff7c8143ff0fd92d63386e", "2026-07-14T00:00:00",
                 "2026-07-14T00:01:00", str(fallback), "1" * 32),
            )
            connection.commit()
            connection.close()

            with patch("stacks.coordinator.queue_ops.get_connection", side_effect=connect):
                ops = QueueOperations()
                ok, _ = ops.request_exact_match("c950deb5aaff7c8143ff0fd92d63386e")
                self.assertTrue(ok)
                connection = connect()
                connection.execute(
                    "UPDATE downloads SET status='downloading', assigned_worker='worker' WHERE md5=?",
                    ("c950deb5aaff7c8143ff0fd92d63386e",),
                )
                connection.commit()
                connection.close()
                self.assertTrue(ops.complete_download(
                    "worker", "c950deb5aaff7c8143ff0fd92d63386e", False,
                    error="No exact route succeeded",
                ))
                verification = connect()
                row = verification.execute(
                    "SELECT status, success, filepath, checksum_match, exact_status FROM downloads"
                ).fetchone()
                self.assertEqual("completed", row["status"])
                self.assertEqual(1, row["success"])
                self.assertEqual(str(fallback), row["filepath"])
                self.assertEqual(0, row["checksum_match"])
                self.assertEqual("not_found", row["exact_status"])
                self.assertTrue(fallback.is_file())
                verification.close()

    def test_generic_parser_accepts_future_relative_download_routes(self):
        class FakeDownloader:
            logger = __import__("logging").getLogger("test")

        md5 = "c950deb5aaff7c8143ff0fd92d63386e"
        html = f'<a href="/files/{md5}/book.epub">Download</a>'
        result = parse_download_link_from_html(
            FakeDownloader(), html, md5, "https://mirror.example/book/page",
        )
        self.assertEqual(
            f"https://mirror.example/files/{md5}/book.epub", result,
        )

    def test_current_zlib_domain_and_semantic_dl_route_are_detected(self):
        class FakeDownloader:
            logger = logging.getLogger("test")

        html = '<a class="btn addDownloadedBook" href="/dl/MZ2Ol0G4DB">epub, 493 KB</a>'
        result = parse_download_link_from_html(
            FakeDownloader(), html, "1d2cdaacfb97aa1b307a69b47409328a",
            "https://z-lib.gd/book/gjPd9Nk7r5",
        )
        self.assertEqual("https://z-lib.gd/dl/MZ2Ol0G4DB", result)

    def test_live_ipfs_index_accepts_all_published_gateway_hosts(self):
        html = """
          <a href="https://ipfs.filebase.io/ipfs/bafy-one?filename=book.epub">Gateway 1</a>
          <a href="https://4everland.io/ipfs/bafy-one?filename=book.epub">Gateway 2</a>
          <a href="https://ipfs.orbitor.dev/ipfs/bafy-one?filename=book.epub">Gateway 3</a>
          <a href="https://ipfs.filebase.io/ipfs/bafy-one?filename=book.epub">duplicate</a>
          <a href="https://example.com/help">not a gateway</a>
        """
        routes = _parse_ipfs_gateway_links(html, "https://annas.example/ipfs_downloads/md5:test")
        self.assertEqual(3, len(routes))
        self.assertEqual(
            {"ipfs.filebase.io", "4everland.io", "ipfs.orbitor.dev"},
            {route["domain"] for route in routes},
        )

    def test_fastest_healthy_direct_mirror_is_promoted(self):
        class FakeDownloader:
            logger = __import__("logging").getLogger("test")

        slow = {"url": "https://anna.example/slow", "type": "slow_download"}
        first = {"url": "https://ipfs.filebase.io/ipfs/first", "type": "external_mirror"}
        fastest = {"url": "https://ipfs.orbitor.dev/ipfs/fastest", "type": "external_mirror"}

        def latency(_d, mirror):
            return 40 if "fastest" in mirror["url"] else 120

        with patch("stacks.downloader.html._probe_direct_file_mirror", side_effect=latency):
            ranked = _prioritize_healthy_direct_files(FakeDownloader(), [slow, first, fastest])
        self.assertEqual(fastest["url"], ranked[0]["url"])
        self.assertEqual(first["url"], ranked[1]["url"])
        self.assertEqual(slow["url"], ranked[2]["url"])

    def test_ipfs_gateway_is_streamed_as_a_direct_file(self):
        class FakeDownloader:
            logger = __import__("logging").getLogger("test")
            def load_cached_cookies(self, domain=None):
                raise AssertionError("IPFS must not enter the HTML/cookie path")
            def download_direct(self, url, **kwargs):
                return (url, kwargs)

        url = "https://dweb.link/ipfs/bafy-test"
        result = download_from_mirror(
            FakeDownloader(), url, "external_mirror",
            "c950deb5aaff7c8143ff0fd92d63386e",
        )
        self.assertEqual(url, result[0])
        self.assertTrue(_is_ipfs_gateway_url(url))
        self.assertTrue(_is_ipfs_gateway_url("https://ipfs.filebase.io/ipfs/bafy-test"))

    def test_binary_response_is_not_treated_as_html(self):
        response = type("Response", (), {
            "status_code": 200,
            "headers": {"content-type": "application/epub+zip"},
        })()
        self.assertTrue(_is_direct_file_response(response))

    def test_aria_file_touch_without_new_bytes_is_not_progress(self):
        self.assertFalse(_made_download_progress(
            {"completedLength": "1024"}, 1024, 1024, 200, 100,
        ))
        self.assertTrue(_made_download_progress(
            {"completedLength": "2048"}, 2048, 1024, 200, 100,
        ))
        self.assertTrue(_made_download_progress(None, 0, 0, 200, 100))

    def test_preservation_retry_keeps_piece_verified_partial_data(self):
        with tempfile.TemporaryDirectory() as directory:
            work_root = Path(directory) / "torrent-test"
            work_root.mkdir()
            partial = work_root / "book.epub.aria2"
            partial.write_bytes(b"resume-state")
            _prepare_work_root(work_root)
            self.assertEqual(b"resume-state", partial.read_bytes())

    def test_claim_resets_real_progress_columns_without_schema_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "queue.db"

            def connect():
                connection = sqlite3.connect(database_path)
                connection.row_factory = sqlite3.Row
                return connection

            connection = connect()
            connection.executescript(SCHEMA_SQL)
            mirror = {"url": "https://mirror.example/file", "type": "external_mirror"}
            connection.execute(
                """INSERT INTO downloads
                   (md5, status, added_at, mirrors, progress, command)
                   VALUES (?, 'queued', '2026-07-14T00:00:00', ?, ?, ?)""",
                ("c950deb5aaff7c8143ff0fd92d63386e", json.dumps([mirror]),
                 json.dumps({"percent": 100}), "cancel_requeue"),
            )
            connection.commit()
            connection.close()

            with patch("stacks.coordinator.queue_ops.get_connection", side_effect=connect):
                claimed = QueueOperations().claim_download_job("download-test")
                self.assertEqual("c950deb5aaff7c8143ff0fd92d63386e", claimed["md5"])
                verification = connect()
                check = verification.execute(
                    "SELECT status, progress, command FROM downloads WHERE md5 = ?",
                    (claimed["md5"],),
                ).fetchone()
                self.assertEqual("downloading", check["status"])
                self.assertIsNone(check["progress"])
                self.assertIsNone(check["command"])
                verification.close()

    def test_busy_route_requeue_yields_to_later_bulk_item(self):
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "queue.db"

            def connect():
                connection = sqlite3.connect(database_path)
                connection.row_factory = sqlite3.Row
                return connection

            connection = connect()
            connection.executescript(SCHEMA_SQL)
            first = "b912b36ab9e55dc55e9e66c158588e51"
            second = "f8c86ed22651780c49c22873caa1ce83"
            connection.executemany(
                """INSERT INTO downloads (md5, status, added_at, assigned_worker)
                   VALUES (?, ?, ?, ?)""",
                [
                    (first, "downloading", "2026-07-14T00:00:00", "download-test"),
                    (second, "queued", "2026-07-14T00:00:01", None),
                ],
            )
            connection.commit()
            connection.close()

            with patch("stacks.coordinator.queue_ops.get_connection", side_effect=connect):
                self.assertTrue(QueueOperations().requeue_download(
                    first, "download-test", move_to_back=True,
                ))
                verification = connect()
                order = [row["md5"] for row in verification.execute(
                    "SELECT md5 FROM downloads WHERE status = 'queued' ORDER BY added_at"
                )]
                verification.close()
                self.assertEqual([second, first], order)

    def test_same_domain_partner_urls_are_all_preserved(self):
        mirrors = [
            {"url": f"https://annas.example/slow_download/hash/0/{index}"}
            for index in range(10)
        ]
        result = _build_mirrors_to_try(mirrors[4], mirrors + [mirrors[4]])
        self.assertEqual(10, len(result))
        self.assertEqual(mirrors[4], result[0])

    def test_preservation_route_is_the_final_fallback(self):
        primary = {"url": "https://anna.example/slow", "type": "slow_download"}
        direct = {"url": "https://mirror.example/book", "type": "external_mirror"}
        preservation = {"url": "https://anna.example/book.torrent", "type": "preservation_torrent"}
        result = _build_mirrors_to_try(primary, [primary, preservation, direct])
        self.assertEqual([direct, primary, preservation], result)

    def test_synthetic_libgen_is_after_anna_and_before_waitlist(self):
        direct = {"url": "https://listed.example/book", "type": "external_mirror"}
        anna = {"url": "https://anna.example/slow/4", "type": "slow_download"}
        libgen = {"url": "https://libgen.li/ads.php?md5=x", "type": "libgen_fallback"}
        waitlist = {"url": "https://anna.example/slow/0", "type": "slow_download_waitlist"}
        torrent = {"url": "https://anna.example/book.torrent", "type": "preservation_torrent"}
        result = _build_mirrors_to_try(anna, [libgen, waitlist, direct, torrent, anna])
        self.assertEqual([direct, anna, libgen, waitlist, torrent], result)

    def test_same_isbn_libgen_copy_stays_after_exact_libgen(self):
        exact = {"url": "https://libgen.li/ads.php?md5=x", "type": "libgen_fallback"}
        isbn = {"url": "https://libgen.li/index.php?req=isbn", "type": "libgen_search_fallback"}
        waitlist = {"url": "https://anna.example/slow/0", "type": "slow_download_waitlist"}
        self.assertEqual([exact, isbn, waitlist], _build_mirrors_to_try(exact, [waitlist, isbn, exact]))

    def test_zlib_route_gets_onion_equivalents_before_clearnet(self):
        url = "https://z-lib.gd/md5/c950deb5aaff7c8143ff0fd92d63386e"
        candidates = _tor_urls(url)
        self.assertTrue(candidates[0].startswith("http://bookszlibb74"))
        self.assertEqual(url, candidates[-1])

    def test_torrent_target_selects_exact_md5_file(self):
        wanted = b"c950deb5aaff7c8143ff0fd92d63386e.epub"
        other = b"unrelated.epub"
        files = (
            b"l"
            b"d6:lengthi12e4:pathl" + bstring(other) + b"ee"
            b"d6:lengthi453814e4:pathl" + bstring(wanted) + b"ee"
            b"e"
        )
        info = b"d5:files" + files + b"4:name7:1778000e"
        torrent = b"d4:info" + info + b"e"
        index, size, path = _torrent_target(torrent, wanted[:32].decode())
        self.assertEqual(2, index)
        self.assertEqual(453814, size)
        self.assertEqual(("1778000", wanted.decode()), path)

    def test_torrent_target_accepts_verified_server_path_hint(self):
        target = b"aacid__zlib3_files__20250827T033618Z__118401451__VBqXawXjsoCmCK8Cj9FEjT"
        files = b"l" + b"d6:lengthi1115631e4:pathl" + bstring(target) + b"eee"
        info = b"d5:files" + files + b"4:name5:zlib3e"
        torrent = b"d4:info" + info + b"e"
        index, size, path = _torrent_target(torrent, "709aa4017ea63da65c902f5d7aa13443", target.decode())
        self.assertEqual(1, index)
        self.assertEqual(1115631, size)
        self.assertEqual(("zlib3", target.decode()), path)

    def test_torrent_target_hint_accepts_catalog_id_with_file_extension(self):
        target = b"21767703.pdf"
        files = b"l" + b"d6:lengthi18894916e4:pathl" + bstring(target) + b"eee"
        info = b"d5:files" + files + b"4:name7:cataloge"
        torrent = b"d4:info" + info + b"e"
        index, size, path = _torrent_target(
            torrent,
            "b912b36ab9e55dc55e9e66c158588e51",
            "21767703",
        )
        self.assertEqual(1, index)
        self.assertEqual(18894916, size)
        self.assertEqual(("catalog", target.decode()), path)


if __name__ == "__main__":
    unittest.main()
