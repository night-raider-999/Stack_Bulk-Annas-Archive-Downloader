"""Loopback broker for protected downloads performed by the user's browser.

The browser helper never reads the browser profile or exports cookies.  A
short-lived unguessable job token lets the installed userscript return only the
resolved page HTML or a completed download from the browser's own session.
"""

from __future__ import annotations

import ctypes
import os
import secrets
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse, urlunparse


def _chrome_candidates() -> list[Path]:
    roots = [
        Path(os.environ.get("PROGRAMFILES", "")),
        Path(os.environ.get("PROGRAMFILES(X86)", "")),
        Path(os.environ.get("LOCALAPPDATA", "")),
    ]
    relative = (
        Path("Google/Chrome/Application/chrome.exe"),
        Path("Google/Chrome Beta/Application/chrome.exe"),
        Path("Google/Chrome Dev/Application/chrome.exe"),
        Path("Google/Chrome SxS/Application/chrome.exe"),
    )
    return [root / suffix for root in roots if str(root) for suffix in relative]


def _with_job_fragment(url: str, token: str) -> str:
    parsed = urlparse(url)
    marker = f"stacks-helper={token}"
    fragment = f"{parsed.fragment}&{marker}" if parsed.fragment else marker
    return urlunparse(parsed._replace(fragment=fragment))


class TrustedBrowserBroker:
    """Coordinate a protected request with an already trusted Chrome session."""

    def __init__(self, download_roots=None):
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._download_roots = download_roots or self._default_download_roots
        self._unavailable_until = 0.0

    @staticmethod
    def _default_download_roots() -> list[Path]:
        home = Path.home()
        roots = [home / "Downloads"]
        roots.extend(home.glob("OneDrive*/Downloads"))
        return [path for path in roots if path.is_dir()]

    @staticmethod
    def _launch(url: str) -> None:
        chrome = next((path for path in _chrome_candidates() if path.is_file()), None)
        foreground = None
        if os.name == "nt":
            try:
                foreground = ctypes.windll.user32.GetForegroundWindow()
            except Exception:
                foreground = None
        if chrome:
            subprocess.Popen(
                [str(chrome), "--new-tab", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        elif os.name == "nt":
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            raise RuntimeError("Chrome is not installed")

        # Opening a background helper tab must not steal the user's current
        # working window. Chrome may activate asynchronously, so restore twice.
        if foreground and os.name == "nt":
            def restore():
                for delay in (0.25, 0.75):
                    time.sleep(delay)
                    try:
                        ctypes.windll.user32.SetForegroundWindow(foreground)
                    except Exception:
                        return
            threading.Thread(target=restore, name="Stacks browser focus restore", daemon=True).start()

    def _find_download(self, token: str, deadline: float) -> str | None:
        patterns = (f"{token}.download", f"{token}.download.crdownload")
        while time.monotonic() < deadline:
            for root in self._download_roots():
                transfer = root / "Stacks Browser Transfers"
                for name in patterns:
                    candidate = transfer / name
                    if candidate.is_file() and not candidate.name.endswith(".crdownload") and candidate.stat().st_size:
                        return str(candidate.resolve())
            time.sleep(0.25)
        return None

    def solve(self, url: str, timeout: int = 75) -> dict:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise RuntimeError("The trusted browser helper accepts HTTPS mirrors only")
        timeout = max(15, min(int(timeout), 120))
        if time.monotonic() < self._unavailable_until:
            return {
                "success": False,
                "error": "The installed Browser Helper is outdated or unavailable; using the silent route",
            }
        token = secrets.token_urlsafe(32)
        event = threading.Event()
        claim_event = threading.Event()
        job = {
            "url": url,
            "created": time.monotonic(),
            "claimed": False,
            "event": event,
            "claim_event": claim_event,
            "result": None,
        }
        with self._lock:
            self._jobs[token] = job
        try:
            self._launch(_with_job_fragment(url, token))
            if not claim_event.wait(min(8, timeout)):
                # Do not open a useless tab for every mirror. A successful
                # helper claim clears this process-local compatibility backoff.
                self._unavailable_until = time.monotonic() + 3600
                return {"success": False, "error": "Chrome opened the route but the Stacks Browser Helper did not claim it"}
            self._unavailable_until = 0.0
            remaining = max(1, timeout - 8)
            if not event.wait(remaining):
                return {"success": False, "error": "Chrome helper did not complete the protected request"}
            result = dict(job.get("result") or {})
            if result.get("download_name"):
                path = self._find_download(token, time.monotonic() + 8)
                if path:
                    result["download_path"] = path
                else:
                    result.setdefault("download_error", "Chrome completed the transfer but its file could not be located")
            return result
        finally:
            with self._lock:
                self._jobs.pop(token, None)

    def claim(self, token: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(token)
            if not job:
                return None
            job["claimed"] = True
            job["claim_event"].set()
            return {"url": job["url"], "expires_in": max(0, round(120 - (time.monotonic() - job["created"])))}

    def complete(self, token: str, result: dict) -> bool:
        with self._lock:
            job = self._jobs.get(token)
            if not job or job["event"].is_set():
                return False
            safe_result = {
                "success": bool(result.get("success")),
                "url": str(result.get("url") or job["url"])[:4096],
                "html": str(result.get("html") or "")[:8_000_000],
                "error": str(result.get("error") or "")[:2000],
                "download_name": str(result.get("download_name") or "")[:512],
                "resolved_url": str(result.get("resolved_url") or "")[:4096],
            }
            job["result"] = safe_result
            job["event"].set()
            return True

    def status(self) -> dict:
        with self._lock:
            active = len(self._jobs)
            claimed = sum(bool(job.get("claimed")) for job in self._jobs.values())
        return {
            "available": any(path.is_file() for path in _chrome_candidates()),
            "active": active,
            "claimed": claimed,
            "compatible": time.monotonic() >= self._unavailable_until,
        }
