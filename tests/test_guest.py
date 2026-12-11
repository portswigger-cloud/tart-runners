import subprocess
import unittest
from unittest import mock

from tart_runners.guest import Guest


class FakeTart:
    def exec(self, name, command, log):
        self.name, self.command = name, command
        self.process = mock.Mock()
        return self.process


class GuestTest(unittest.TestCase):
    def setUp(self):
        self.guest = Guest("192.168.64.2", "admin", "admin")

    def test_runner_starts_through_the_guest_agent_with_the_config_on_stdin(self):
        tart = FakeTart()
        process = self.guest.start_runner("s3cret", None, tart, "tart-runners-1")
        self.assertIs(process, tart.process)
        self.assertEqual(tart.name, "tart-runners-1")
        self.assertNotIn("s3cret", tart.command)
        process.stdin.write.assert_called_once_with(b"s3cret\n")
        process.stdin.close.assert_called_once_with()
        subprocess.run(["/bin/bash", "-n", "-c", tart.command], check=True)

    def test_ui_automation_grants_are_valid_shell(self):
        with mock.patch.object(self.guest, "run") as run:
            self.guest.allow_ui_automation()
        (command,), _ = run.call_args
        for service in ("Accessibility", "ScreenCapture", "PostEvent"):
            self.assertIn(service, command)
        for shell in ("/bin/bash", "/bin/zsh"):
            subprocess.run([shell, "-n", "-c", command], check=True)
