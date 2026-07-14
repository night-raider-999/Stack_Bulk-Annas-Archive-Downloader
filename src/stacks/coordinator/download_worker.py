"""
Download worker process.

Each download worker runs in its own process and:
1. Sends heartbeats to indicate it's alive
2. Claims download jobs from the queue
3. Downloads files, trying multiple mirrors if needed
4. Reports completion/failure back to the coordinator
"""

import json
import logging
import os
import signal
import sys
import threading
import time
from multiprocessing import Event
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from stacks.config.config import Config
from stacks.coordinator.mirror_health import health_ranks, record_result, route_key
from stacks.constants import DOWNLOAD_PATH, resolve_storage_path
from stacks.coordinator.queue_ops import QueueOperations

logger = logging.getLogger(__name__)


def create_downloader(config: Config, progress_callback=None, status_callback=None):
    """
    Create an AnnaDownloader instance with the given config.

    Args:
        config: Config instance to read settings from
        progress_callback: Optional callback for progress updates
        status_callback: Optional callback for status messages

    Returns:
        AnnaDownloader instance
    """
    from stacks.downloader.downloader import AnnaDownloader

    # Get fast download config
    fast_config = {
        'enabled': config.get('fast_download', 'enabled', default=False),
        'key': config.get('fast_download', 'key'),
        'path_index': 0,
        'domain_index': 0
    }

    # Get FlareSolverr config
    flaresolverr_enabled = config.get('flaresolverr', 'enabled', default=False)
    flaresolverr_url = config.get('flaresolverr', 'url', default='http://localhost:8191')
    flaresolverr_timeout = config.get('flaresolverr', 'timeout', default=60)
    flaresolverr_timeout_ms = flaresolverr_timeout * 1000

    # Get file naming config
    prefer_title_naming = config.get('downloads', 'prefer_title_naming', default=False)
    include_hash = config.get('downloads', 'include_hash', default="none")

    configured_output = config.get('downloads', 'output_folder')
    output_dir = Path(configured_output) if configured_output else DOWNLOAD_PATH

    # Get incomplete folder path
    incomplete_folder_path = config.get('downloads', 'incomplete_folder_path', default='/download/incomplete')
    incomplete_dir = resolve_storage_path(incomplete_folder_path, output_dir)

    # Get proxy config
    proxy_config = {
        'enabled': config.get('proxy', 'enabled', default=False),
        'url': config.get('proxy', 'url'),
        'username': config.get('proxy', 'username'),
        'password': config.get('proxy', 'password')
    }

    return AnnaDownloader(
        output_dir=output_dir,
        incomplete_dir=incomplete_dir,
        progress_callback=progress_callback,
        status_callback=status_callback,
        fast_download_config=fast_config,
        flaresolverr_url=flaresolverr_url if flaresolverr_enabled else None,
        flaresolverr_timeout=flaresolverr_timeout_ms,
        prefer_title_naming=prefer_title_naming,
        include_hash=include_hash,
        proxy_config=proxy_config,
        browser_helper_first=config.get('browser', 'prefer_existing_profile', default=False),
    )


def _extract_domain(url: str) -> str:
    """Extract domain from a URL."""
    try:
        parsed = urlparse(url)
        return parsed.netloc or ''
    except Exception:
        return ''


def _build_mirrors_to_try(assigned_mirror: dict | None, all_mirrors: list[dict]) -> list[dict]:
    """Exhaust direct/Tor/browser/network routes before preservation aria2c.

    Anna partner URLs commonly share the same browser challenge. Trying every
    Equivalent partner URLs remain after independent mirrors, while the
    preservation torrent is the final fallback as presented in the desktop UI.
    """
    unique = []
    seen_urls = set()
    for mirror in ([assigned_mirror] if assigned_mirror else []) + list(all_mirrors or []):
        url = mirror.get('url', '')
        if url and url not in seen_urls:
            unique.append(mirror)
            seen_urls.add(url)
    if not unique:
        return []
    preservation = [m for m in unique if m.get('type') == 'preservation_torrent']
    independent = [m for m in unique if m.get('type') == 'external_mirror']
    anna_partner = [m for m in unique if m.get('type') == 'slow_download']
    libgen_fallback = [m for m in unique if m.get('type') == 'libgen_fallback']
    libgen_search = [m for m in unique if m.get('type') == 'libgen_search_fallback']
    waitlist = [m for m in unique if m.get('type') == 'slow_download_waitlist']
    other = [m for m in unique if m.get('type') not in (
        'external_mirror', 'slow_download', 'libgen_fallback', 'libgen_search_fallback',
        'slow_download_waitlist', 'preservation_torrent',
    )]
    return independent + anna_partner + libgen_fallback + libgen_search + other + waitlist + preservation


def download_worker_process(
    worker_id: str,
    config_path: Path,
    stop_event: Event
) -> None:
    """
    Download worker process entry point.

    This function runs in a separate process and handles downloading files.
    It will try multiple mirrors if the first one fails.

    Args:
        worker_id: Unique identifier for this worker (e.g., "download-0")
        config_path: Path to the config file
        stop_event: Event to signal the worker to stop
    """
    # Setup logging - write to stdout AND the shared log file so /api/logs shows worker output
    from stacks.utils.logutils import get_log_file_path, LOG_FORMAT, LOG_DATE_FORMAT
    _log_file = get_log_file_path()
    _log_file.parent.mkdir(parents=True, exist_ok=True)
    _formatter = logging.Formatter(LOG_FORMAT, LOG_DATE_FORMAT)
    _root = logging.getLogger()
    _root.setLevel(logging.INFO)
    for _h in _root.handlers[:]:
        _root.removeHandler(_h)
        _h.close()
    _ch = logging.StreamHandler(sys.stdout)
    _ch.setFormatter(_formatter)
    _root.addHandler(_ch)
    _fh = logging.FileHandler(_log_file, encoding='utf-8')
    _fh.setFormatter(_formatter)
    _root.addHandler(_fh)
    worker_logger = logging.getLogger(f'worker.{worker_id}')
    worker_logger.info(f"Download worker {worker_id} starting")

    # Handle signals gracefully
    def signal_handler(signum, frame):
        worker_logger.info(f"Worker {worker_id} received signal {signum}, stopping")
        stop_event.set()

    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    # Initialize
    queue_ops = QueueOperations()
    config = Config(config_path)
    downloader = None
    config_mtime = 0
    cancel_flag = None  # None, 'cancel_requeue', or 'cancel_remove'

    # Network, FlareSolverr, IPFS, and torrent calls can legitimately block for
    # longer than the coordinator's stale-worker window without invoking a
    # progress callback. Keep liveness independent from transfer callbacks so a
    # valid long attempt is never reclaimed and duplicated.
    heartbeat_stop = threading.Event()

    def heartbeat_loop():
        while not heartbeat_stop.is_set() and not stop_event.is_set():
            try:
                queue_ops.heartbeat(worker_id, 'download')
            except Exception:
                pass
            heartbeat_stop.wait(timeout=10)

    heartbeat_thread = threading.Thread(
        target=heartbeat_loop,
        name=f'{worker_id}-heartbeat',
        daemon=True,
    )
    heartbeat_thread.start()

    # Track last heartbeat / command-check / progress-write times (mutable for closure)
    import time as _time
    _last_heartbeat = [0.0]
    _last_command_check = [0.0]
    _last_progress_write = [0.0]
    _current_md5 = [None]  # updated when a job is claimed

    # Cancellation must not depend on a transfer callback. DNS, HTTP response
    # setup, FlareSolverr, and preservation-peer retries can all spend time
    # outside a progress loop. Poll the command independently so Cancel reacts
    # even while one of those operations is blocked.
    control_stop = threading.Event()

    def control_loop():
        nonlocal cancel_flag
        while not control_stop.is_set() and not stop_event.is_set():
            current_md5 = _current_md5[0]
            if current_md5 and not cancel_flag:
                try:
                    cmd = queue_ops.get_download_command(current_md5)
                    if cmd in ('cancel_requeue', 'cancel_remove'):
                        cancel_flag = cmd
                except Exception:
                    pass
            control_stop.wait(timeout=1)

    control_thread = threading.Thread(
        target=control_loop,
        name=f'{worker_id}-control',
        daemon=True,
    )
    control_thread.start()

    def wait_for_retry(timeout):
        """Wait in short slices so a newly received Cancel ends the retry."""
        deadline = _time.monotonic() + timeout
        while not stop_event.is_set() and not cancel_flag:
            remaining = deadline - _time.monotonic()
            if remaining <= 0:
                break
            stop_event.wait(timeout=min(0.25, remaining))

    # Progress callback that checks for cancellation and sends periodic heartbeats
    def progress_callback(progress):
        nonlocal cancel_flag
        if stop_event.is_set() or cancel_flag:
            return False  # Signal to cancel
        now = _time.monotonic()
        # Write progress to DB roughly every 1 second so the UI can display it
        if _current_md5[0] and now - _last_progress_write[0] >= 1.0:
            _last_progress_write[0] = now
            try:
                queue_ops.update_download_progress(_current_md5[0], worker_id, progress)
            except Exception:
                pass
        # Check DB for cancel commands every 5 seconds
        if _current_md5[0] and now - _last_command_check[0] >= 5:
            _last_command_check[0] = now
            try:
                cmd = queue_ops.get_download_command(_current_md5[0])
                if cmd in ('cancel_requeue', 'cancel_remove'):
                    cancel_flag = cmd
                    return False
            except Exception:
                pass
        # Send a heartbeat roughly every 10 seconds while downloading
        if now - _last_heartbeat[0] >= 10:
            try:
                queue_ops.heartbeat(worker_id, 'download')
            except Exception:
                pass
            _last_heartbeat[0] = now
        return True

    def status_callback(status_message):
        worker_logger.debug(f"Status: {status_message}")

    # Main worker loop
    while not stop_event.is_set():
        try:
            # Send heartbeat
            queue_ops.heartbeat(worker_id, 'download')

            # Respect pause state before picking up a new job
            if queue_ops.is_paused():
                worker_logger.debug("Worker paused, waiting...")
                stop_event.wait(timeout=5)
                continue

            # Apply saved settings to the next job without restarting Stacks.
            try:
                latest_mtime = Path(config_path).stat().st_mtime_ns
            except OSError:
                latest_mtime = 0
            if downloader is not None and latest_mtime != config_mtime:
                worker_logger.info("Configuration changed; refreshing downloader")
                downloader.cleanup()
                config.load()
                downloader = create_downloader(config, progress_callback, status_callback)
                config_mtime = latest_mtime

            # Try to claim a job
            job = queue_ops.claim_download_job(worker_id)

            if not job:
                # No jobs available, wait and retry
                worker_logger.debug("No jobs available, waiting...")
                stop_event.wait(timeout=2)
                continue

            worker_logger.info(f"Got job: {job.get('md5')} with mirror: {job.get('assigned_mirror')}")

            # Reset the shared command state before publishing the newly claimed
            # MD5 to the independent control thread.
            cancel_flag = None
            _last_command_check[0] = 0.0
            _last_progress_write[0] = 0.0

            md5 = job['md5']
            _current_md5[0] = md5
            filename = job.get('filename')
            title = job.get('title') or filename
            subfolder = job.get('subfolder')
            assigned_mirror = job.get('assigned_mirror')
            exact_requested = bool(job.get('exact_requested'))
            fallback_filepath = job.get('fallback_filepath')

            # Parse all available mirrors
            mirrors_json = job.get('mirrors', '[]')
            try:
                all_mirrors = json.loads(mirrors_json) if isinstance(mirrors_json, str) else mirrors_json
            except json.JSONDecodeError:
                all_mirrors = []

            worker_logger.info(f"Claimed job: {md5} ({len(all_mirrors)} mirrors available)")

            # Initialize downloader lazily
            if downloader is None:
                worker_logger.info("Initializing downloader")
                config.load()  # Reload config
                downloader = create_downloader(config, progress_callback, status_callback)
                try:
                    config_mtime = Path(config_path).stat().st_mtime_ns
                except OSError:
                    config_mtime = 0
            downloader.require_exact_md5 = exact_requested
            downloader.last_actual_md5 = None
            downloader.last_checksum_match = None

            # Perform download
            success = False
            filepath = None
            error = None
            used_fast_download = False
            deferred_for_busy_route = False

            try:
                # Get config values
                resume_attempts = config.get('downloads', 'resume_attempts', default=3)
                retry_count = config.get('downloads', 'retry_count', default=3)

                # Try fast download first if enabled
                if (not cancel_flag and downloader.fast_download_enabled
                        and downloader.fast_download_key):
                    worker_logger.info("Trying fast download")
                    fd_success, fd_result = downloader.try_fast_download(md5)

                    if fd_success:
                        worker_logger.info("Using fast download")
                        filepath = downloader.download_direct(
                            fd_result,
                            title=title,
                            resume_attempts=resume_attempts,
                            md5=md5,
                            subfolder=subfolder
                        )
                        if filepath:
                            success = True
                            used_fast_download = True
                        elif stop_event.is_set() or cancel_flag:
                            worker_logger.info("Download cancelled during fast download")

                # If fast download didn't work, try mirrors
                if not success and not stop_event.is_set() and not cancel_flag:
                    # Build list of mirrors to try (assigned first, then others)
                    mirrors_to_try = _build_mirrors_to_try(assigned_mirror, all_mirrors)
                    if not exact_requested:
                        # Speed-first mode: direct replicas precede slower,
                        # challenge-heavy routes. Exact searches retain the
                        # deterministic route order.
                        measured_health = health_ranks(mirrors_to_try)

                        def route_rank(item):
                            route_type = item.get('type')
                            host = (_extract_domain(item.get('url', '')) or '').lower()
                            if route_type == 'external_mirror':
                                # Current Z-Library anonymous pages often render
                                # correctly but return a quota/login document.
                                # Let a concrete Anna partner precede that
                                # expensive session-bound dead end.
                                if 'z-lib' in host or 'zlibrary' in host:
                                    return 2
                                return 0
                            return {
                                'slow_download': 1,
                                'libgen_fallback': 3,
                                'libgen_search_fallback': 4,
                                'slow_download_waitlist': 5,
                                'preservation_torrent': 6,
                            }.get(route_type, 3)

                        def capability_rank(item):
                            """Prefer routes with a deterministic, verified adapter."""
                            route_type = item.get('type')
                            host = (_extract_domain(item.get('url', '')) or '').lower()
                            path = urlparse(item.get('url', '')).path.lower()
                            if route_type != 'external_mirror':
                                return 0
                            if host.startswith('libgen.') or '.libgen.' in host:
                                return 0
                            if 'z-lib' in host or 'zlibrary' in host:
                                return 1
                            if '/ipfs/' in path:
                                return 2
                            return 3

                        mirrors_to_try.sort(key=lambda item: (
                            route_rank(item),
                            measured_health.get(route_key(item), (2,)),
                            capability_rank(item),
                        ))
                    assigned_domain = _extract_domain(assigned_mirror.get('url', '')) if assigned_mirror else ''

                    # Try each mirror
                    last_error = None
                    busy_route_skipped = False
                    for i, mirror in enumerate(mirrors_to_try):
                        if stop_event.is_set() or cancel_flag:
                            break

                        domain = _extract_domain(mirror.get('url', '')) or mirror.get('domain', 'unknown')
                        worker_logger.info(f"Trying mirror {i+1}/{len(mirrors_to_try)}: {domain}")

                        # The worker already owns its assigned domain. This matters
                        # for Anna, where many distinct partner URLs share one host.
                        secondary_mirror_claimed = False
                        # Preservation torrents only use the Anna host to fetch
                        # a small metadata file; aria2c then transfers from the
                        # peer swarm. Do not serialize that independent route
                        # behind another worker's browser download lock.
                        needs_secondary_claim = (
                            domain != assigned_domain
                            and mirror.get('type') != 'preservation_torrent'
                        )
                        if needs_secondary_claim:
                            secondary_mirror_claimed = queue_ops.claim_mirror(domain, worker_id)
                            if not secondary_mirror_claimed:
                                busy_route_skipped = True
                                worker_logger.info(f"Mirror {domain} is busy, skipping")
                                continue

                        try:
                            route_started = time.monotonic()
                            filepath = None
                            downloader.last_actual_md5 = None
                            downloader.last_checksum_match = None
                            # Do not leave the previous mirror's byte count on
                            # screen while a fallback route is connecting.
                            queue_ops.update_download_progress(md5, worker_id, {
                                'percent': 0,
                                'downloaded': 0,
                                'total_size': None,
                                'speed': 0,
                            })
                            # A stalled preservation session must never monopolize
                            # the queue through ten identical retries. aria2c has
                            # its own piece/source retry logic inside one session.
                            route_retries = 0
                            for route_attempt in range(route_retries + 1):
                                if stop_event.is_set() or cancel_flag:
                                    break
                                filepath = downloader.download_from_mirror(
                                    mirror['url'],
                                    mirror.get('type', 'external_mirror'),
                                    md5,
                                    title=title,
                                    resume_attempts=resume_attempts,
                                    subfolder=subfolder
                                )
                                if filepath or stop_event.is_set() or cancel_flag:
                                    break
                                if route_attempt < route_retries:
                                    retry_delay = min(8, 2 ** route_attempt)
                                    worker_logger.info(
                                        "Retrying %s in %ss (%s/%s)",
                                        domain,
                                        retry_delay,
                                        route_attempt + 1,
                                        route_retries,
                                    )
                                    wait_for_retry(retry_delay)

                            if filepath:
                                try:
                                    record_result(mirror, True, time.monotonic() - route_started)
                                except Exception:
                                    worker_logger.debug("Could not record mirror health", exc_info=True)
                                success = True
                                worker_logger.info(f"Download successful from {domain}")
                                break
                            else:
                                if not stop_event.is_set() and not cancel_flag:
                                    try:
                                        record_result(mirror, False, time.monotonic() - route_started)
                                    except Exception:
                                        worker_logger.debug("Could not record mirror health", exc_info=True)
                                last_error = f"Mirror {domain} failed"
                                worker_logger.warning(last_error)

                        except Exception as e:
                            try:
                                record_result(mirror, False, time.monotonic() - route_started)
                            except Exception:
                                worker_logger.debug("Could not record mirror health", exc_info=True)
                            last_error = f"Mirror {domain} error: {e}"
                            worker_logger.warning(last_error)

                        finally:
                            # Only release mirrors this worker actually claimed
                            if secondary_mirror_claimed:
                                queue_ops.release_mirror(domain)

                    if not success and busy_route_skipped:
                        deferred_for_busy_route = True
                        error = None
                    elif not success and last_error:
                        error = last_error

                if not success and not error:
                    error = "All mirrors failed"

            except Exception as e:
                worker_logger.error(f"Download error: {e}", exc_info=True)
                error = str(e)
                success = False

            # Check if we should stop (global stop_event)
            if stop_event.is_set():
                # Don't report completion, let coordinator handle cleanup
                worker_logger.info(f"Worker stopping, leaving job {md5} for cleanup")
                break

            if deferred_for_busy_route and not cancel_flag:
                worker_logger.info("Deferring %s until a busy fallback route is available", md5)
                # Yield the slot to later queue items. Otherwise the oldest
                # blocked item is immediately reclaimed and can starve a bulk
                # queue while its only usable domain is busy.
                queue_ops.requeue_download(md5, worker_id, move_to_back=True)
                _current_md5[0] = None
                wait_for_retry(2)
                continue

            # Handle cancel actions before reporting normal completion
            if cancel_flag == 'cancel_requeue':
                worker_logger.info(f"Requeuing cancelled download: {md5}")
                queue_ops.requeue_download(md5, worker_id)
                _current_md5[0] = None
                cancel_flag = None
                continue

            if cancel_flag == 'cancel_remove':
                worker_logger.info(f"Removing cancelled download: {md5}")
                queue_ops.remove_active_download(md5, worker_id)
                _current_md5[0] = None
                cancel_flag = None
                continue

            # Report normal completion (also releases the initially assigned mirror)
            if success and filepath and exact_requested and fallback_filepath:
                # The candidate has already passed strict MD5 verification.
                # Replace only now, so interruption or failure leaves the fast
                # result untouched and usable.
                fallback_path = Path(fallback_filepath)
                fallback_path.parent.mkdir(parents=True, exist_ok=True)
                if Path(filepath).resolve() != fallback_path.resolve():
                    os.replace(str(filepath), str(fallback_path))
                filepath = fallback_path

            if success and filepath:
                from stacks.utils.windowsutils import notify_file_created
                notify_file_created(filepath)

            actual_md5 = downloader.last_actual_md5
            checksum_match = downloader.last_checksum_match
            if success and checksum_match is None:
                # Preservation downloads verify their pieces/hash internally.
                actual_md5 = md5
                checksum_match = True

            queue_ops.complete_download(
                worker_id=worker_id,
                md5=md5,
                success=success,
                filepath=str(filepath) if filepath else None,
                error=error,
                used_fast_download=used_fast_download,
                actual_md5=actual_md5,
                checksum_match=checksum_match,
            )

            _current_md5[0] = None

            if success:
                worker_logger.info(f"Download complete: {title or md5}")
            else:
                worker_logger.warning(f"Download failed: {title or md5} - {error}")

            # Rate limiting between downloads
            delay = config.get('downloads', 'delay', default=2)
            if delay > 0 and not stop_event.is_set():
                stop_event.wait(timeout=delay)

        except Exception as e:
            worker_logger.error(f"Worker loop error: {e}", exc_info=True)
            # Wait before retrying to avoid tight error loops
            stop_event.wait(timeout=5)

    # Cleanup
    worker_logger.info(f"Download worker {worker_id} stopping")
    control_stop.set()
    heartbeat_stop.set()
    control_thread.join(timeout=2)
    heartbeat_thread.join(timeout=2)
    queue_ops.remove_worker_heartbeat(worker_id)

    if downloader:
        try:
            downloader.cleanup()
        except Exception as e:
            worker_logger.error(f"Error cleaning up downloader: {e}")

    worker_logger.info(f"Download worker {worker_id} stopped")
