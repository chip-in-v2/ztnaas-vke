import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "connect-ports.py"
SPEC = importlib.util.spec_from_file_location("scripts.connect_ports", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
CONNECT_PORTS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONNECT_PORTS)


class ConnectPortsTests(unittest.TestCase):
    @patch.object(CONNECT_PORTS, "port_is_open", return_value=False)
    @patch.object(CONNECT_PORTS, "process_exists", return_value=False)
    @patch.object(CONNECT_PORTS, "assume_role_environment")
    @patch.object(CONNECT_PORTS, "require_command")
    @patch.object(CONNECT_PORTS, "resolve_ssm_instance_id", return_value="mi-test")
    @patch.object(CONNECT_PORTS.subprocess, "Popen")
    @patch.object(CONNECT_PORTS.time, "sleep")
    def test_reuses_inherited_assumed_role_without_second_mfa(
        self,
        _sleep,
        popen,
        _resolve_ssm_instance_id,
        _require_command,
        assume_role_environment,
        _process_exists,
        _port_is_open,
    ) -> None:
        popen.return_value = Mock(pid=456, poll=Mock(return_value=None))
        credentials = {
            "AWS_ACCESS_KEY_ID": "access-key",
            "AWS_SECRET_ACCESS_KEY": "secret-key",
            "AWS_SESSION_TOKEN": "session-token",
            "AWS_REGION": "ap-northeast-1",
        }
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory)
            pid_file = state_dir / "port-forward-pid"
            with patch.dict(os.environ, credentials, clear=True), patch.object(
                CONNECT_PORTS, "STATE_DIR", state_dir
            ), patch.object(CONNECT_PORTS, "PID_FILE", pid_file), patch.object(
                CONNECT_PORTS, "LOG_FILE", state_dir / "log"
            ):
                CONNECT_PORTS.main()

        assume_role_environment.assert_not_called()
        self.assertEqual(popen.call_args.kwargs["env"], credentials)

    @patch.object(CONNECT_PORTS, "port_is_open", return_value=True)
    @patch.object(CONNECT_PORTS, "process_exists", return_value=True)
    @patch.object(CONNECT_PORTS, "stop_stale_process")
    @patch.object(CONNECT_PORTS, "assume_role_environment")
    def test_keeps_healthy_existing_tunnel(
        self,
        assume_role_environment,
        stop_stale_process,
        _process_exists,
        _port_is_open,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory)
            pid_file = state_dir / "port-forward-pid"
            pid_file.write_text("123\n", encoding="ascii")
            with patch.dict(os.environ, {}, clear=True), patch.object(
                CONNECT_PORTS, "STATE_DIR", state_dir
            ), patch.object(CONNECT_PORTS, "PID_FILE", pid_file):
                CONNECT_PORTS.main()

        assume_role_environment.assert_not_called()
        stop_stale_process.assert_not_called()

    @patch.object(CONNECT_PORTS, "port_is_open", return_value=False)
    @patch.object(CONNECT_PORTS, "process_exists", return_value=True)
    @patch.object(CONNECT_PORTS, "stop_stale_process")
    @patch.object(CONNECT_PORTS, "assume_role_environment")
    @patch.object(CONNECT_PORTS, "require_command")
    @patch.object(CONNECT_PORTS, "resolve_ssm_instance_id", return_value="mi-test")
    @patch.object(CONNECT_PORTS.subprocess, "Popen")
    @patch.object(CONNECT_PORTS.time, "sleep")
    def test_replaces_stale_existing_tunnel(
        self,
        _sleep,
        popen,
        _resolve_ssm_instance_id,
        _require_command,
        assume_role_environment,
        stop_stale_process,
        _process_exists,
        _port_is_open,
    ) -> None:
        assume_role_environment.return_value = {"AWS_REGION": "ap-northeast-1"}
        popen.return_value = Mock(pid=456, poll=Mock(return_value=None))
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory)
            pid_file = state_dir / "port-forward-pid"
            pid_file.write_text("123\n", encoding="ascii")
            with patch.dict(os.environ, {}, clear=True), patch.object(
                CONNECT_PORTS, "STATE_DIR", state_dir
            ), patch.object(CONNECT_PORTS, "PID_FILE", pid_file), patch.object(
                CONNECT_PORTS, "LOG_FILE", state_dir / "log"
            ):
                CONNECT_PORTS.main()
                self.assertEqual(pid_file.read_text(encoding="ascii"), "456\n")

        stop_stale_process.assert_called_once_with(123)
        assume_role_environment.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
