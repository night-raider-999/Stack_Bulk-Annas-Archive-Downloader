import logging

from flask import (
    current_app,
    jsonify,
    request,
)

from . import api_bp
from stacks.utils.md5utils import extract_md5
from stacks.security.auth import (
    require_auth,
    require_auth_with_permissions,
)

logger = logging.getLogger("api")
MAX_BULK_CHUNK = 1000


def get_queue_ops():
    """Get the queue operations instance for multi-process mode."""
    from stacks.coordinator.queue_ops import QueueOperations
    return QueueOperations()


@api_bp.route('/api/queue/remove', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_queue_remove():
    """Remove item from queue"""
    data = request.json
    md5 = data.get('md5')

    if not md5:
        return jsonify({'success': False, 'error': 'MD5 required'}), 400

    if current_app.stacks_multiprocess:
        # Multi-process mode: use queue_ops
        ops = get_queue_ops()
        removed = ops.remove_download(md5)
    else:
        # Debug mode: use old queue
        q = current_app.stacks_queue
        removed = q.remove_from_queue(md5)

    return jsonify({
        'success': removed,
        'message': 'Removed from queue' if removed else 'Not found in queue'
    })


@api_bp.route('/api/queue/remove-bulk', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_queue_remove_bulk():
    data = request.json or {}
    values = data.get('md5s')
    if not isinstance(values, list) or len(values) > MAX_BULK_CHUNK:
        return jsonify({'success': False, 'error': f'Provide up to {MAX_BULK_CHUNK} MD5s.'}), 400
    md5s = []
    for value in values:
        md5 = extract_md5(value) if isinstance(value, str) else None
        if not md5 or md5 != value.lower():
            return jsonify({'success': False, 'error': 'Every item must be an exact MD5.'}), 400
        md5s.append(md5)
    if current_app.stacks_multiprocess:
        ops = get_queue_ops()
        removed = ops.remove_downloads_bulk(md5s)
        removed += sum(ops.command_active_download(md5, 'cancel_remove') for md5 in md5s)
    else:
        removed = sum(bool(current_app.stacks_queue.remove_from_queue(md5)) for md5 in md5s)
    return jsonify({'success': True, 'removed': removed})


@api_bp.route('/api/queue/clear', methods=['POST'])
@require_auth_with_permissions(allow_downloader=False)
def api_queue_clear():
    """Clear entire queue"""
    if current_app.stacks_multiprocess:
        # Multi-process mode: use queue_ops
        ops = get_queue_ops()
        count = ops.clear_queue()
    else:
        # Debug mode: use old queue
        q = current_app.stacks_queue
        count = q.clear_queue()

    return jsonify({
        'success': True,
        'message': f'Cleared {count} item(s) from queue'
    })


@api_bp.route('/api/queue/add', methods=['POST'])
@require_auth_with_permissions(allow_downloader=True)
def api_queue_add():
    """Add item to queue"""
    data = request.json
    md5 = data.get('md5')
    subfolder = data.get('subfolder')

    if not md5:
        return jsonify({'success': False, 'error': 'MD5 required'}), 400

    # Validate MD5
    extracted_md5 = extract_md5(md5)

    if not extracted_md5:
        return jsonify({'success': False, 'error': 'Invalid MD5 format'}), 400

    # Validate subfolder if provided
    validated_subfolder = None
    if subfolder:
        config = current_app.stacks_config
        allowed_subdirs = config.get('downloads', 'subdirectories', default=None)

        # If subfolder is provided but not in allowed list, ignore it (revert to default)
        if allowed_subdirs and isinstance(allowed_subdirs, list) and subfolder in allowed_subdirs:
            validated_subfolder = subfolder
        elif subfolder:
            logger.warning(f"Subfolder '{subfolder}' not in allowed list, reverting to default")

    # Add to queue
    if current_app.stacks_multiprocess:
        # Multi-process mode: use queue_ops
        ops = get_queue_ops()
        success, message = ops.add_download(
            extracted_md5,
            source=data.get('source'),
            subfolder=validated_subfolder
        )
    else:
        # Debug mode: use old queue
        q = current_app.stacks_queue
        success, message = q.add(
            extracted_md5,
            source=data.get('source'),
            subfolder=validated_subfolder
        )

    return jsonify({
        'success': success,
        'message': message,
        'md5': extracted_md5,
        'subfolder': validated_subfolder
    })


@api_bp.route('/api/queue/bulk', methods=['POST'])
@require_auth_with_permissions(allow_downloader=True)
def api_queue_bulk():
    """Add up to one transport chunk of MD5s or Anna's Archive URLs."""
    data = request.json or {}
    values = data.get('items')
    if not isinstance(values, list):
        return jsonify({'success': False, 'error': 'items must be a list'}), 400
    if len(values) > MAX_BULK_CHUNK:
        return jsonify({
            'success': False,
            'error': f'Use chunks of {MAX_BULK_CHUNK} items or fewer'
        }), 413

    validated_subfolder = None
    subfolder = data.get('subfolder')
    if subfolder:
        allowed = current_app.stacks_config.get(
            'downloads', 'subdirectories', default=None
        )
        if allowed and isinstance(allowed, list) and subfolder in allowed:
            validated_subfolder = subfolder

    normalized = []
    invalid = 0
    for value in values:
        md5 = extract_md5(value) if isinstance(value, str) else None
        if md5:
            normalized.append({
                'md5': md5,
                'source': data.get('source'),
                'subfolder': validated_subfolder,
            })
        else:
            invalid += 1

    if current_app.stacks_multiprocess:
        result = get_queue_ops().add_downloads_bulk(normalized)
        added = result['added']
        duplicates = result['duplicates']
    else:
        added = 0
        duplicates = 0
        q = current_app.stacks_queue
        for item in normalized:
            success, _ = q.add(
                item['md5'],
                source=item['source'],
                subfolder=item['subfolder'],
            )
            if success:
                added += 1
            else:
                duplicates += 1

    return jsonify({
        'success': True,
        'processed': len(values),
        'added': added,
        'duplicates': duplicates,
        'invalid': invalid,
    })


@api_bp.route('/api/queue/pause', methods=['POST'])
@require_auth
def api_queue_pause():
    """Pause or resume the download worker"""
    if current_app.stacks_multiprocess:
        ops = get_queue_ops()
        currently_paused = ops.is_paused()
        ops.set_paused(not currently_paused)
        new_paused = not currently_paused
        return jsonify({
            'success': True,
            'paused': new_paused,
            'message': 'Download worker paused' if new_paused else 'Download worker resumed'
        })

    worker = current_app.stacks_worker

    # Toggle pause state
    if worker.paused:
        worker.resume()
        return jsonify({
            'success': True,
            'paused': False,
            'message': 'Download worker resumed'
        })
    else:
        worker.pause()
        return jsonify({
            'success': True,
            'paused': True,
            'message': 'Download worker paused'
        })


@api_bp.route('/api/queue/current/cancel', methods=['POST'])
@require_auth
def api_current_cancel():
    """Cancel and requeue current download"""
    if current_app.stacks_multiprocess:
        ops = get_queue_ops()
        md5 = (request.get_json(silent=True) or {}).get('md5')
        count = ops.command_active_download(md5, 'cancel_requeue') if md5 else ops.command_active_downloads('cancel_requeue')
        if count > 0:
            return jsonify({
                'success': True,
                'message': 'Download cancelled and added back to queue'
            })
        else:
            return jsonify({
                'success': False,
                'message': 'No download in progress'
            })

    worker = current_app.stacks_worker

    if worker.cancel_and_requeue_current():
        return jsonify({
            'success': True,
            'message': 'Download paused and added back to queue'
        })
    else:
        return jsonify({
            'success': False,
            'message': 'No download in progress'
        })


@api_bp.route('/api/queue/current/remove', methods=['POST'])
@require_auth
def api_current_remove():
    """Cancel and remove current download"""
    if current_app.stacks_multiprocess:
        ops = get_queue_ops()
        md5 = (request.get_json(silent=True) or {}).get('md5')
        count = ops.command_active_download(md5, 'cancel_remove') if md5 else ops.command_active_downloads('cancel_remove')
        if count > 0:
            return jsonify({
                'success': True,
                'message': 'Stopping and removing current download'
            })
        else:
            return jsonify({
                'success': False,
                'message': 'No download in progress'
            })

    worker = current_app.stacks_worker

    if worker.cancel_and_remove_current():
        return jsonify({
            'success': True,
            'message': 'Stopping and removing current download'
        })
    else:
        return jsonify({
            'success': False,
            'message': 'No download in progress'
        })
