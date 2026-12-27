"""Audio-only downloads (backend/audio.py): Settings -> Audio."""
from flask import jsonify, request

from backend import audio
from backend.web_app.base import token_required


class AudioRoutesMixin:
    def register_audio_routes(self):

        def state():
            settings = audio.get_settings()
            folder = audio.music_folder()
            return jsonify({
                'folder': folder, 'is_default': settings['folder'] is None,
                'default_folder': audio.default_folder(), 'problem': audio.folder_problem(folder),
                'format': settings['format'], 'quality': settings['quality'],
                'formats': audio.FORMATS, 'qualities': audio.QUALITIES,
            })

        @self.app.route("/api/settings/audio", methods=["GET"])
        @token_required
        def audio_settings():
            """The music folder, default format and quality; `problem` says why
            nothing can be saved in the folder, or null."""
            return state()

        @self.app.route("/api/settings/audio", methods=["PUT"])
        @token_required
        def audio_settings_save():
            """Body: any of {folder (null = the default one), format, quality}."""
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return jsonify({'error': 'A JSON object is required'}), 400
            try:
                audio.save_settings(data)
            except audio.AudioError as e:
                return jsonify({'error': str(e)}), 400
            return state()
