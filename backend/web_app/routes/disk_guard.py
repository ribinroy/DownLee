"""Low-disk protection (backend/disk_guard.py): Settings -> Storage."""
from flask import jsonify, request

from backend import disk_guard, download_queue
from backend.config import DOWNLOAD_DIR
from backend.database import get_db
from backend.web_app.base import token_required
from backend.web_app.routes.folder_options import configured_destinations


class DiskGuardRoutesMixin:
    def register_disk_guard_routes(self):

        def state():
            """Every disk a download can land on. Folders and queued downloads
            of secured sources are left out unless asked for."""
            include_hidden = request.args.get('include_hidden') in ('1', 'true')
            destinations = [{'path': str(DOWNLOAD_DIR), 'sources': ['Downloads']},
                            *configured_destinations(include_hidden)]
            everything = self._annotate_downloads(get_db().get_queue_order())
            queued = everything if include_hidden else [d for d in everything if not d.get('hidden')]
            return jsonify(disk_guard.status(destinations, queued, everything))

        @self.app.route("/api/settings/disk-guard", methods=["GET"])
        @token_required
        def disk_guard_state():
            return state()

        @self.app.route("/api/settings/disk-guard", methods=["PUT"])
        @token_required
        def disk_guard_save():
            """Body: any of {enabled, min_free (bytes), disks: {mount point:
            bytes|null}}; null drops a disk's own minimum. Applies at once."""
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return jsonify({'error': 'A JSON object is required'}), 400
            try:
                disk_guard.save_settings(data)
            except ValueError as e:
                return jsonify({'error': str(e)}), 400
            download_queue.kick()
            return state()
