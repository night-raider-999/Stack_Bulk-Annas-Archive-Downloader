# Changelog

## [1.9.5]

- Replaced the bulky full-width selected-row block with one quiet, borderless,
  inset rounded surface across both Queue and History.
- Added a same-work LibGen fallback for records whose exact MD5 is absent from
  LibGen: checksum-valid ISBN matching, same-format preference, live-domain
  discovery, and layout-tolerant result parsing remain behind exact routes.
- The Windows installer now carries Microsoft's signed Evergreen WebView2
  bootstrapper and installs the shared current runtime only when it is missing,
  completing clean-PC setup from the single Stacks installer.

## [1.9.4]

- Moved anonymous Z-Library pages behind concrete Anna partner routes after the
  live failing record showed a correctly rendered Z-Library quota/login page
  being rejected as non-book before a healthy Anna signed file.
- Fresh retries now rescrape route classifications so records interrupted on an
  older build cannot preserve obsolete synthetic-LibGen priority.

## [1.9.3]

- Corrected fallback ordering after live installed-app verification: synthesized
  LibGen routes now run through Tor only, after normal Anna partner routes and
  before Anna waitlist/torrent preservation. A LibGen record absent from Anna
  can still succeed without delaying an already healthy Anna download.

## [1.9.2]

- Fixed concurrent protected downloads incorrectly sharing one global WebView2
  lock. Challenges are now isolated per route and host, with bounded queuing
  for the rare same-host collision.
- Fixed one failed Anna partner page cooling down every numbered partner page,
  including independent Tor attempts. Cooldowns now identify the exact URL and
  network route.
- LibGen `ads.php?md5=` fallbacks are now synthesized from the validated live
  domain directory for every valid MD5, even when Anna lists no LibGen mirror.
- Existing-browser jobs now return a concrete signed URL for resumable Anna and
  LibGen downloads, while session-bound Z-Library transfers remain inside the
  trusted browser. Incompatible helpers are backed off instead of opening a tab
  for every mirror.
- Silent persistent WebView2 is now the default; existing Chrome is an optional
  stronger-access toggle.

## [1.9.1]

- Added an optional **Use my existing browser session** setting. Protected
  routes may open a background Chrome tab, restore the user's previous window,
  and return only the resolved page or completed file through a loopback,
  one-time job token. Browser cookies and profile data are never exported.
- Made the toggle-off route independently persistent: off-screen WebView2 now
  retains trust per hostname while isolating direct and Tor identities.
- Fixed Anna's real pages being falsely classified as DDoS challenges because
  their normal JavaScript contains a `DDOS-GUARD caching` comment. A live
  partner page now resolves to its signed binary route through silent WebView2.
- Added validated daily discovery and last-known-good caching for the current
  LibGen domain directory. Every discovered LibGen host receives an independent
  MD5 route and uses the same signed-link semantic adapter and adaptive health.
- Added Tor's loopback-only HTTP tunnel for WebView2 so onion hostnames are
  resolved inside Tor instead of by Windows DNS.
- Kept Z-Library's `/dl/` navigation in the exact persistent browser session,
  and explicitly rejects anonymous daily-limit/login pages as non-files.

## [1.9.0]

- Added an ownership-aware Services settings page for FlareSolverr, aria2c,
  Tor, WebView2, and optional Cloudflare WARP, with daily automatic checks,
  manual per-service updates, Update all, progress, and error state.
- Added a signed, isolated Tor Expert Bundle route using an app-only SOCKS
  port. Direct mirrors are tried before Tor/onion equivalents, native browser
  sessions and optional WARP, with aria2 preservation kept as the final route.
- Added silent WebView2 challenge sessions for protected mirror pages and
  support for both HTTP 403 and 503 challenge responses.
- Added a proxy-isolated, off-screen WebView2 session for Tor and onion pages.
  It waits for the session-bound download control instead of accepting a
  partially rendered challenge page, without changing Windows proxy settings.
- Updated direct-mirror discovery for current Z-Library domain families and
  relative session download routes. IPFS index pages are now followed and all
  gateways they publish are discovered dynamically, health-raced, and ordered
  with the fastest responsive file route first. Optional index expansion is
  tightly bounded so a protected list cannot exhaust the scraper heartbeat and
  restart a bulk item.
- Kept protected Z-Library file transfers in the exact browser session that
  solved the page, preventing reproducible 503 responses caused by replaying
  the URL and cookies in a separate HTTP client. The completed browser file is
  still validated, named, and published by the normal download pipeline.
- Added an authenticated, app-local Tor control channel. Failed Tor routes can
  request up to two clean circuits with Tor's rate limit respected; independent
  verification observed the clearnet exit change between requests.
- Added a Libgen-specific signed-route adapter. It ignores MD5-bearing language
  navigation and selects `get.php` only when both the requested MD5 and a signed
  key are present. A fresh Tor exit converted the downstream CDN response from
  503 to an exact-MD5 EPUB in live testing.
- Added persistent adaptive route health. Only validated file outcomes update
  the score; successful routes and their average completion time are promoted,
  consecutive failures are demoted, and unseen routes remain eligible so a new
  or repaired mirror can recover automatically.
- Added conflict-safe WARP detection, optional official installation, in-app
  connection control, preservation of external installations, and owned-only
  uninstall behavior.
- Added content-aware book extension assignment. Titles ending in labels such
  as `(epub)` no longer become malformed extensions, and ambiguous downloads
  are renamed from their PDF, EPUB/ZIP, DjVu, MOBI, FB2, CBR, or CBZ signature.
- Refined every Settings page with a responsive horizontal toolbar, compact
  custom selectors, and a full-width Proxy layout with consistent spacing.
- Added speed-first direct-mirror handling: plausible book files may be kept
  despite a different MD5, while HTML, challenge, and gateway responses remain
  blocked. History can request an exact replacement without discarding the
  usable copy first.

## [1.8.0]

### Slow-mode resilience
- Embedded an official aria2 fallback in the app while retaining install-time latest-release updates.
- Preserved managed helpers by default across uninstall/reinstall and added an explicit helper-removal option.
- Made FlareSolverr startup and helper-update outages non-fatal to independent direct and preservation routes.
- Added content-addressed replica routes when metadata exposes them, exact MD5 validation, preservation retries, and actionable aria2 logs.
- Added a setup mutex so repeated installer double-clicks cannot start competing installations.
- Added graceful running-app upgrades, including mutex-release waiting and
  managed-path-only helper shutdown before replacement.
- Protected keep-helper uninstalls from legacy uninstall-log entries by moving
  managed helpers out of the deletion path and restoring them transactionally.
- Moved download-worker heartbeats to an independent background loop so long
  FlareSolverr, IPFS, and torrent calls cannot be falsely reclaimed or duplicated.
- Moved active-download cancellation to an independent command monitor so it is
  responsive even when a mirror has not entered its progress callback yet.
- Replaced sparse-file-size torrent progress with aria2's authenticated loopback
  byte counts and added bounded no-progress detection for connected-but-stalled peers.

### Queue and History
- Added stable multi-select, Select all/Clear selection, and bulk removal controls without row movement.
- Extended the History removal confirmation to selected groups and optional Recycle Bin deletion.
- Restyled Browser helper and download-method icons as aligned monochrome glyphs.

## [1.7.0]

### Non-fast download reliability
- Fixed the production worker incorrectly collapsing multiple same-domain partner URLs into one attempt.
- Restored all ten slow-partner choices, keeping no-waitlist routes first.
- Added a managed, install-time-current aria2 helper and an exact-file preservation-torrent fallback.
- Added mandatory MD5 verification before a preservation download enters History.
- Added a browser-challenge cooldown so one failing DDoS-Guard solve is not repeated for every same-domain URL.

### Interface
- Aligned Browser helper and GitHub icons to one sidebar icon grid.
- Moved the History method/speed icon beside the status icon and gave it a stable compact container.

## [1.3.0]

### Features
- Changed annas-archive*.gl* to be the new main site, added *.vg*, *.pk*, *.gd* as backup domains.
- Added a new way of finding mirrors which updates itself with links from Wikipedia, thank you @DeanRickles for implementation suggestion!
- Added proxy support

### Architecture
- Rewrote the entire queue-system from scratch. Now the system is divided into a bunch of workers, one gathering metadata, one managing the queue, one managing the downloads. This is a start of trying to make multiple downloads work at the same time from different mirrors.

### Bugfixes
- Added temp folder for pex to make startup a wee bit faster and surpress warning messages

## [1.2.1]

### Bugfixes
- Fixed a bug where Fast Download API keys always tested against annasarchive.org, making it fail
- Fixed bug where only .org addresses were filtered for downloads, rather than all the mirror domains
- Fixed bug where the UI pointed to the old .org domain, hard-set it to .li

### Architecture
- Cleaned out old remnants of constants past
- Upgraded from python:3.14.2 to python:3.14.3
- Added linux/arm64 as a build target to allow the image to work on ARM devices (Raspberry Pi, etc)

## [1.2.0]

### Features
- Added robust domain fallback system for Anna's Archive with automatic rotation across multiple domains:
  - Supports 5 fallback domains: *annas-archive.org*, *annas-archive.li*, *annas-archive.se*, *annas-archive.pm*, and *annas-archive.in*
  - Remembers which domain worked last and uses it by default
  - Automatically rotates to next domain when current one is down
  - Tampermonkey script now works on all fallback domains

### Bugfixes
- Fixed bug in how cached Cookies were cashed without proper domain, making them not reused properly
- Fixed bug for FireFox where re-adding a download doesn't work. (Fix provided by @cclambie)

## [1.1.2]

### Features
- Added the ability to download to specific subfolders
- Added secondary API key with restrictive access

### Architecture
- Refactored SCSS to be SASS 2.0 compliant
- Made production use Gunicorn instead of Flask
- Switched from Distroless to Alpine for image
- Upgraded from Python 3.11 to Python 3.14.2

### Documentation
- Updated API documentation with new API endpoints
- Added `FUNDING.yml` for `.github` so that you can give me a coin or two if you like the project!

### Minor changes
- Keys are not generated by default
- Internally renamed 32_BIT_KEY to SECRET_KEY and upgraded it to a 192bit key for mathematical neatness

## [1.1.1]

### Features
- Added new title extraction method as fall back or optionally as main method if set in config
- Added a pause button to stop the processing of the download queue
- Added a pause button to stop a download and move it back to the queue
- Added a remove button to cancel an ongoing download
- Added the option to set a different `/incomplete`-folder through config, complete with migration and safety features (suggested by alisonjoe)

### Minor enhancements
- Added current download speed to the downloader
- Adjusted layout a bit on the downloader to accomodate the current download speed
- Minor layout adjustments
- History has filenames as links back to the Anna's Archive page for each download
- Restructured settings page
- Added ability to add MD5 as suffix/prefix to filenames
- Added more icons where suitable

### Bug fixes

- Makes passwords actually save as they should when changing them through config

## [1.1.0]

### Features

- Added a bar for adding downloads manually
- Added the ability to disable authentification
- Log console added to front-end
- Made shutdowns more graceful
- Refectored the downloader completely:
  - Added ability to use Flaresolverr and warm cookies for downloader
  - Per-domain cookie caching system - each mirror gets its own cookie file for reuse
  - Updated the download logic to better catch download links
  - Downloads are randomized to spread load across multiple servers
  - Downloader identifies files files that are unreasonably small and tries next server
  - Added a more secure way of finding the correct file name
  - More information on the status page about what's happening with a download
  - Added MD5 checksum verification for all downloads
  - Real-time status updates showing mirror progress and download stages
- Removed alerts and replaced them with a new toast system
- Stacks Extension Updated
  - Added ability to make sure it is the latest version compared to the server
  - Updated layout to better mimic the Stacks Frontend
- Added in Flaresolverr to the installation example

### Minor enhancements

- Added cashe busting to script and css

### Architecture

- Config file now works through a self-regenerating schema that validates the config on load and fixes errors on the fly
- Broke out everything into modules
- Switched from CSS to SCSS for maintainability

### Bug fixes

- The way file names are grabbed are now more robust and we should have no files named "Anna's Archive" or "Unknown" anymore.

## [1.0.2] - 2025-11-18

### Hotfix

- Fixed issue where slow downloads sometimes would return bin-files instead of the actual downloads

## [1.0.1] - 2025-11-18

### Hotfix

- Fixed issue where some scraped mirrors would be relative instead of absolute, making downloads fail

## [1.0.0] - 2025-11-19

- Initial stable release
