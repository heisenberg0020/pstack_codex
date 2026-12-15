"""Only forward local Linux display coordinates to the temporary profile."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import app_trial


class PortableTrial(unittest.TestCase):
    def launch_env(self, platform, display):
        with TemporaryDirectory() as folder, patch.object(sys, "platform", platform), patch.dict(
            os.environ, {"DISPLAY": display, "XAUTHORITY": "private", "WAYLAND_DISPLAY": "wayland-0",
                         "XDG_RUNTIME_DIR": "private", "DBUS_SESSION_BUS_ADDRESS": "private"}
        ):
            return app_trial.environment(Path(folder), {"entry": "."}, "candidate")

    def test_disposable_x_server_without_session_credentials(self):
        for display in (":98", ":135.0"):
            result = self.launch_env("linux", display)
            self.assertEqual(result.get("DISPLAY"), display)
            for key in ("XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"):
                self.assertNotIn(key, result)

    def test_display_filter_rejects_network_and_unsupported_hosts(self):
        for display in ("localhost:10.0", "example.test:0", ":1\n", ":1.0:0", "", ":0/file"):
            self.assertNotIn("DISPLAY", self.launch_env("linux", display))
        self.assertNotIn("DISPLAY", self.launch_env("darwin", ":99"))

    def test_desktop_supports_the_same_80_character_ids_as_product_checks(self):
        def validate(n):
            app_trial.validate({"entry": ".", "steps": [
                {"op": "visible", "selector": "#page", "check": "p" * n}]})
        validate(80)
        with self.assertRaises(ValueError):
            validate(81)


if __name__ == "__main__":
    unittest.main()
