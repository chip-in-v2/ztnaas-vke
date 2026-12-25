import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch


SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "forward-console-ports.py"
SPEC = importlib.util.spec_from_file_location("scripts.forward_console_ports", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
FORWARD_CONSOLE_PORTS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FORWARD_CONSOLE_PORTS)


class ForwardConsolePortsTests(unittest.TestCase):
    @patch.object(FORWARD_CONSOLE_PORTS, "port_is_open", return_value=True)
    @patch.object(FORWARD_CONSOLE_PORTS, "process_exists", return_value=True)
    @patch.object(FORWARD_CONSOLE_PORTS, "run")
    @patch.object(FORWARD_CONSOLE_PORTS, "require_command")
    @patch.object(FORWARD_CONSOLE_PORTS.subprocess, "Popen")
    def test_keeps_healthy_existing_forwards(
        self,
        popen: Mock,
        _require_command: Mock,
        command_run: Mock,
        _process_exists: Mock,
        _port_is_open: Mock,
    ) -> None:
        state = [
            {
                "name": "argocd",
                "pid": 123,
                "local_port": 8080,
                "log_file": "/tmp/argocd.log",
            },
            {
                "name": "grafana",
                "pid": 456,
                "local_port": 3000,
                "log_file": "/tmp/grafana.log",
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "console-port-forwards.json"
            state_file.write_text(json.dumps(state), encoding="utf-8")
            with patch.object(FORWARD_CONSOLE_PORTS, "STATE_DIR", Path(directory)), patch.object(
                FORWARD_CONSOLE_PORTS, "STATE_FILE", state_file
            ):
                FORWARD_CONSOLE_PORTS.main()

        command_run.assert_not_called()
        popen.assert_not_called()

    @patch.object(FORWARD_CONSOLE_PORTS, "configure_logging")
    @patch.object(FORWARD_CONSOLE_PORTS, "port_is_open", return_value=True)
    @patch.object(FORWARD_CONSOLE_PORTS, "process_exists", return_value=False)
    @patch.object(FORWARD_CONSOLE_PORTS, "run")
    @patch.object(FORWARD_CONSOLE_PORTS, "require_command")
    @patch.object(FORWARD_CONSOLE_PORTS.subprocess, "Popen")
    @patch.object(FORWARD_CONSOLE_PORTS.time, "sleep")
    def test_starts_argocd_and_grafana_on_codespaces_ports(
        self,
        _sleep: Mock,
        popen: Mock,
        _require_command: Mock,
        command_run: Mock,
        _process_exists: Mock,
        _port_is_open: Mock,
        _configure_logging: Mock,
    ) -> None:
        popen.side_effect = [
            Mock(pid=111, poll=Mock(return_value=None)),
            Mock(pid=222, poll=Mock(return_value=None)),
        ]
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"KUBECONFIG": "/tmp/config"}, clear=True
        ):
            state_file = Path(directory) / "console-port-forwards.json"
            with patch.object(FORWARD_CONSOLE_PORTS, "STATE_DIR", Path(directory)), patch.object(
                FORWARD_CONSOLE_PORTS, "STATE_FILE", state_file
            ):
                FORWARD_CONSOLE_PORTS.main()
                state = json.loads(state_file.read_text(encoding="utf-8"))

        command_run.assert_called_once_with(
            ["python3", str(FORWARD_CONSOLE_PORTS.ROOT / "scripts" / "connect-ports.py")]
        )
        self.assertEqual(
            [item.args[0] for item in popen.call_args_list],
            [
                [
                    "kubectl",
                    "port-forward",
                    "--namespace",
                    "argocd",
                    "service/argocd-server",
                    "8080:80",
                    "--address",
                    "127.0.0.1",
                ],
                [
                    "kubectl",
                    "port-forward",
                    "--namespace",
                    "observability",
                    "service/grafana",
                    "3000:80",
                    "--address",
                    "127.0.0.1",
                ],
            ],
        )
        self.assertEqual([item["local_port"] for item in state], [8080, 3000])

    @patch.object(FORWARD_CONSOLE_PORTS, "stop_process")
    @patch.object(FORWARD_CONSOLE_PORTS, "port_is_open", side_effect=[True, False])
    @patch.object(FORWARD_CONSOLE_PORTS, "run")
    @patch.object(FORWARD_CONSOLE_PORTS, "require_command")
    @patch.object(FORWARD_CONSOLE_PORTS.subprocess, "Popen")
    @patch.object(FORWARD_CONSOLE_PORTS.time, "sleep")
    def test_stops_started_process_if_second_forward_fails(
        self,
        _sleep: Mock,
        popen: Mock,
        _require_command: Mock,
        _command_run: Mock,
        _port_is_open: Mock,
        stop_process: Mock,
    ) -> None:
        popen.side_effect = [
            Mock(pid=111, poll=Mock(return_value=None)),
            Mock(pid=222, poll=Mock(return_value=None)),
        ]
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(FORWARD_CONSOLE_PORTS, "STATE_DIR", Path(directory)), patch.object(
                FORWARD_CONSOLE_PORTS,
                "STATE_FILE",
                Path(directory) / "console-port-forwards.json",
            ):
                with self.assertRaisesRegex(RuntimeError, "grafana did not open"):
                    FORWARD_CONSOLE_PORTS.main()

        self.assertEqual(stop_process.call_args_list, [call(222), call(111)])


if __name__ == "__main__":
    unittest.main()
