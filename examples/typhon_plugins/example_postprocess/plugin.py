"""Brightness over time: a post-processing plugin made from script.py
(docs/typhon_camera_plugins.md section 11.1). This file is the whole
plugin; the script is the user's own."""
from typhon_plugin_api.postprocess import ScriptPlugin


class Plugin(ScriptPlugin):
    SCRIPT = "script.py"
