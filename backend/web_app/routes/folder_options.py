"""Per-destination-folder options: movie folders + theme songs
(backend/movie_folders.py). Settings -> Folders."""
import os
from flask import jsonify, request

from backend.database import get_db
from backend.web_app.base import token_required
from backend import movie_folders as mf


def configured_destinations(include_hidden=False):
    """The folders DownLee writes to, each with what points at it:
    [{path, sources, exists}]. Secured sources/watched folders are left out
    unless asked for (a folder a plain source also uses still shows, without
    the secured name)."""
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
            note((settings.get(client) or {}).get('local_dir'), client)
    except Exception:  # noqa: BLE001 - the list still renders without them
        pass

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
            folders = configured_destinations(include_hidden)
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
