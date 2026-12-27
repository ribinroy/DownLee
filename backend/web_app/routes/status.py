"""The Status page (backend/status.py): Settings -> Status."""
from functools import wraps

from flask import jsonify, request
from sqlalchemy.exc import SQLAlchemyError

from backend import status
from backend.web_app.base import token_required


def _says_when_the_database_is_down(f):
    """The login itself is checked against the database, so with it down no
    route answers - and this page is where one goes to find out why. Reached
    only with a token we signed: that is checked before the database is."""
    @wraps(f)
    def decorated(*args, **kwargs):
        try:
            return f(*args, **kwargs)
        except SQLAlchemyError:
            return jsonify({'error': "DownLee is running, but its database doesn't answer. Is PostgreSQL running?",
                            'code': 'database_down'}), 503
    return decorated


class StatusRoutesMixin:
    def register_status_routes(self):

        def answer(force):
            include_hidden = request.args.get('include_hidden') in ('1', 'true')
            return jsonify(status.snapshot(self, include_hidden, force))

        @self.app.route("/api/status", methods=["GET"])
        @_says_when_the_database_is_down
        @token_required
        def system_status():
            """{now, items: [{id, group, label, state, message, detail,
            last_error: {at, message}|null, checked_at, tab, checking}]}"""
            return answer(False)

        @self.app.route("/api/status/check", methods=["POST"])
        @_says_when_the_database_is_down
        @token_required
        def system_status_check():
            """Check again now, whatever is still fresh; the same answer."""
            return answer(True)
