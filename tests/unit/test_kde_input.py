"""KDE Wayland focus and delivery use synthetic windows and devices."""
import json
import os
import subprocess
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from doubao_input.desktop import target_backend
from doubao_input.diagnostics import report
from doubao_input.inject import injector, kwin, target

KDE = {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "KDE", "DISPLAY": ":0"}
WINDOW = "kwin:window"


class KDEInputTest(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, KDE, clear=True))

    def test_backend_and_diagnostics_distinguish_xwayland(self):
        settings = SimpleNamespace(language="zh", doubao_key=100, doubao_modifiers=(),
                                   polish_enabled=False, asr_provider="doubao")
        diagnostic = json.loads(report(settings))
        self.assertEqual(diagnostic["desktop_target_backend"], "kde-wayland")
        self.assertTrue(diagnostic["wayland"])
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11"}):
            self.assertEqual(target_backend(), "x11")
        with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "GNOME"}):
            self.assertEqual(target_backend(), "unavailable")
        with patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}):
            self.assertEqual(target_backend(), "hyprland")

    def test_focus_uses_kwin_and_fails_closed(self):
        with patch.object(target, "kwin_window", side_effect=[(WINDOW, "firefox"), None]), \
             patch.object(target, "x11_window") as x11:
            self.assertEqual(target.focused_target(), WINDOW)
            self.assertIsNone(target.focused_target())
        x11.assert_not_called()

    def test_window_id_and_own_windows(self):
        uuid = "0f90ca3a-d088-473c-9536-8998a27a08e7"
        with patch.object(kwin.Gio, "bus_get_sync"), \
             patch.object(kwin, "_call", return_value=Mock(unpack=lambda: (":1.1",))), \
             patch.object(kwin, "_query_window", side_effect=[
                 ("{" + uuid + "}", "Org.KDE.Konsole", 0),
                 (uuid, "md.lifeos.DoubaoSay", 0),
                 (uuid, "other", os.getpid()),
                 ("", "other", 0),
             ]):
            self.assertEqual(kwin.kwin_window(), (f"kwin::1.1:{uuid}", "org.kde.konsole"))
            for _ in range(3):
                self.assertIsNone(kwin.kwin_window())

    def test_shortcut_uses_final_window_class_and_restores_clipboard(self):
        for app, keys in (("firefox", [29, 47]), ("kate", [29, 47]),
                          ("org.kde.konsole", [29, 42, 47])):
            instance = injector.Injector()
            instance._ui = Mock()
            snapshot = injector.ClipboardSnapshot("wayland", "text/plain", b"original")
            with self.subTest(app=app), \
                 patch.object(injector, "focused_target", return_value=WINDOW), \
                 patch.object(injector, "kwin_window", return_value=(WINDOW, app)), \
                 patch.object(injector, "command_candidates", side_effect=lambda tool: [[tool]]), \
                 patch.object(instance, "_snapshot_clipboard", return_value=snapshot), \
                 patch.object(instance, "_current_clipboard_text", return_value="听写"), \
                 patch.object(injector.time, "sleep"), patch.object(injector.subprocess, "run") as run:
                self.assertTrue(instance.inject("听写", expected_target=WINDOW))
            self.assertEqual(run.call_args_list[0].args[0], ["wl-copy", "--type", "text/plain;charset=utf-8"])
            self.assertEqual(run.call_args_list[0].kwargs["input"], "听写".encode())
            self.assertEqual(run.call_args_list[1].kwargs["input"], b"original")
            self.assertEqual([call.args[1:] for call in instance._ui.write.call_args_list],
                             [(key, 1) for key in keys] + [(key, 0) for key in reversed(keys)])

    def test_focus_change_after_copy_never_pastes_and_restores(self):
        instance = injector.Injector()
        instance._ui = Mock()
        with patch.object(injector, "focused_target", return_value=WINDOW), \
             patch.object(injector, "kwin_window", return_value=("different", "kate")), \
             patch.object(instance, "_snapshot_clipboard", return_value=Mock()), \
             patch.object(instance, "_copy_to_clipboard", return_value=True), \
             patch.object(instance, "_restore_clipboard_if_unchanged") as restore, \
             patch.object(injector.time, "sleep"):
            self.assertFalse(instance.inject("听写"))
            self.assertFalse(instance.inject("听写", expected_target=WINDOW))
        instance._ui.write.assert_not_called()
        restore.assert_called_once()

    def test_ydotool_failure_attempts_key_release_without_retrying_paste(self):
        instance = injector.Injector()
        with patch.object(instance, "_get_uinput", side_effect=OSError), \
             patch.object(injector, "kwin_window", return_value=(WINDOW, "firefox")), \
             patch.object(injector, "command_candidates", return_value=[["ydotool"]]), \
             patch.object(injector.subprocess, "run", side_effect=[
                 subprocess.TimeoutExpired("ydotool", 1), None]) as run:
            self.assertFalse(instance._paste_on_kde(WINDOW, None, lambda: False))
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ["ydotool", "key", "29:1", "47:1", "47:0", "29:0"],
            ["ydotool", "key", "47:0", "29:0"],
        ])

    def test_release_error_discards_virtual_keyboard_and_reports_failure(self):
        instance = injector.Injector()
        device = instance._ui = Mock()
        device.write.side_effect = [None, None, OSError("release failed")]
        with patch.object(injector.time, "sleep"):
            self.assertFalse(instance._simulate_paste())
        device.close.assert_called_once()
        self.assertIsNone(instance._ui)
