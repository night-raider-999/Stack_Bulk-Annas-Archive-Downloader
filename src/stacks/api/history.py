import logging
import os
from pathlib import Path
import re

from flask import (
    current_app,
    jsonify,
    request,
)

from . import api_bp
from stacks.security.auth import (
    require_auth_with_permissions,
)

logger = logging.getLogger("api")
MAX_BULK_CHUNK = 1000


def get_queue_ops():
    """Get the queue operations instance for multi-process mode."""
    from stacks.coordinator.queue_ops import QueueOperations
    return QueueOperations()


def _history_item(md5):
    if current_app.stacks_multiprocess:
        item = get_queue_ops().get_download_by_md5(md5)
        if item and (item.get('status') in ('completed', 'failed') or item.get('exact_requested')):
            return item
        return None
    return current_app.stacks_queue.get_history_item(md5)


def _validated_download_file(item):
    filepath = item.get('filepath') if item else None
    if not filepath:
        return None, (jsonify({'success': False, 'error': 'This entry has no downloaded file.'}), 404)

    candidate = Path(filepath).expanduser().resolve()
    configured = current_app.stacks_config.get('downloads', 'output_folder')
    root = Path(configured or os.environ.get('STACKS_DOWNLOAD_PATH', candidate.parent)).expanduser().resolve()
    if candidate != root and root not in candidate.parents:
        logger.warning("Rejected history file outside download root: %s", candidate)
        return None, (jsonify({'success': False, 'error': 'The recorded file is outside the download folder.'}), 403)
    if not candidate.is_file():
        return None, (jsonify({'success': False, 'error': 'The downloaded file is no longer at this location.'}), 404)
    return candidate, None


def _desktop_action(attribute, path):
    provider = getattr(current_app, attribute, None)
    if provider is None:
        return jsonify({'success': False, 'error': 'This action is only available in the Windows app.'}), 503
    try:
        provider(str(path))
        return jsonify({'success': True})
    except Exception as exc:
        logger.exception("Desktop file action failed")
        return jsonify({'success': False, 'error': str(exc)}), 500


@api_bp.route('/api/history/clear', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_history_clear():
    """Clear entire history"""
    if current_app.stacks_multiprocess:
        # Multi-process mode: use queue_ops
        ops = get_queue_ops()
        count = ops.clear_history()
    else:
        # Debug mode: use old queue
        q = current_app.stacks_queue
        count = q.clear_history()

    return jsonify({
        'success': True,
        'message': f'Cleared {count} item(s) from history'
    })


@api_bp.route('/api/history/retry', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_history_retry():
    """Retry a failed download"""
    data = request.json
    md5 = data.get('md5')

    if not md5:
        return jsonify({'success': False, 'error': 'MD5 required'}), 400

    if current_app.stacks_multiprocess:
        # Multi-process mode: use queue_ops
        ops = get_queue_ops()
        success, message = ops.retry_failed(md5)
    else:
        # Debug mode: use old queue
        q = current_app.stacks_queue
        success, message = q.retry_failed(md5)

    return jsonify({
        'success': success,
        'message': message
    })


@api_bp.route('/api/history/exact-match', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_history_exact_match():
    """Request an optional strict replacement for a tolerated direct-mirror file."""
    md5 = (request.json or {}).get('md5')
    if not md5:
        return jsonify({'success': False, 'error': 'MD5 required'}), 400
    if not current_app.stacks_multiprocess:
        return jsonify({'success': False, 'error': 'Exact replacement requires the desktop worker service.'}), 503
    success, message = get_queue_ops().request_exact_match(md5)
    return jsonify({'success': success, 'message': message}), (200 if success else 409)


@api_bp.route('/api/history/file/open', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_history_file_open():
    md5 = (request.json or {}).get('md5')
    item = _history_item(md5)
    if item is None:
        return jsonify({'success': False, 'error': 'History item not found.'}), 404
    path, error = _validated_download_file(item)
    return error or _desktop_action('stacks_desktop_open_file', path)


@api_bp.route('/api/history/file/reveal', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_history_file_reveal():
    md5 = (request.json or {}).get('md5')
    item = _history_item(md5)
    if item is None:
        return jsonify({'success': False, 'error': 'History item not found.'}), 404
    path, error = _validated_download_file(item)
    return error or _desktop_action('stacks_desktop_reveal_file', path)


@api_bp.route('/api/history/delete', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_history_delete():
    data = request.json or {}
    md5 = data.get('md5')
    item = _history_item(md5)
    if item is None:
        return jsonify({'success': False, 'error': 'History item not found.'}), 404

    if bool(data.get('delete_file')):
        path, error = _validated_download_file(item)
        if error:
            return error
        provider = getattr(current_app, 'stacks_desktop_delete_file', None)
        try:
            if provider:
                provider(str(path))
            else:
                path.unlink()
        except Exception as exc:
            logger.exception("Failed to delete downloaded file")
            return jsonify({'success': False, 'error': f'Could not delete the file: {exc}'}), 500

    if current_app.stacks_multiprocess:
        removed = get_queue_ops().delete_history_item(md5)
    else:
        removed = current_app.stacks_queue.delete_history_item(md5)
    if not removed:
        return jsonify({'success': False, 'error': 'History item could not be removed.'}), 409
    return jsonify({'success': True, 'file_deleted': bool(data.get('delete_file'))})


@api_bp.route('/api/history/delete-bulk', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_history_delete_bulk():
    data = request.json or {}
    md5s = data.get('md5s')
    if not isinstance(md5s, list) or not md5s or len(md5s) > MAX_BULK_CHUNK:
        return jsonify({'success': False, 'error': f'Provide 1 to {MAX_BULK_CHUNK} history items.'}), 400
    if any(not isinstance(md5, str) or not re.fullmatch(r'[0-9a-fA-F]{32}', md5) for md5 in md5s):
        return jsonify({'success': False, 'error': 'Invalid history selection.'}), 400

    removable = []
    failed = []
    deleted_files = 0
    for md5 in dict.fromkeys(value.lower() for value in md5s):
        item = _history_item(md5)
        if item is None:
            continue
        if data.get('delete_files') and item.get('filepath') and Path(item['filepath']).is_file():
            path, error = _validated_download_file(item)
            if error:
                failed.append(md5)
                continue
            try:
                provider = getattr(current_app, 'stacks_desktop_delete_file', None)
                provider(str(path)) if provider else path.unlink()
                deleted_files += 1
            except Exception:
                logger.exception("Failed to delete downloaded file for %s", md5)
                failed.append(md5)
                continue
        removable.append(md5)

    if current_app.stacks_multiprocess:
        removed = get_queue_ops().delete_history_items(removable)
    else:
        removed = sum(bool(current_app.stacks_queue.delete_history_item(md5)) for md5 in removable)
    return jsonify({
        'success': True,
        'removed': removed,
        'files_deleted': deleted_files,
        'failed': failed,
    })
