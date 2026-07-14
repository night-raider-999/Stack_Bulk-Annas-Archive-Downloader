import logging
from pathlib import Path
from flask import jsonify, current_app, request
from stacks.utils.logutils import LOG_BUFFER, get_recent_logs

from . import api_bp
from stacks.security.auth import require_auth_with_permissions

logger = logging.getLogger("api")


def get_queue_ops():
    """Get the queue operations instance for multi-process mode."""
    from stacks.coordinator.queue_ops import QueueOperations
    return QueueOperations()


@api_bp.get("/api/health")
def health():
    return {"status": "ok"}


@api_bp.get("/api/version")
def api_version():
    """Get current version and tampermonkey script version"""
    from stacks.constants import VERSION, TAMPER_VERSION

    return jsonify({
        "version": VERSION,
        "tamper_version": TAMPER_VERSION
    })


@api_bp.get("/api/services/status")
def api_services_status():
    """Return managed desktop service state without requiring sign-in."""
    manager = getattr(current_app, 'stacks_external_services', None)
    if manager:
        return jsonify({
            'services': manager.status(),
            'auto_update': bool(current_app.stacks_config.get('services', 'auto_update', default=True)),
        })
    provider = getattr(current_app, 'stacks_desktop_service_status', None)
    default = {
        'bundled': False,
        'managed': False,
        'running': False,
        'version': None,
    }
    return jsonify({'flaresolverr': provider() if provider else default})


@api_bp.post("/api/services/update")
@require_auth_with_permissions(allow_downloader=False)
def api_service_update():
    manager = getattr(current_app, 'stacks_external_services', None)
    if not manager:
        return jsonify({'success': False, 'error': 'Service management is available only in the Windows app.'}), 503
    name = str((request.json or {}).get('name') or '').lower()
    try:
        result = manager.update_all() if name == 'all' else manager.update(name)
        return jsonify({'success': True, **result})
    except Exception as exc:
        logger.exception("Service update could not start")
        return jsonify({'success': False, 'error': str(exc)}), 400


@api_bp.post("/api/services/warp/install")
@require_auth_with_permissions(allow_downloader=False)
def api_warp_install():
    manager = getattr(current_app, 'stacks_external_services', None)
    if not manager:
        return jsonify({'success': False, 'error': 'WARP management is available only in the Windows app.'}), 503
    try:
        return jsonify({'success': True, **manager.install_warp()})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@api_bp.post("/api/services/warp/toggle")
@require_auth_with_permissions(allow_downloader=False)
def api_warp_toggle():
    manager = getattr(current_app, 'stacks_external_services', None)
    if not manager:
        return jsonify({'success': False, 'error': 'WARP management is available only in the Windows app.'}), 503
    try:
        state = manager.set_warp(bool((request.json or {}).get('enabled')))
        return jsonify({'success': True, 'service': state})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@api_bp.post("/api/browser-session/solve")
def api_browser_session_solve():
    """Loopback-only bridge used by download workers for silent WebView2 sessions."""
    if request.remote_addr not in ('127.0.0.1', '::1'):
        return jsonify({'success': False, 'error': 'Browser sessions are local only.'}), 403
    broker = getattr(current_app, 'stacks_browser_session', None)
    if not broker:
        return jsonify({'success': False, 'error': 'Browser sessions are available only in the Windows app.'}), 503
    payload = request.json or {}
    try:
        return jsonify(broker.solve(
            str(payload.get('url') or ''),
            int(payload.get('timeout') or 45),
            str(payload.get('proxy_url') or '') or None,
        ))
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@api_bp.post("/api/browser-helper/solve")
def api_trusted_browser_solve():
    """Ask the installed browser helper to use the user's trusted session."""
    if request.remote_addr not in ('127.0.0.1', '::1'):
        return jsonify({'success': False, 'error': 'Browser helper jobs are local only.'}), 403
    broker = getattr(current_app, 'stacks_trusted_browser', None)
    if not broker:
        return jsonify({'success': False, 'error': 'The trusted browser helper is unavailable.'}), 503
    payload = request.json or {}
    try:
        return jsonify(broker.solve(str(payload.get('url') or ''), int(payload.get('timeout') or 75)))
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@api_bp.post("/api/browser-helper/job/<token>/claim")
def api_trusted_browser_claim(token):
    if request.remote_addr not in ('127.0.0.1', '::1'):
        return jsonify({'success': False}), 403
    broker = getattr(current_app, 'stacks_trusted_browser', None)
    job = broker.claim(token) if broker else None
    return (jsonify({'success': True, **job}), 200) if job else (jsonify({'success': False}), 404)


@api_bp.post("/api/browser-helper/job/<token>/complete")
def api_trusted_browser_complete(token):
    if request.remote_addr not in ('127.0.0.1', '::1'):
        return jsonify({'success': False}), 403
    broker = getattr(current_app, 'stacks_trusted_browser', None)
    completed = bool(broker and broker.complete(token, request.json or {}))
    return (jsonify({'success': True}), 200) if completed else (jsonify({'success': False}), 404)


@api_bp.get("/api/browser-helper/status")
@require_auth_with_permissions(allow_downloader=False)
def api_trusted_browser_status():
    broker = getattr(current_app, 'stacks_trusted_browser', None)
    return jsonify(broker.status() if broker else {'available': False, 'active': 0, 'claimed': 0})


@api_bp.post("/api/services/tor/ensure")
def api_tor_ensure():
    if request.remote_addr not in ('127.0.0.1', '::1'):
        return jsonify({'success': False, 'error': 'Tor routing is local only.'}), 403
    manager = getattr(current_app, 'stacks_external_services', None)
    if not manager:
        return jsonify({'success': False, 'error': 'Tor routing is available only in the Windows app.'}), 503
    try:
        return jsonify({'success': True, **manager.ensure_tor()})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 503


@api_bp.post("/api/services/tor/new-identity")
def api_tor_new_identity():
    if request.remote_addr not in ('127.0.0.1', '::1'):
        return jsonify({'success': False, 'error': 'Tor routing is local only.'}), 403
    manager = getattr(current_app, 'stacks_external_services', None)
    if not manager:
        return jsonify({'success': False, 'error': 'Tor routing is available only in the Windows app.'}), 503
    try:
        return jsonify({'success': True, **manager.refresh_tor()})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 503


@api_bp.get("/api/logs")
@require_auth_with_permissions(allow_downloader=False)
def get_logfile():
    """Return recent console logs"""
    return jsonify({"lines": get_recent_logs()})


@api_bp.get("/api/status")
@require_auth_with_permissions(allow_downloader=False)
def api_status():
    """Get current status"""
    if current_app.stacks_multiprocess:
        # Multi-process mode: use queue_ops
        ops = get_queue_ops()
        try:
            queue_limit = max(1, min(int(request.args.get('queue_limit', 200)), 1000))
        except (TypeError, ValueError):
            queue_limit = 200
        db_status = ops.get_status(history_limit=100, queue_limit=queue_limit)

        # Transform for API compatibility with frontend
        active = db_status.get('active', [])
        queued = db_status.get('queued', [])

        for item in active:
            # Use real progress from DB; fall back to zeros if not yet reported
            if not isinstance(item.get('progress'), dict):
                item['progress'] = {
                    'percent': 0,
                    'downloaded': 0,
                    'total_size': 0,
                    'speed': 0
                }
            # Use filename as display name
            if not item.get('filename'):
                item['filename'] = item.get('title') or item.get('md5', 'Unknown')
            # Add status message from assigned_mirror if available
            if not item.get('status_message') and item.get('assigned_mirror'):
                try:
                    import json
                    mirror = item['assigned_mirror']
                    if isinstance(mirror, str):
                        mirror = json.loads(mirror)
                    item['status_message'] = f"Downloading from {mirror.get('domain', 'mirror')}..."
                except (json.JSONDecodeError, TypeError):
                    item['status_message'] = 'Downloading...'

        # Use first active download as 'current' for backwards compatibility
        current = active[0] if active else None

        # Build response in format frontend expects
        history = db_status.get('history', [])
        for item in history:
            filepath = item.get('filepath')
            item['file_exists'] = bool(filepath and Path(filepath).is_file())

        status = {
            'current': current,
            'current_downloads': active,
            'queue': queued,  # Frontend expects 'queue', not 'queued'
            'queue_size': db_status.get('queue_size', len(queued)),
            'recent_history': history[:100],
            'fast_download': {
                'available': False,
                'downloads_left': None,
                'downloads_per_day': None
            },
            'paused': db_status.get('paused', False),
            'workers': db_status.get('workers', []),
            'busy_mirrors': db_status.get('busy_mirrors', [])
        }

    else:
        # Debug mode: use old queue/worker
        q = current_app.stacks_queue
        w = current_app.stacks_worker

        status = q.get_status()

        for item in status.get('recent_history', []):
            filepath = item.get('filepath')
            item['file_exists'] = bool(filepath and Path(filepath).is_file())

        w.refresh_fast_download_info_if_stale()
        status["fast_download"] = w.get_fast_download_info()
        status["paused"] = w.paused

        # Add empty multi-process fields for API consistency
        status['current_downloads'] = [status['current']] if status.get('current') else []
        status['workers'] = []
        status['busy_mirrors'] = []

    return jsonify(status)
