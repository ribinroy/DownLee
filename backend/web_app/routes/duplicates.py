"""Duplicate finder (backend/duplicates.py). Settings -> Storage."""
import os

from flask import jsonify, request

from backend import duplicates as dup
from backend import files as fs
from backend.config import DOWNLOAD_DIR
from backend.database import get_db
from backend.web_app.base import token_required
from backend.web_app.helpers import candidate_file_paths
from backend.web_app.routes.folder_options import configured_destinations

MAX_LIMIT = 200


def _flag(value):
    return value is True or str(value).lower() in ('1', 'true')


def _secured_folders():
    """{destination: only secured sources point at it}."""
    plain = {f['path'] for f in configured_destinations(False)}
    return {f['path']: f['path'] not in plain for f in configured_destinations(True)}


class DuplicatesRoutesMixin:
    def _duplicate_visibility(self, include_hidden, names=None):
        """The hidden rule for a locked view, from the current settings - so a
        source secured after the scan is hidden in its results too. `names`
        limits the downloads looked up on disk to those that can matter."""
        if include_hidden:
            return dup.Visibility()
        paths = []
        for d in self._annotate_downloads(get_db().get_all_downloads()):
            name = d.get('file')
            if not d.get('hidden') or not name:
                continue
            if names is not None and os.path.basename(name.rstrip('/')) not in names:
                continue
            found = next((p for p in candidate_file_paths(d, name) if p.exists()), None)
            if found:
                paths.append(str(found))
        return dup.Visibility(_secured_folders(), paths)

    def register_duplicates_routes(self):

        def failed(e):
            return jsonify({'error': e.message}), e.status

        @self.app.route("/api/duplicates", methods=["GET"])
        @token_required
        def duplicates_status():
            """?include_hidden= -> {scan: <progress>|null, defaults: [{path,
            sources}], default_min_size, readonly}."""
            include_hidden = _flag(request.args.get('include_hidden'))
            scan = dup.current()
            vis = dup.Visibility({} if include_hidden else _secured_folders())
            defaults = [{'path': f['path'], 'sources': f['sources']}
                        for f in configured_destinations(include_hidden) if f['exists']]
            # Where a source without a folder of its own downloads to
            base = os.path.realpath(DOWNLOAD_DIR)
            if base not in {os.path.realpath(f['path']) for f in defaults} and not vis.hidden(base):
                defaults.insert(0, {'path': base, 'sources': ['Downloads']})
            return jsonify({'scan': scan.status(include_hidden, vis) if scan else None, 'defaults': defaults,
                            'default_min_size': dup.DEFAULT_MIN_SIZE, 'readonly': fs.EXPLORER_READONLY})

        @self.app.route("/api/duplicates/scan", methods=["POST"])
        @token_required
        def duplicates_scan():
            """Body: {folders, min_size?, include_hidden?}. 409 while one runs."""
            data = request.json or {}
            include_hidden = _flag(data.get('include_hidden'))
            min_size = data.get('min_size', dup.DEFAULT_MIN_SIZE)
            if isinstance(min_size, bool) or not isinstance(min_size, int) or min_size < 1:
                return jsonify({'error': 'min_size must be a number of bytes above 0'}), 400
            try:
                scan = dup.start(data.get('folders'), min_size, include_hidden,
                                 self._duplicate_visibility(False))
            except fs.FsError as e:
                return failed(e)
            return jsonify({'id': scan.id}), 202

        @self.app.route("/api/duplicates/cancel", methods=["POST"])
        @token_required
        def duplicates_cancel():
            """Stop the scan; the groups confirmed so far are kept."""
            return jsonify({'cancelled': dup.cancel()})

        @self.app.route("/api/duplicates/results", methods=["GET"])
        @token_required
        def duplicates_results():
            """?include_hidden&search&offset&limit -> {scan_id, groups, total,
            files, reclaimable}, most reclaimable first. Totals follow the
            search. 409 while the scan runs."""
            scan = dup.current()
            if not scan:
                return jsonify({'error': 'Nothing has been scanned yet'}), 404
            if scan.running:
                return jsonify({'error': 'The scan is still running'}), 409
            try:
                offset = max(0, int(request.args.get('offset', 0)))
                limit = max(1, min(int(request.args.get('limit', 50)), MAX_LIMIT))
            except ValueError:
                return jsonify({'error': 'offset and limit must be numbers'}), 400
            include_hidden = _flag(request.args.get('include_hidden'))
            names = None if include_hidden else scan.names()
            return jsonify(scan.results(include_hidden, self._duplicate_visibility(include_hidden, names),
                                        request.args.get('search', ''), offset, limit))

        @self.app.route("/api/duplicates/delete", methods=["POST"])
        @token_required
        def duplicates_delete():
            """Body: {scan_id, paths, permanent?, include_hidden?} ->
            {results, errors, bytes, freed}. To the trash by default. Always
            leaves a copy per group; each file and a copy that stays are
            compared with the scan right before."""
            data = request.json or {}
            include_hidden = _flag(data.get('include_hidden'))
            scan = dup.current()
            names = scan.names() if scan and not include_hidden else None
            try:
                return jsonify(dup.delete(data.get('scan_id'), data.get('paths'),
                                          permanent=data.get('permanent') is True,
                                          include_hidden=include_hidden,
                                          visibility=self._duplicate_visibility(include_hidden, names)))
            except fs.FsError as e:
                return failed(e)
