"""Last-resort download support for Anna's Archive preservation torrents."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time

import requests


MAX_TORRENT_BYTES = 32 * 1024 * 1024
PRESERVATION_STALL_SECONDS = 60


class BencodeError(ValueError):
    pass


def _decode_bencode(data: bytes):
    """Decode enough bencode to inspect a trusted torrent metadata file."""
    position = 0

    def decode():
        nonlocal position
        if position >= len(data):
            raise BencodeError("Unexpected end of torrent metadata")
        token = data[position:position + 1]
        if token == b"i":
            position += 1
            end = data.find(b"e", position)
            if end < 0:
                raise BencodeError("Unterminated integer")
            value = int(data[position:end])
            position = end + 1
            return value
        if token == b"l":
            position += 1
            value = []
            while data[position:position + 1] != b"e":
                value.append(decode())
            position += 1
            return value
        if token == b"d":
            position += 1
            value = {}
            while data[position:position + 1] != b"e":
                key = decode()
                item = decode()
                value[key] = item
            position += 1
            return value
        separator = data.find(b":", position)
        if separator < 0:
            raise BencodeError("Invalid byte string")
        length = int(data[position:separator])
        position = separator + 1
        value = data[position:position + length]
        if len(value) != length:
            raise BencodeError("Truncated byte string")
        position += length
        return value

    result = decode()
    if position != len(data):
        raise BencodeError("Unexpected trailing torrent data")
    return result


def _torrent_target(data: bytes, md5: str, target_name: str | None = None) -> tuple[int, int, tuple[str, ...]]:
    metadata = _decode_bencode(data)
    info = metadata.get(b"info", {})
    files = info.get(b"files", [])
    wanted = md5.lower()
    for index, item in enumerate(files, start=1):
        parts = tuple(part.decode("utf-8", "replace") for part in item.get(b"path", []))
        leaf = parts[-1] if parts else ""
        target_match = target_name and (
            leaf.lower() == target_name.lower()
            or Path(leaf).stem.lower() == Path(target_name).stem.lower()
        )
        if parts and (Path(leaf).stem.lower() == wanted or target_match):
            root = info.get(b"name", b"").decode("utf-8", "replace")
            return index, int(item.get(b"length", 0)), ((root,) + parts if root else parts)
    name = info.get(b"name", b"").decode("utf-8", "replace")
    if Path(name).stem.lower() == wanted:
        return 1, int(info.get(b"length", 0)), (name,)
    raise BencodeError(f"Torrent does not contain {md5}")


def _aria2_executable() -> tuple[Path | None, str]:
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    root = local / "Stacks" / "services" / "aria2"
    matches = sorted(root.rglob("aria2c.exe")) if root.exists() else []
    if matches:
        return matches[0], "managed latest"
    resource_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
    embedded_root = resource_root / "helpers" / "aria2"
    embedded = sorted(embedded_root.rglob("aria2c.exe")) if embedded_root.exists() else []
    if embedded:
        return embedded[0], "embedded fallback"
    found = shutil.which("aria2c")
    return (Path(found), "system PATH") if found else (None, "missing")


def _safe_filename(title: str | None, source_name: str) -> str:
    filename = title or source_name
    filename = re.sub(r'[<>:"/\\|?*]', "_", filename)
    if not Path(filename).suffix:
        suffix = Path(source_name).suffix or ".epub"
        filename += suffix
    return filename


def _calculate_md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _reserve_loopback_port() -> int:
    """Ask Windows for an unused loopback port for this short-lived helper."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _prepare_work_root(work_root: Path) -> None:
    """Keep aria2's piece-verified partial data so retries can resume."""
    work_root.mkdir(parents=True, exist_ok=True)


def _aria2_status(session: requests.Session, port: int, token: str):
    """Return aria2's real active byte counts, never sparse-file size."""
    payload = {
        "jsonrpc": "2.0",
        "id": "stacks",
        "method": "aria2.tellActive",
        "params": [
            f"token:{token}",
            ["completedLength", "totalLength", "downloadSpeed", "status"],
        ],
    }
    try:
        response = session.post(
            f"http://127.0.0.1:{port}/jsonrpc",
            json=payload,
            timeout=1,
        )
        response.raise_for_status()
        active = response.json().get("result", [])
        return active[0] if active else None
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None


def _made_download_progress(
    aria_status,
    current_size: int,
    last_completed: int,
    current_mtime: int,
    last_mtime: int,
) -> bool:
    """Prefer aria2's byte counter; file touches alone are not progress."""
    if aria_status is not None:
        return current_size > last_completed
    return current_mtime != last_mtime


def _stop_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


def download_from_torrent(d, torrent_url: str, md5: str, title=None, subfolder=None):
    """Download one MD5-selected file without requiring a system torrent client."""
    executable, executable_source = _aria2_executable()
    if executable is None:
        d.logger.error("No aria2 helper is available (managed, embedded, or PATH)")
        return None
    d.logger.info("Preservation helper: %s (%s)", executable, executable_source)

    work_root = d.incomplete_dir / f"torrent-{md5.lower()}"
    _prepare_work_root(work_root)
    torrent_path = work_root / "source.torrent"
    aria_log = work_root / "aria2.log"

    completed = False
    try:
        if getattr(d, "status_callback", None):
            d.status_callback("Loading preservation source...")
        from urllib.parse import parse_qs, urldefrag
        fetch_url, fragment = urldefrag(torrent_url)
        target_name = parse_qs(fragment).get("stacks_target", [None])[0]
        response = d.session.get(fetch_url, stream=True, timeout=45)
        response.raise_for_status()
        total = 0
        with torrent_path.open("wb") as output:
            for chunk in response.iter_content(64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_TORRENT_BYTES:
                    raise BencodeError("Torrent metadata exceeded its safety limit")
                output.write(chunk)

        data = torrent_path.read_bytes()
        file_index, file_size, relative_parts = _torrent_target(data, md5, target_name)
        source_path = work_root.joinpath(*relative_parts)
        source_path.parent.mkdir(parents=True, exist_ok=True)
        if getattr(d, "status_callback", None):
            d.status_callback("Downloading from preservation peers...")

        rpc_port = _reserve_loopback_port()
        rpc_token = secrets.token_urlsafe(24)
        command = [
            str(executable),
            "--select-file", str(file_index),
            "--dir", str(work_root),
            "--seed-time=0",
            f"--bt-stop-timeout={PRESERVATION_STALL_SECONDS}",
            "--file-allocation=none",
            "--summary-interval=0",
            "--console-log-level=warn",
            "--log-level=notice",
            "--log", str(aria_log),
            "--enable-color=false",
            "--enable-rpc=true",
            "--rpc-listen-all=false",
            "--rpc-listen-port", str(rpc_port),
            "--rpc-secret", rpc_token,
            "--allow-overwrite=true",
            "--auto-file-renaming=false",
            str(torrent_path),
        ]
        process = subprocess.Popen(
            command,
            cwd=str(work_root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        rpc_session = requests.Session()
        rpc_session.trust_env = False
        started = time.monotonic()
        last_completed = 0
        last_activity = started
        last_mtime = 0
        selected_file_complete = False
        while process.poll() is None:
            time.sleep(0.5)
            now = time.monotonic()
            aria_status = _aria2_status(rpc_session, rpc_port, rpc_token)
            if aria_status:
                current_size = int(aria_status.get("completedLength", 0))
                reported_total = int(aria_status.get("totalLength", 0)) or file_size
                speed = int(aria_status.get("downloadSpeed", 0))
            else:
                # RPC can take a moment to come online. File mtime remains useful
                # for stall detection, but sparse-file length must never be shown
                # as completed download progress.
                current_size = last_completed
                reported_total = file_size
                speed = 0

            current_mtime = source_path.stat().st_mtime_ns if source_path.exists() else 0
            if _made_download_progress(
                aria_status, current_size, last_completed, current_mtime, last_mtime,
            ):
                last_activity = now
            last_completed = max(last_completed, current_size)
            last_mtime = current_mtime

            # With --select-file, aria2 may keep the torrent session alive
            # after the requested file is fully written. The selected file's
            # RPC byte totals can lead the on-disk writer, so only the requested
            # file's exact MD5 is a safe early-completion boundary.
            if file_size > 0 and last_completed >= file_size and source_path.is_file():
                try:
                    selected_file_complete = _calculate_md5(source_path).lower() == md5.lower()
                except OSError:
                    selected_file_complete = False
                if selected_file_complete:
                    _stop_process(process)
                    break

            if now - last_activity >= PRESERVATION_STALL_SECONDS:
                d.logger.warning(
                    "Preservation peers made no progress for %ss; trying the next route",
                    PRESERVATION_STALL_SECONDS,
                )
                _stop_process(process)
                rpc_session.close()
                return None

            if d.progress_callback:
                keep_going = d.progress_callback({
                    "total_size": reported_total or None,
                    "downloaded": min(last_completed, reported_total) if reported_total else last_completed,
                    "percent": round(min(last_completed, reported_total) / reported_total * 100, 1) if reported_total else 0,
                    "speed": speed,
                })
                if keep_going is False:
                    _stop_process(process)
                    rpc_session.close()
                    return None
        rpc_session.close()

        if (not selected_file_complete and process.returncode != 0) or not source_path.is_file():
            details = ""
            try:
                lines = aria_log.read_text(encoding="utf-8", errors="replace").splitlines()
                details = " | ".join(lines[-8:])
            except OSError:
                pass
            d.logger.warning(
                "Preservation download exited with code %s%s",
                process.returncode,
                f": {details}" if details else "",
            )
            return None
        actual = _calculate_md5(source_path)
        if actual.lower() != md5.lower():
            d.logger.error(f"Preservation download MD5 mismatch: expected {md5}, got {actual}")
            return None

        output_dir = d.output_dir / subfolder.lstrip("/") if subfolder else d.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        final_path = d.get_unique_filename(output_dir / _safe_filename(title, source_path.name))
        shutil.move(str(source_path), str(final_path))
        completed = True
        d.logger.info(f"Downloaded and verified from preservation torrent: {final_path.name}")
        return final_path
    except Exception as exc:
        d.logger.error(f"Preservation download failed: {exc}")
        return None
    finally:
        if completed and work_root.exists():
            shutil.rmtree(work_root, ignore_errors=True)
