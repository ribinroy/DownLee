"""Jellyfin / Plex refresh settings (backend/media_servers.py). Settings ->
Media servers. The stored key never leaves the server: answers only say
whether there is one."""
from flask import jsonify, request

from backend import media_servers as ms
from backend.web_app.base import token_required


class MediaServersRoutesMixin:
    def register_media_servers_routes(self):

        def _body():
            data = request.get_json(silent=True)
            return data if isinstance(data, dict) else {}

        @self.app.route("/api/settings/media-servers", methods=["GET"])
        @token_required
        def media_servers_list():
            return jsonify({'servers': [ms.public_state(kind) for kind in ms.KINDS]})

        @self.app.route("/api/settings/media-servers/<kind>", methods=["PUT", "DELETE"])
        @token_required
        def media_servers_save(kind):
            """PUT: any of {url, token, enabled, full_scan_fallback,
            path_mappings: [{from, to}]}; what isn't sent is kept, and a blank
            token keeps the stored one (as long as the address is the same)."""
            if kind not in ms.KINDS:
                return jsonify({'error': 'Unknown media server'}), 404
            if request.method == 'DELETE':
                ms.delete_config(kind)
                return jsonify(ms.public_state(kind))
            try:
                return jsonify(ms.save_config(kind, _body()))
            except ValueError as e:
                return jsonify({'error': str(e)}), 400

        @self.app.route("/api/settings/media-servers/<kind>/test", methods=["POST"])
        @token_required
        def media_servers_test(kind):
            """{url?, token?} over what is saved. The outcome is the answer,
            so an unreachable server is a 200 with success: false."""
            if kind not in ms.KINDS:
                return jsonify({'error': 'Unknown media server'}), 404
            data = _body()
            try:
                return jsonify({'success': True, **ms.test_connection(kind, data.get('url'), data.get('token'))})
            except (ValueError, ms.MediaServerError) as e:
                return jsonify({'success': False, 'error': str(e)})

        @self.app.route("/api/settings/media-servers/<kind>/refresh", methods=["POST"])
        @token_required
        def media_servers_refresh(kind):
            """Scan every library now; `last` is how it went."""
            if kind not in ms.KINDS:
                return jsonify({'error': 'Unknown media server'}), 404
            if not ms.public_state(kind)['configured']:
                return jsonify({'error': 'Set the server up first'}), 400
            ms.refresh_now(kind)
            return jsonify(ms.public_state(kind))
