# Third-party notices

Stacks for Windows is derived from [zelestcarlyone/stacks](https://github.com/zelestcarlyone/stacks), distributed under the MIT License found in this repository's [LICENSE](LICENSE). Copyright remains with the original authors and contributors.

The installer retrieves the newest official Windows x64 release of [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) at installation time. FlareSolverr is independently maintained and MIT-licensed. Its package includes a Chromium runtime and its own notices. Stacks records installed release provenance and SHA-256 in `%LOCALAPPDATA%\Stacks\services\flaresolverr\INSTALL.json`.

The installer also retrieves the newest official Windows x64 release of [aria2](https://github.com/aria2/aria2) for the on-demand preservation-torrent fallback. aria2 is independently maintained and GPL-2.0-or-later licensed. It is invoked only for a selected file, exits without seeding, and records release provenance and SHA-256 in `%LOCALAPPDATA%\Stacks\services\aria2\INSTALL.json`.

The installer retrieves the current stable Windows x64 [Tor Expert Bundle](https://www.torproject.org/) for an app-only, on-demand network route. The detached release signature is checked against the pinned Tor Browser Developers key fingerprint `EF6E286DDA85EA2A4BA7DE684E2C6E8793298290`. Tor is independently maintained and licensed; its package contains its complete notices. It binds only to a Stacks-private loopback SOCKS port and is not installed as a Windows service.

[Cloudflare WARP](https://one.one.one.one/) is never bundled. If a user explicitly chooses Install in Settings, Stacks downloads Cloudflare's latest official signed installer. WARP remains Cloudflare software under Cloudflare's terms. Stacks preserves externally installed WARP and records ownership only after a Stacks-requested installation completes.

The application also uses open-source Python and web packages declared in `requirements.txt`, `windows/requirements-build.txt`, and the web source tree, including Flask, Flask-CORS, Gunicorn (container builds), Waitress (Windows), pywebview, Requests, PySocks, PGPy, Beautiful Soup, PyYAML, bcrypt, PyInstaller, libsass, Pillow, Remix Icon, and ClipboardJS. Each component remains subject to its own license. No third-party trademark implies endorsement.

The Windows installer embeds Microsoft's signed
[Evergreen WebView2 Bootstrapper](https://developer.microsoft.com/microsoft-edge/webview2/).
On a computer where the shared WebView2 Runtime is missing, the bootstrapper
silently obtains the current runtime from Microsoft. WebView2 and its
bootstrapper are Microsoft software distributed and licensed under Microsoft's
terms; Stacks does not modify them. The bootstrapper is downloaded from
Microsoft during the release build and its Authenticode signature is required
to identify Microsoft Corporation before it can be included.
