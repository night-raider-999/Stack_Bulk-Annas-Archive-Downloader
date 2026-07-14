"""Conflict-safe status and lifecycle controls for optional desktop helpers."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import urllib.request


CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ExternalServices:
    """Coordinate helpers without taking ownership of pre-existing installs."""

    WARP_DOWNLOAD = "https://downloads.cloudflareclient.com/v1/download/windows/ga"

    def __init__(self, data_root, flaresolverr, flaresolverr_updater, aria2_updater, tor_updater=None, tor_service=None):
        self.data_root = Path(data_root)
        self.flaresolverr = flaresolverr
        self.updaters = {
            "flaresolverr": flaresolverr_updater,
            "aria2": aria2_updater,
        }
        if tor_updater:
            self.updaters["tor"] = tor_updater
        self.tor_service = tor_service
        self.warp_record = self.data_root / "services" / "warp" / "INSTALL.json"
        self._lock = threading.Lock()
        self._operations = {}
        self._last_results = {}

    @staticmethod
    def _run(command, timeout=20):
        return subprocess.run(
            command, capture_output=True, text=True, stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW, timeout=timeout, check=False,
        )

    @staticmethod
    def _record(updater):
        try:
            return json.loads(updater.record_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    @staticmethod
    def _webview_version():
        try:
            import winreg
            client = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
            for hive, flags in (
                (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_READ | winreg.KEY_WOW64_32KEY),
                (winreg.HKEY_CURRENT_USER, winreg.KEY_READ),
            ):
                try:
                    with winreg.OpenKey(hive, client, 0, flags) as key:
                        return str(winreg.QueryValueEx(key, "pv")[0])
                except OSError:
                    continue
        except Exception:
            pass
        return None

    @staticmethod
    def _warp_cli():
        candidates = [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Cloudflare" / "Cloudflare WARP" / "warp-cli.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Cloudflare" / "Cloudflare WARP" / "warp-cli.exe",
        ]
        return next((path for path in candidates if path.is_file()), None)

    def _warp_status(self):
        cli = self._warp_cli()
        owned = self.warp_record.is_file()
        if not cli:
            return {
                "installed": False, "running": False, "connected": False,
                "managed": False, "ownership": "not_installed", "version": None,
                "status": "Not installed", "can_install": True,
            }
        version_result = self._run([str(cli), "--version"], timeout=8)
        version_text = (version_result.stdout or version_result.stderr).strip()
        version_match = re.search(r"\d{4}\.\d+(?:\.\d+){1,2}", version_text)
        state_result = self._run([str(cli), "status"], timeout=10)
        state_text = (state_result.stdout or state_result.stderr).strip()
        lowered = state_text.lower()
        connected = "connected" in lowered and "disconnected" not in lowered
        connecting = "connecting" in lowered
        return {
            "installed": True, "running": True, "connected": connected,
            "connecting": connecting, "managed": owned,
            "ownership": "stacks" if owned else "external",
            "version": version_match.group(0) if version_match else version_text or None,
            "status": "Connected" if connected else ("Connecting" if connecting else "Disconnected"),
            "can_install": False,
        }

    def status(self):
        with self._lock:
            operations = dict(self._operations)
            results = dict(self._last_results)
        services = {}
        for name, updater in self.updaters.items():
            record = self._record(updater)
            installed = updater.executable() is not None
            running = self.flaresolverr._healthy() if name == "flaresolverr" else (
                bool(self.tor_service and self.tor_service.healthy()) if name == "tor" else False
            )
            services[name] = {
                "installed": installed,
                "running": running,
                "managed": True,
                "ownership": "stacks",
                "version": record.get("version"),
                "latest_version": results.get(name, {}).get("version"),
                "status": "Running" if running else ("Ready on demand" if installed and name in ("aria2", "tor") else ("Stopped" if installed else "Not installed")),
                "updating": name in operations,
                "operation": operations.get(name),
                "last_result": results.get(name),
            }
        services["webview2"] = {
            "installed": self._webview_version() is not None,
            "running": True,
            "managed": False,
            "ownership": "system",
            "version": self._webview_version(),
            "status": "Managed by Microsoft Edge Update",
            "updating": False,
        }
        services["warp"] = {**self._warp_status(),
            "updating": "warp" in operations,
            "operation": operations.get("warp"),
            "last_result": results.get("warp"),
        }
        return services

    def _start(self, name, action, operation):
        with self._lock:
            if name in self._operations:
                raise RuntimeError(f"{name} is already being updated")
            self._operations[name] = action

        def runner():
            try:
                result = operation() or {}
                result = {"success": True, **result}
            except Exception as exc:
                result = {"success": False, "error": str(exc)}
            result["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            with self._lock:
                self._last_results[name] = result
                self._operations.pop(name, None)

        threading.Thread(target=runner, name=f"Stacks {name} {action}", daemon=True).start()

    def update(self, name):
        if name == "webview2":
            raise RuntimeError("WebView2 is updated safely by Microsoft Edge Update")
        if name == "warp":
            if self._warp_cli() and not self.warp_record.is_file():
                raise RuntimeError("This WARP installation is externally managed and was left unchanged")
            return self.install_warp()
        updater = self.updaters.get(name)
        if not updater:
            raise RuntimeError("Unknown service")

        def operation():
            was_running = (name == "flaresolverr" and self.flaresolverr._healthy()) or (
                name == "tor" and self.tor_service and self.tor_service.healthy()
            )
            if name == "flaresolverr":
                self.flaresolverr.stop()
            elif name == "tor" and self.tor_service:
                self.tor_service.stop()
            updater.stop_running()
            try:
                return updater.update()
            finally:
                if was_running and name == "flaresolverr":
                    self.flaresolverr.start()
                elif was_running and name == "tor" and self.tor_service:
                    self.tor_service.start()

        self._start(name, "Updating", operation)
        return {"started": True}

    def update_all(self):
        started = []
        for name in ("flaresolverr", "aria2", "tor"):
            if name not in self.updaters:
                continue
            try:
                self.update(name)
                started.append(name)
            except RuntimeError:
                pass
        if self.warp_record.is_file():
            try:
                self.update("warp")
                started.append("warp")
            except RuntimeError:
                pass
        return {"started": started}

    def ensure_tor(self):
        if not self.tor_service:
            raise RuntimeError("Tor routing is unavailable")
        if not self.tor_service.updater.executable():
            raise RuntimeError("Tor is not installed yet; use Update all in Services")
        self.tor_service.start()
        return {
            "running": self.tor_service.healthy(),
            "socks_url": "socks5h://127.0.0.1:19050",
            "browser_proxy_url": "http://127.0.0.1:19052",
        }

    def refresh_tor(self):
        if not self.tor_service:
            raise RuntimeError("Tor routing is unavailable")
        return {**self.ensure_tor(), **self.tor_service.new_identity()}

    def schedule_auto_update(self):
        """Check once daily, after startup, without delaying the desktop window."""
        stamp = self.data_root / "services" / "AUTO_UPDATE.json"

        def delayed():
            time.sleep(20)
            try:
                checked = json.loads(stamp.read_text(encoding="utf-8")).get("checked_at", 0)
            except Exception:
                checked = 0
            if time.time() - float(checked or 0) < 86400:
                return
            self.update_all()
            stamp.parent.mkdir(parents=True, exist_ok=True)
            stamp.write_text(json.dumps({"checked_at": time.time()}) + "\n", encoding="utf-8")

        threading.Thread(target=delayed, name="Stacks service auto-update", daemon=True).start()

    def set_warp(self, enabled):
        cli = self._warp_cli()
        if not cli:
            raise RuntimeError("Cloudflare WARP is not installed")
        result = self._run([str(cli), "connect" if enabled else "disconnect"], timeout=30)
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout).strip() or "WARP did not accept the request")
        return self._warp_status()

    def install_warp(self):
        def operation():
            self.warp_record.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="Stacks-WARP-") as temporary:
                installer = Path(temporary) / "Cloudflare_WARP_latest.msi"
                request = urllib.request.Request(self.WARP_DOWNLOAD, headers={"User-Agent": "Stacks-Windows service installer"})
                with urllib.request.urlopen(request, timeout=120) as response, installer.open("wb") as output:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                signature = self._run([
                    "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                    f"$s=Get-AuthenticodeSignature -LiteralPath '{str(installer).replace(chr(39), chr(39)*2)}'; "
                    "if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Cloudflare'){exit 8}",
                ], timeout=30)
                if signature.returncode:
                    raise RuntimeError("The official WARP installer signature could not be verified")
                process = subprocess.run(
                    ["msiexec.exe", "/i", str(installer), "/passive", "/norestart"],
                    timeout=600, check=False,
                )
                if process.returncode not in (0, 3010):
                    raise RuntimeError(f"WARP installer exited with code {process.returncode}")
            if not self._warp_cli():
                raise RuntimeError("WARP installation completed but warp-cli was not found")
            record = {
                "ownership": "stacks", "source": self.WARP_DOWNLOAD,
                "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            self.warp_record.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            return {"installed": True, "requires_acceptance": True}

        self._start("warp", "Installing", operation)
        return {"started": True}

    def remove_owned(self):
        """Remove only WARP that a completed Stacks install explicitly claimed."""
        if not self.warp_record.is_file():
            return {"warp": "preserved_external"}
        try:
            import winreg
            product_code = None
            uninstall = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, uninstall, 0, winreg.KEY_READ | view) as root:
                        for index in range(winreg.QueryInfoKey(root)[0]):
                            name = winreg.EnumKey(root, index)
                            try:
                                with winreg.OpenKey(root, name) as entry:
                                    display = str(winreg.QueryValueEx(entry, "DisplayName")[0])
                                if "cloudflare warp" in display.lower() or "cloudflare one" in display.lower():
                                    product_code = name if name.startswith("{") else None
                                    if product_code:
                                        break
                            except OSError:
                                continue
                except OSError:
                    continue
                if product_code:
                    break
            if product_code:
                result = subprocess.run(
                    ["msiexec.exe", "/x", product_code, "/passive", "/norestart"],
                    timeout=600, check=False,
                )
                if result.returncode not in (0, 1605, 3010):
                    raise RuntimeError(f"WARP uninstaller exited with code {result.returncode}")
            self.warp_record.unlink(missing_ok=True)
            return {"warp": "removed" if product_code else "already_absent"}
        except Exception:
            # Retain the ownership record so a later uninstall/repair can retry.
            raise
