"""Download speed limits (backend/bandwidth.py). Settings -> Speed limits."""
from flask import jsonify, request

from backend import bandwidth
from backend.web_app.base import token_required


class SpeedLimitRoutesMixin:
    def register_speed_limit_routes(self):
        @self.app.route("/api/settings/speed-limits", methods=["GET"])
        @token_required
        def get_speed_limits():
            """Base limit + rules, and what is in force now, why, until when."""
            return jsonify(bandwidth.describe())

        @self.app.route("/api/settings/speed-limits", methods=["PUT"])
        @token_required
        def set_speed_limits():
            """`{limit?, rules?}`; `rules` replaces the whole ordered list."""
            try:
                config = bandwidth.update_config(request.get_json(silent=True))
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
            return jsonify(bandwidth.describe(config))
