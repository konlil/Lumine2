"""Windows tunnel configuration, literal credentials, and port-conflict checks."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest

CLIENT = Path(__file__).resolve().parents[1]
POWERSHELL = os.environ.get("PWSH") or shutil.which("powershell.exe")


@unittest.skipUnless(os.name == "nt" and POWERSHELL, "Requires Windows PowerShell and OpenSSH")
class SshTunnelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="lumine tunnel ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env_file = self.root / ".env"

    def run_script(self, content, *, check=True):
        self.env_file.write_text(content, encoding="utf-8-sig")
        command = [POWERSHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                   "-File", str(CLIENT / "start_ssh_tunnel.ps1"), "-EnvFile", str(self.env_file)]
        if check:
            command.append("-CheckConfig")
        result = subprocess.run(command, cwd=self.root, capture_output=True, timeout=20)
        return result.returncode, (result.stdout + result.stderr).decode("utf-8", errors="replace")

    def test_quoted_config_and_literal_password_are_not_executed_or_printed(self):
        marker = self.root / "should-not-exist"
        password = f"$(New-Item -ItemType File '{marker}') # &=secret"
        code, output = self.run_script(
            '# comment\nexport SSH_HOST="example.invalid" # host\nSSH_USER=root\n'
            'SSH_PORT=23260 # gateway\nSSH_LOCAL_PORT=18000\nSSH_REMOTE_PORT=8001\n'
            f'SSH_PASSWORD="{password}"\nMODEL_API_URL=http://127.0.0.1:18000/v1/chat/completions\n')
        self.assertEqual(code, 0, output)
        self.assertIn("root@example.invalid:23260", output)
        self.assertIn("127.0.0.1:18000 -> 127.0.0.1:8001", output)
        self.assertIn("No connection opened", output)
        self.assertNotIn(password, output)
        self.assertFalse(marker.exists())

    def test_relative_private_key_with_spaces(self):
        (self.root / "my key").write_text("placeholder used only by CheckConfig")
        code, output = self.run_script(
            "SSH_HOST=example.invalid\nSSH_USER=test-user\nSSH_IDENTITY_FILE='my key'\n")
        self.assertEqual(code, 0, output)
        self.assertIn("private key / SSH agent", output)

    def test_invalid_settings_fail_before_connecting(self):
        for field, value in (("SSH_PORT", "65536"), ("SSH_LOCAL_PORT", "0"),
                             ("SSH_REMOTE_PORT", "abc"), ("SSH_HOST", "-invalid"),
                             ("SSH_USER", "root@example.invalid")):
            with self.subTest(field=field):
                code, output = self.run_script(
                    f"SSH_HOST=example.invalid\nSSH_USER=root\n{field}={value}\n")
                self.assertNotEqual(code, 0)
                self.assertIn(field, output)
                self.assertNotIn("Connecting...", output)

    def test_malformed_secret_is_not_echoed_in_error(self):
        code, output = self.run_script(
            'SSH_HOST=example.invalid\nSSH_USER=root\nSSH_PASSWORD="test-secret-unclosed\n')
        self.assertNotEqual(code, 0)
        self.assertIn("Unclosed quoted value", output)
        self.assertNotIn("test-secret-unclosed", output)

    def test_missing_required_host_is_reported(self):
        code, output = self.run_script("SSH_USER=root\n")
        self.assertNotEqual(code, 0)
        self.assertIn("SSH_HOST", output)

    def test_occupied_port_is_not_replaced(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            code, output = self.run_script(
                f"SSH_HOST=example.invalid\nSSH_USER=root\nSSH_LOCAL_PORT={port}\n", check=False)
            self.assertNotEqual(code, 0)
            self.assertIn("already in use", output)
            self.assertNotIn("Connecting...", output)
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass

    def test_askpass_preserves_special_characters(self):
        password = 'fake-secret $() & | % ^ # = " \' 中文'
        result = subprocess.run(
            [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(CLIENT / "ssh_askpass.bat")],
            env={**os.environ, "LUMINE_TUNNEL_SSH_PASSWORD": password},
            capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.decode("utf-8"), password)
        self.assertFalse(result.stderr)


if __name__ == "__main__":
    unittest.main()
