"""Persistent, content-validated mirror performance telemetry."""

from datetime import datetime
from urllib.parse import urlparse

from stacks.coordinator.database import get_connection


def route_key(mirror):
    parsed = urlparse(mirror.get("url", ""))
    host = (parsed.hostname or mirror.get("domain") or "unknown").lower()
    route_type = mirror.get("type", "external_mirror")
    if "/ipfs/" in parsed.path.lower():
        family = "ipfs"
    elif parsed.path.lower().endswith(".torrent") or route_type == "preservation_torrent":
        family = "torrent"
    elif parsed.path.lower().endswith(("/ads.php", "/get.php")):
        family = "signed_get"
    elif "/md5/" in parsed.path.lower():
        family = "md5_page"
    else:
        family = parsed.path.strip("/").split("/", 1)[0] or "root"
    return f"{route_type}|{host}|{family}"


def health_ranks(mirrors):
    keys = {route_key(item) for item in mirrors}
    if not keys:
        return {}
    placeholders = ",".join("?" for _ in keys)
    conn = get_connection()
    try:
        rows = conn.execute(
            f"SELECT * FROM mirror_health WHERE route_key IN ({placeholders})", tuple(keys)
        ).fetchall()
    finally:
        conn.close()
    ranks = {}
    for row in rows:
        successes = int(row["successes"] or 0)
        failures = int(row["failures"] or 0)
        consecutive = int(row["consecutive_failures"] or 0)
        total = successes + failures
        success_rate = successes / total if total else 0
        latency = float(row["average_latency"] or 9999)
        # Proven healthy routes lead; repeatedly failing routes trail unseen
        # adapters, allowing the app to recover automatically when providers change.
        if successes and not consecutive:
            rank = (0, -success_rate, latency)
        elif successes:
            rank = (1, consecutive, -success_rate, latency)
        else:
            rank = (3, consecutive or failures, latency)
        ranks[row["route_key"]] = rank
    return ranks


def record_result(mirror, success, latency):
    key = route_key(mirror)
    now = datetime.utcnow().isoformat()
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO mirror_health (
                route_key, successes, failures, consecutive_failures,
                average_latency, last_success, last_failure
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(route_key) DO UPDATE SET
                successes = successes + excluded.successes,
                failures = failures + excluded.failures,
                consecutive_failures = CASE
                    WHEN excluded.successes = 1 THEN 0
                    ELSE consecutive_failures + 1
                END,
                average_latency = CASE
                    WHEN average_latency IS NULL THEN excluded.average_latency
                    ELSE (average_latency * 0.7) + (excluded.average_latency * 0.3)
                END,
                last_success = COALESCE(excluded.last_success, last_success),
                last_failure = COALESCE(excluded.last_failure, last_failure)
        """, (
            key, 1 if success else 0, 0 if success else 1, 0 if success else 1,
            max(0.0, float(latency)), now if success else None, None if success else now,
        ))
        conn.commit()
    finally:
        conn.close()
