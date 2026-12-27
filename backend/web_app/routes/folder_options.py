"""Per-destination-folder options: movie folders + theme songs
(backend/movie_folders.py). Settings -> Folders."""
import os
from flask import jsonify, request

from backend.database import get_db
from backend.web_app.base import token_required
from backend import movie_folders as mf


def configured_destinations(include_hidden=False, audio=True):
    """The folders DownLee writes to, each with what points at it:
    [{path, sources, exists}]. Secured sources/watched folders are left out
    unless asked for (a folder a plain source also uses still shows, without
    the secured name). `audio=False` leaves the music folder out."""
    found = {}

    def note(path, label, secured=False):
        key = mf.normalize(path)
        if key:
            found.setdefault(key, []).append((label, bool(secured)))

    db = get_db()
    for mapping in db.get_all_download_type_maps():
        note(mapping.get('folder'), mapping.get('downloaded_from') or 'source', mapping.get('is_secured'))
    for folder in db.get_vps_watch_folders():
        note(folder.get('folder'), f"VPS {folder.get('path') or ''}".strip(), folder.get('is_secured'))
    try:
        from backend.web_app.torrent import CLIENTS, read_torrent_settings
        settings = read_torrent_settings()
        for client in CLIENTS:
            cfg = settings.get(client) or {}
            # A hidden client is secured like a secured source: its folder
            # stays out of the list until the secured view is unlocked
            note(cfg.get('local_dir'), client, cfg.get('hidden'))
    except Exception:  # noqa: BLE001 - the list still renders without them
        pass

    if audio:
        from backend.audio import configured_folder
        note(configured_folder(), 'Audio')

    out = []
    for path, labels in found.items():
        visible = [label for label, secured in labels if include_hidden or not secured]
        if visible:
            out.append({'path': path, 'sources': list(dict.fromkeys(visible)),
                        'exists': os.path.isdir(path)})
    return out


class FolderOptionsRoutesMixin:
    def register_folder_options_routes(self):

        @self.app.route("/api/settings/folders", methods=["GET"])
        @token_required
        def folder_options_list():
            """Every destination folder with its options. A folder that has
            options but no longer anything pointing at it is still listed, so
            its options can be switched off."""
            include_hidden = request.args.get('include_hidden') in ('1', 'true')
            options = mf.all_options()
            folders = configured_destinations(include_hidden, audio=False)  # no movies there
            listed = {f['path'] for f in folders}
            for path in options:
                if path not in listed:
                    folders.append({'path': path, 'sources': [], 'exists': os.path.isdir(path)})
            for f in folders:
                f['options'] = options.get(f['path'], {k: False for k in mf.OPTION_KEYS})
            folders.sort(key=lambda f: f['path'].lower())
            return jsonify({'folders': folders})

        @self.app.route("/api/settings/folders", methods=["PUT"])
        @token_required
        def folder_options_save():
            """Body: {path, movie_folders?, theme_song?, include_existing?}.
            Switching `include_existing` on organises the folder right away,
            in the background."""
            data = request.json or {}
            path = data.get('path')
            before = mf.options_for(path) if path else None
            try:
                opts = mf.set_options(path, **{k: data.get(k) for k in mf.OPTION_KEYS if k in data})
            except ValueError as e:
                return jsonify({'error': str(e)}), 400
            started = False
            if opts['include_existing'] and not before['include_existing']:
                started = mf.request_organize(path)
            return jsonify({'path': mf.normalize(path), 'options': opts, 'organizing': bool(started)})

        @self.app.route("/api/settings/folders/organize", methods=["POST"])
        @token_required
        def folder_options_organize():
            """Body: {path, dry_run?} (dry run by default). A dry run answers
            with the plan - what would move, what is skipped and why, which
            folders would get a theme; a real run is queued in the background."""
            data = request.json or {}
            path = mf.normalize(data.get('path'))
            if not path or not os.path.isabs(path):
                return jsonify({'error': 'An absolute folder path is required'}), 400
            if not os.path.isdir(path):
                return jsonify({'error': 'Folder not found'}), 404
            if data.get('dry_run', True):
                return jsonify({'dry_run': True, **mf.organize_folder(path, dry_run=True)})
            return jsonify({'dry_run': False, 'queued': bool(mf.request_organize(path))})

        @self.app.route("/api/settings/folders/sync-themes", methods=["POST"])
        @token_required
        def folder_options_sync_themes():
            """Body: {path}. Queue a theme for every movie folder in it that
            has none - nothing is moved. -> {themes, started, ...activity}."""
            data = request.json or {}
            path = mf.normalize(data.get('path'))
            if not path or not os.path.isabs(path):
                return jsonify({'error': 'An absolute folder path is required'}), 400
            if not os.path.isdir(path):
                return jsonify({'error': 'Folder not found'}), 404
            return jsonify({**mf.sync_themes(path), **mf.activity()})

        @self.app.route("/api/settings/folders/stop", methods=["POST"])
        @token_required
        def folder_options_stop():
            """Drop the waiting theme/organise jobs and stop the running one.
            -> {cancelled, stopped, ...activity}."""
            return jsonify({**mf.stop(), **mf.activity()})

        @self.app.route("/api/settings/folders/activity", methods=["GET"])
        @token_required
        def folder_options_activity():
            """The background worker: {current, running, queued, recent} - the theme
            fetches and folder organising running, waiting and done."""
            return jsonify(mf.activity())

        def theme_target(data):
            """A movie folder from {path} or {download_id} -> (path, name,
            download_id) or an error response."""
            if data.get('download_id') is not None:
                try:
                    download = get_db().get_download_by_id(int(data['download_id']))
                except (TypeError, ValueError):
                    download = None
                if not download or download.get('deleted_at'):
                    return None, (jsonify({'error': 'Download not found'}), 404)
                path, name = mf.theme_target(download)
                if not path:
                    return None, (jsonify({'error': "This download isn't a movie in a folder of its own"}), 400)
                return (str(path), name, download['id']), None
            path = mf.normalize(data.get('path'))
            if not path or not os.path.isabs(path):
                return None, (jsonify({'error': 'An absolute folder path is required'}), 400)
            if not os.path.isdir(path):
                return None, (jsonify({'error': 'Folder not found'}), 404)
            return (path, None, None), None

        @self.app.route("/api/settings/folders/theme", methods=["POST"])
        @token_required
        def folder_options_refetch_theme():
            """Body: {path | download_id, url?}. Without `url`: fetch the
            theme again - the next search result, skipping every video taken
            for this folder before. With `url`: take that video. Either way
            the theme there is replaced once the new one is in hand."""
            data = request.json or {}
            target, error = theme_target(data)
            if error:
                return error
            path, name, download_id = target
            url = (data.get('url') or '').strip() or None
            if url and not url.lower().startswith(('http://', 'https://')):
                return jsonify({'error': 'The link must start with http:// or https://'}), 400
            started = mf.request_theme(path, name, force=True, download_id=download_id, url=url)
            return jsonify({'started': bool(started), 'path': path, **mf.activity()})

        @self.app.route("/api/settings/folders/theme/search", methods=["POST"])
        @token_required
        def folder_options_search_theme():
            """Body: {path | download_id, query?} -> {path, query, results:
            [{id, title, url, duration, channel}]} - candidates to pick a
            theme from. The query defaults to the one the automatic fetch uses."""
            data = request.json or {}
            target, error = theme_target(data)
            if error:
                return error
            path, name, _download_id = target
            query = (data.get('query') or '').strip() or mf.theme_query(name or os.path.basename(path))
            if not query:
                return jsonify({'error': 'No title to search for - type one'}), 400
            try:
                results = mf.search_themes(query)
            except ValueError as e:
                return jsonify({'error': str(e)}), 502
            return jsonify({'path': path, 'query': query, 'results': results})

        @self.app.route("/api/settings/folders/themes", methods=["GET"])
        @token_required
        def folder_options_theme_history():
            """Every theme fetched, newest first (the theme_downloads table):
            ?limit=&offset=&status=done|failed|running&search= -> {items, total}."""
            try:
                limit = int(request.args.get('limit', 50))
                offset = int(request.args.get('offset', 0))
            except ValueError:
                return jsonify({'error': 'limit and offset must be numbers'}), 400
            return jsonify(get_db().get_theme_downloads(
                limit=limit, offset=offset, status=request.args.get('status') or None,
                search=(request.args.get('search') or '').strip() or None))
