# Stacks for Windows

![Stacks logo](web/images/logo.svg)

Stacks is a download queue manager for Anna's Archive. This edition turns the
original containerized web project into a self-running Windows desktop app with
a modern responsive interface, a per-user `.exe` installer, and managed download
helpers. Docker, a browser window, Python, a torrent client, and command-line setup
are not required for normal Windows use.

This repository is a fully open-source continuation of
[zelestcarlyone/stacks](https://github.com/zelestcarlyone/stacks). The original
architecture, downloader, queue, API, browser helper, documentation, and MIT
license remain credited to the upstream authors. Windows packaging, native app
hosting, install-time service management, bulk intake, theming, responsive UI,
and related reliability work are additions in this edition.

> Use Stacks only for material you are legally allowed to obtain. Respect
> copyright, applicable law, website terms, authors, and publishers.

## What this edition adds

- A native Windows window backed by Edge WebView2; no separate browser tab.
- A small per-user installer and Start menu entry. Administrator approval is
  needed only if the user explicitly chooses to install optional WARP.
- A redesigned light/dark/system UI with rounded controls and responsive layout.
- Sign-in disabled by default for a local desktop-first experience.
- A native download-folder chooser.
- Show/hide buttons for secret keys, passwords, and proxy credentials.
- Bulk queue entry by pasted lines or streamed `.txt` import.
- Stable keyed queue/history rendering that does not flicker on polling.
- Native Open file, Show in folder, and guarded history deletion actions.
- Stable multi-select, Select all, and bulk removal in Queue and History.
- Immediate Explorer refresh notification when a file completes.
- A managed local FlareSolverr process with visible health and version state.
- A signed, isolated Tor Expert Bundle that routes only Stacks traffic through
  a loopback SOCKS port and runs without a browser window, login, or system VPN.
- Silent native WebView2 challenge sessions, used only after direct and Tor
  routes fail; ordinary operation does not open another window.
- Optional Cloudflare WARP detection, official installation, status, and
  connect/disconnect control. Existing external WARP installations are never
  reconfigured, replaced, or removed by Stacks.
- Correct non-fast fallback semantics: every distinct partner URL is attempted,
  browser-challenge failures are de-duplicated, and a hash-verified preservation
  torrent is available when direct mirrors are unavailable.
- An on-demand aria2 helper for the preservation route, with an installer-managed
  current copy and an embedded offline fallback. It never runs as a background service.
- Preservation progress comes from aria2's loopback-only authenticated status API,
  avoiding false 100% readings from sparse torrent files; stalled peers are bounded
  and retried instead of leaving a queue item hanging indefinitely.
- A future-safe installer policy: setup asks the official FlareSolverr, aria2,
  and Tor stable-release feeds for their latest Windows x64 assets at installation
  time, validates downloads and archives (including Tor's pinned OpenPGP signing
  key), and installs them transactionally.
- Graceful app, worker, web-service, and helper shutdown.
- Seamless in-place upgrades: setup requests a graceful shutdown, waits for the
  app mutex, and stops only managed helper processes whose executable lives in
  Stacks' own service directory before replacing files.
- An independent worker heartbeat that stays alive during long browser,
  content-addressed, and torrent waits, preventing false dead-worker recovery
  and duplicate downloads.
- An independent command monitor that keeps Cancel and Remove responsive while a
  mirror is resolving, waiting for a response, or between preservation retries.
- Bounded status rendering so very large queues remain usable while queue data
  continues to live in SQLite.

All existing navigation remains: **Downloads**, **Settings**, and **Console**.
The existing queue, history, fast-download, mirror fallback, proxy, login,
Tampermonkey, and API capabilities remain available.

## Install on Windows

### Requirements

- 64-bit Windows 10 or Windows 11.
- No separately installed runtime or helper. Setup detects WebView2 and, when
  absent, silently installs Microsoft's current shared Evergreen runtime.
- Internet access is recommended during setup so managed helpers can be refreshed.
  If that check is temporarily unavailable, the embedded preservation helper remains usable.
- Roughly 40 MiB for Stacks itself. FlareSolverr is substantially larger because
  its official Windows distribution includes its browser/runtime; size varies by
  release. The downloaded ZIP is deleted after installation.

### Steps

1. Run `release/Stacks-Setup-1.9.5-Windows-x64.exe`.
2. Keep or clear the optional desktop-shortcut checkbox.
3. Allow setup to download the current official FlareSolverr, aria2, and Tor Windows
   x64 releases. No Docker, torrent client, or separate service installation is needed.
4. Open **Stacks** from the Start menu.

Rerunning the installer is also the update/repair path. It can be started while
Stacks is open: setup closes the current app cleanly, refreshes the managed
helpers, replaces the application files, and can reopen Stacks at the end. A
setup mutex prevents a second double-click from running a competing installer.

The default installation is:

```text
%LOCALAPPDATA%\Programs\Stacks
```

User data is deliberately separate so upgrades do not overwrite it:

```text
%LOCALAPPDATA%\Stacks\config       configuration and SQLite queue
%LOCALAPPDATA%\Stacks\logs         application logs
%LOCALAPPDATA%\Stacks\cache        cookies and transient application cache
%LOCALAPPDATA%\Stacks\services     installer-managed external services
%USERPROFILE%\Downloads\Stacks     default completed/incomplete downloads
```

The installer is not code-signed. Windows may show its standard reputation
warning for a locally built open-source executable; verify the release hash when
one is published alongside the installer.

## Everyday use

### Add one download

Open **Downloads**, paste either a 32-character MD5 or an Anna's Archive item URL,
then select **Add to queue**. Stacks extracts the MD5, retrieves metadata and
mirrors, downloads the file, and moves the result to History.

The queue controls let you pause/resume processing, remove a waiting item,
cancel and requeue an active item, or remove it completely. History supports
retry and clearing. Progress, speed, mirror state, failures, and recent logs are
available without leaving the app.

### Add many downloads

Select **Bulk** on Downloads. One non-empty line equals one item. Lines may
contain MD5s or Anna's Archive URLs, and both may be mixed. The `?` control next
to the panel explains the format in the app.

- Paste lines into the multiline box and select **Add all**; or
- choose **Import .txt**. The file is decoded and uploaded in small chunks rather
  than loaded into the interface all at once.

Blank lines are ignored. Invalid lines are counted. Existing active or completed
items and duplicates in the same import are skipped. The client uses batches of
250 and the API accepts at most 1,000 items per request, so an import can contain
far more lines without creating an oversized request.

### Browser helper and Tampermonkey

The **Browser helper** link opens instructions for adding Stacks controls to
Anna's Archive pages. The bundled userscript is
`web/tamper/stacks_extension.user.js`. It uses the local API at port 7788 and an
API/downloader key from Settings. Never share either key.

## Settings reference

Settings are organized into sections and save through the existing Stacks
configuration API.

| Section | Important settings |
| --- | --- |
| Account | Theme (System, Light, Dark), optional sign-in, username/password, API keys and reveal controls |
| Downloads | Native output-folder picker, delay, retry count, resume attempts, title naming, hash naming, incomplete path, subdirectories |
| Fast download | Enable Anna's Archive fast downloads, enter/reveal/test the membership secret key |
| Services | Automatic daily checks, Update all, per-service version/status/update for FlareSolverr, aria2c, Tor, WebView2, and optional WARP; WARP connect/disconnect |
| Proxy | Enable, set URL/username/password, reveal the password, and test the connection |
| Logging | Select INFO, ERROR, WARN, or DEBUG |

Theme choice is stored locally in the embedded view and takes effect immediately.
System mode follows the Windows color preference. Sign-in is off by default, but
can be enabled when the app is used on a shared computer. Stacks binds its local
service to `127.0.0.1`; do not make it internet-facing without HTTPS and a proper
access-control layer.

The output folder is an absolute Windows path. It is shown as a dedicated bar on
Downloads, separate from the single and Bulk intake controls. Browse saves the
new folder immediately and the next queued job uses it without restarting.
Incomplete and configured subdirectory paths retain the upstream portable
`/download/...` convention.

Successful History rows can open their downloaded file or reveal it in Explorer.
Removing one opens a confirmation dialog. The optional file checkbox moves the
download to the Windows Recycle Bin; leaving it clear removes only the history
entry. Failed rows retain Retry and history-only removal.

## Managed helper behavior

On every installation or upgrade the installer attempts to refresh managed
helpers to the newest official release available at that time. It:

1. Queries the official FlareSolverr and aria2 `releases/latest` APIs and Tor's stable release feed.
2. Selects each project's Windows x64 package.
3. Streams it to a temporary file with an upper size bound and completeness check.
4. Computes SHA-256 and rejects ZIP entries that would escape the staging folder.
5. Verifies that `flaresolverr.exe`, `aria2c.exe`, and `tor.exe` exist in their respective packages. Tor's detached signature must match the pinned official Tor Browser Developers key fingerprint.
6. Swaps the staged release into `%LOCALAPPDATA%\Stacks\services` and restores
   the previous working release if the swap fails.
7. Deletes temporary download/extraction data.

The release also embeds the newest official aria2 available when the installer
was built. This is a last-resort fallback if an install-time update is offline,
interrupted, or later removed. The app starts FlareSolverr hidden, waits for its local health endpoint, exposes its
status in Settings, and stops the process when Stacks exits. Tor starts on demand,
binds only to `127.0.0.1:19050`, and affects no other application. aria2 starts only if
the preservation fallback is needed, downloads only the selected MD5 file, stops
without seeding, and the result is accepted only after its MD5 matches. Helper
update failures are recorded but do not prevent Stacks from using independent routes.

The Services page checks Stacks-owned helpers once daily when automatic updates
are enabled. Manual updates run in the background and expose progress/result
state. WebView2 remains controlled by Microsoft Edge Update. WARP is optional,
off by default, and device-wide when connected. Stacks records WARP ownership
only after its own official installation completes; uninstall can remove that
owned copy, while any pre-existing WARP installation is always preserved.

### Non-fast route order

Stacks first attempts the fastest reachable direct response. When a protected
page rejects that request, the default-on trusted-browser route opens it in the
user's existing Chrome session as a background tab. The Browser Helper returns
only the resolved DOM or completed transfer through an unguessable loopback job
token; it never exports the profile or cookies. Stacks restores the previously
focused window and closes the helper tab after completion.

By default **Use my existing browser session** is off. When it is off—or the helper is unavailable—
Stacks uses a completely silent WebView2 profile. Trust state persists per host,
while direct and Tor identities remain isolated. A failed browser route then
rotates Tor circuits and tries known onion/current clearnet equivalents; Tor
browser traffic uses Tor's loopback HTTP tunnel so `.onion` DNS never reaches
Windows. FlareSolverr remains an additional challenge fallback. If the user has
enabled WARP, its changed device route is available to subsequent retries. The
exact-MD5-verified aria2 preservation torrent is the final route. No HTML error
page, challenge response, or gateway payload is accepted as a book. In the
default speed-first mode, a structurally valid book from a direct mirror is kept
even when its MD5 differs; History marks it as **Different MD5** and offers
**Find exact MD5**, which preserves the usable file until an exact replacement
has been verified. Ambiguous filenames are assigned an extension from a format
label, URL, or the downloaded file signature, so labels such as `(epub)` cannot
be mistaken for a malformed extension.

When a Tor exit is blocked, Stacks authenticates to its own loopback-only Tor
control port and requests `NEWNYM`. Tor then isolates subsequent requests onto
clean circuits and clears its client DNS cache. Stacks respects Tor's rate
limit and makes at most two circuit attempts per candidate. This never changes
the Windows proxy and does not route other applications through Tor.

Library Genesis pages use a dedicated semantic adapter: signed `get.php` links
must contain both the requested MD5 and a key. MD5-bearing language selectors,
catalog navigation, covers, advertisements, and error HTML are never treated as
book files. Routes with deterministic adapters are tried before unclassified
HTML pages; observed binary responses still undergo the usual content and MD5
checks.

Once per day, Stacks reads the maintained Shadow Libraries LibGen directory,
accepts only validated `libgen.*` HTTPS hosts, and creates an independent MD5
route for each—even when Anna's metadata contains no LibGen entry. The last
known good list remains available offline; newly added,
repaired, or removed hosts are then handled by the same content-validated health
ranking instead of requiring one hard-coded working domain.

An exact MD5 identifies one byte-for-byte file, not every edition or conversion
of a book. If every exact route fails because LibGen indexes the same work under
a different MD5, Stacks adds a later same-work search. It first uses a
checksum-valid ISBN when Anna exposes one. For records without an ISBN, it
derives title and author from Anna's filepath and accepts only rows containing
every meaningful title-and-author token, preferring the requested file format.
The resulting file remains marked as a non-exact speed-first copy so **Find
exact MD5** can still replace it later; this fallback never outranks an exact
route.

Successful and failed routes are measured after content validation, not merely
after an HTTP response. Stacks keeps those results in its local database and
uses the success history, consecutive failures, and average completion time to
rank equivalent route types on later downloads. A newly discovered route is
still tried, while repeatedly failing routes move behind proven healthy ones;
this lets the order adapt without hard-coding today's fastest host or allowing
an HTML challenge page to count as a success.

Mirror extraction is semantic rather than limited to one fixed page template.
It recognizes current and future Z-Library domain families, same-site download
controls, redirects, and binary responses. For IPFS, Stacks follows the live
gateway index, discovers every currently published gateway instead of relying
on two hard-coded hosts, checks candidates concurrently, and promotes the
fastest response that is actually a file. Unresponsive candidates remain
available behind healthy routes so a transient probe never permanently removes
a possible source. Because the live gateway list is optional, a browser-protected
index is skipped after a short bounded request instead of blocking the scraper;
the independent partner routes and preservation fallback continue immediately.

For protected Z-Library transfers, Stacks keeps the file request inside the
same isolated browser connection that solved the page. This is necessary where
the server returns HTTP 503 even when another client replays the browser's URL,
cookies, user agent, and referrer. The browser writes only to an app-owned cache;
Stacks then performs its normal format checks, MD5 policy, filename selection,
atomic move into the chosen download folder, and History update. No Save As
dialog or system-wide proxy change is used.

`windows/service-manifest.json` documents the dynamic selection policy and a
verified release snapshot for maintainers. The snapshot is informational; it
does not pin future installations.

## Configuration details

The active file is `%LOCALAPPDATA%\Stacks\config\config.yaml`. The full schema is
`files/config_schema.yaml`. Notable defaults are:

```yaml
server:
  host: 127.0.0.1
  port: 7788
login:
  disable: true
downloads:
  output_folder: null
  incomplete_folder_path: /download/incomplete
flaresolverr:
  enabled: true
  managed: true
  url: http://127.0.0.1:8191
services:
  auto_update: true
```

On first desktop migration, Stacks enables the managed helper and disables login.
It records a migration version so a later user choice is not overwritten.
Passwords remain bcrypt-hashed. Session/API secrets are generated automatically.
Sensitive values returned by the configuration API are masked.

## Local API

The desktop app retains the upstream HTTP API on `http://127.0.0.1:7788` for its
UI and browser integration. Important routes include:

| Method and route | Purpose |
| --- | --- |
| `GET /api/health` | Local readiness |
| `GET /api/version` | App/userscript versions |
| `GET /api/status?queue_limit=200` | Active, bounded queued, history, workers |
| `POST /api/queue/add` | Add one MD5 or URL |
| `POST /api/queue/bulk` | Add a validated chunk of up to 1,000 lines |
| `POST /api/queue/pause` | Pause/resume |
| `POST /api/queue/remove` | Remove waiting item |
| `POST /api/queue/current/cancel` | Cancel/requeue active item |
| `POST /api/queue/current/remove` | Stop/remove active item |
| `GET/POST /api/config` | Read/update settings |
| `POST /api/config/test_key` | Test fast-download key |
| `POST /api/config/test_flaresolverr` | Test helper endpoint |
| `POST /api/config/test_proxy` | Test proxy |
| `POST /api/queue/remove-bulk` | Remove selected waiting items |
| `POST /api/history/delete-bulk` | Remove selected history entries, optionally deleting files |
| `POST /api/desktop/choose-download-folder` | Native picker bridge |
| `GET /api/services/status` | Managed helper state/version |
| `GET /api/logs` | Recent console log buffer |

See `docs/api.md` for request/response examples. Authentication behavior follows
the Account setting; downloader keys can be granted narrower permissions.

## Troubleshooting

**Setup says it cannot install the managed service**

- Confirm GitHub is reachable and retry setup.
- Check VPN, proxy, antivirus, or corporate filtering.
- Do not download an arbitrary replacement executable from a third-party site.

**The app opens but the helper is unavailable**

- Open Settings → FlareSolverr and read the status/version.
- Make sure port 8191 is free.
- Rerun the installer to repair and update the managed release.
- Review `%LOCALAPPDATA%\Stacks\logs`.

**A download receives HTTP 403 or has no working mirror**

- Confirm the managed helper is running and test its connection.
- Stacks tries every distinct slow partner, content-addressed replicas when
  published, external mirrors, and an exact-file preservation torrent.
- Retry later because mirror availability changes.
- Configure a working proxy if your network requires one.
- A valid fast-download membership key may bypass mirror scraping.

No downloader can guarantee retrieval of a nonexistent MD5, a file that is no
longer hosted or seeded anywhere, an invalid link, or a device without working
Internet access. Stacks never presents an HTML or gateway response as a book.
Speed-first direct copies with a different checksum are clearly marked rather
than silently represented as exact; use **Find exact MD5** when byte-for-byte
identity is required.

**Port 7788 is occupied**

- Close the other program, or change `server.port` while Stacks is closed.
- Keep the host on `127.0.0.1` for desktop use.

**The download folder is unavailable**

- Choose another absolute, writable folder in Settings → Downloads.
- Network/removable folders must be mounted before Stacks starts.

**Reset account credentials**

For Docker/source deployments, start once with `RESET_ADMIN=true`, `USERNAME`,
and `PASSWORD`. Desktop users can normally change credentials in Account; back
up and edit the YAML only when the UI cannot be reached.

## Uninstall and data retention

Use Windows **Installed apps → Stacks → Uninstall**. Uninstall stops Stacks and
asks whether managed download helpers should also be removed. The default keeps
them for a later reinstall; select **Also remove managed download helpers** for a
clean helper removal. Configuration, logs, queue data, and downloads are always
kept to avoid destructive data loss. Delete `%LOCALAPPDATA%\Stacks` manually only
when you want to erase all app state. Downloaded books remain in the selected output folder.

For compatibility with older installed versions, a keep-helper uninstall moves
the managed service directory temporarily outside the legacy uninstall-log path
and restores it afterward. A later setup also recovers that temporary directory
if an uninstall was interrupted.

## Build the Windows release

### Prerequisites

- Windows 10/11 x64
- Python 3.11 x64
- Node.js/npm (only needed to recompile Sass)
- Inno Setup 6
- Microsoft Edge/WebView2

From PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\windows\build.ps1 -Clean
```

The script creates an isolated `.build-venv`, installs runtime/build
requirements, compiles Sass when Node is available, builds the one-folder app
with PyInstaller, then builds the installer with Inno Setup. Outputs appear in
`dist`. To test only the app bundle, use `-SkipInstaller`.

Release maintainers should verify:

```powershell
git diff --check
node --check web\script\app.js
python -m compileall -q src
Get-FileHash dist\Stacks-Setup-1.9.5-Windows-x64.exe -Algorithm SHA256
```

Tag pushes matching `v*` also run `.github/workflows/windows-release.yml` and
upload the installer artifact.

## Architecture

```text
Stacks.exe / WebView2 window
  ├─ local Flask/Werkzeug service (127.0.0.1:7788)
  ├─ coordinator process
  ├─ scraper process
  ├─ download worker process
  ├─ SQLite queue under %LOCALAPPDATA%\Stacks\config
  └─ managed FlareSolverr (127.0.0.1:8191)
```

The desktop host is `src/stacks/windows.py`. The original Flask/API/downloader
code remains under `src/stacks`, and the interface remains ordinary open web
source under `web`. The executable is a packaging convenience, not a closed
rewrite.

## Original Docker deployment

Windows users do not need this section. It is retained so the repository is
self-contained for Linux/server and existing upstream users.

### Docker Compose

```yaml
networks:
  default:
    name: stacks

services:
  stacks:
    image: zelest/stacks:latest
    container_name: stacks
    stop_signal: SIGTERM
    stop_grace_period: 30s
    ports:
      - "7788:7788"
    volumes:
      - /path/to/config:/opt/stacks/config
      - /path/to/download:/opt/stacks/download
      - /path/to/logs:/opt/stacks/logs
    restart: unless-stopped
    environment:
      - USERNAME=admin
      - PASSWORD=replace-this-password
      - SOLVERR_URL=flaresolverr:8191
      - TZ=UTC

  flaresolverr:
    image: ghcr.io/flaresolverr/flaresolverr:latest
    container_name: flaresolverr
    ports:
      - "8191:8191"
    environment:
      - LOG_LEVEL=info
    restart: unless-stopped
```

Change all host paths and the password, then run `docker compose up -d`. On
Windows Docker volume paths use forward slashes, such as `C:/Stacks/download`.
`USERNAME` and `PASSWORD` affect first initialization; later changes belong in
the UI/YAML. Use `RESET_ADMIN=true` for one startup to reset credentials.

Docker CLI equivalents:

```bash
docker network create stacks
docker run -d --name flaresolverr --network stacks -p 8191:8191 \
  -e LOG_LEVEL=info --restart unless-stopped \
  ghcr.io/flaresolverr/flaresolverr:latest
docker run -d --name stacks --network stacks --stop-signal SIGTERM \
  -p 7788:7788 \
  -v /path/to/config:/opt/stacks/config \
  -v /path/to/download:/opt/stacks/download \
  -v /path/to/logs:/opt/stacks/logs \
  -e USERNAME=admin -e PASSWORD=replace-this-password \
  -e SOLVERR_URL=flaresolverr:8191 -e TZ=UTC \
  --restart unless-stopped zelest/stacks:latest
```

Containers run as root by default. To make created files belong to a host user,
add `user: 1000:1000` in Compose or `--user 1000:1000` in `docker run`, then fix
existing ownership with `chown -R` if needed. Never expose port 7788 publicly
with default credentials; prefer a VPN or an HTTPS reverse proxy.

## Security and privacy

- Desktop listeners bind to loopback only.
- Passwords use bcrypt; session and API secrets are generated.
- Five failed login attempts trigger the upstream ten-minute lockout.
- Secret inputs are concealed by default; reveal controls do not transmit them.
- Service updaters accept only official release feeds, validate archive
  boundaries before replacement, and cryptographically verify Tor releases.
- Stacks necessarily contacts Anna's Archive/mirrors and, during installation,
  GitHub. A configured proxy changes downloader traffic as described in Settings.

## Credits, license, and notices

- Original project and primary authors:
  [zelestcarlyone/stacks](https://github.com/zelestcarlyone/stacks)
- FlareSolverr: [FlareSolverr/FlareSolverr](https://github.com/FlareSolverr/FlareSolverr)
- Tor Expert Bundle: [Tor Project](https://www.torproject.org/)
- Optional Cloudflare WARP: [Cloudflare](https://one.one.one.one/)
- Interface icon font: Remix Icon
- Windows shell: pywebview and Microsoft Edge WebView2

Stacks remains under the upstream [MIT License](LICENSE). Dependency and bundled
component notices are collected in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
Names and trademarks belong to their respective owners.
