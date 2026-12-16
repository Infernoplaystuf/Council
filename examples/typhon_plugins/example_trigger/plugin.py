"""New file trigger: a trigger-source plugin made from script.py
(docs/typhon_camera_plugins.md section 11.2). This file is the whole
plugin; the script is the user's own."""
from typhon_plugin_api.trigger_script import TriggerScriptPlugin


class Plugin(TriggerScriptPlugin):
    SCRIPT = "script.py"
