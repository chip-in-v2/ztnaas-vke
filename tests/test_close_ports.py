import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch


SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "close-ports.py"
SPEC = importlib.util.spec_from_file_location("scripts.close_ports", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
CLOSE_PORTS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CLOSE_PORTS)


class ClosePortsTests(unittest.TestCase):
    @patch.object(CLOSE_PORTS.os, "killpg")
    def test_stops_ssm_process_group(self, killpg) -> None:
        CLOSE_PORTS.stop_ssm_port_forward(123)

        killpg.assert_called_once_with(123, CLOSE_PORTS.signal.SIGTERM)

    @patch.object(CLOSE_PORTS.os, "kill")
    def test_stops_console_forwards_before_ssm_tunnel(self, kill) -> None:
        state = [
            {"name": "argocd", "pid": 111, "local_port": 8080},
            {"name": "grafana", "pid": 222, "local_port": 3000},
        ]
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "console-port-forwards.json"
            state_file.write_text(json.dumps(state), encoding="utf-8")
            with patch.object(CLOSE_PORTS, "CONSOLE_STATE_FILE", state_file):
                CLOSE_PORTS.stop_console_port_forwards()
            self.assertFalse(state_file.exists())

        self.assertEqual(
            kill.call_args_list,
            [
                call(111, CLOSE_PORTS.signal.SIGTERM),
                call(222, CLOSE_PORTS.signal.SIGTERM),
            ],
        )

    def test_ignores_invalid_console_state_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "console-port-forwards.json"
            state_file.write_text("not-json", encoding="utf-8")
            with patch.object(CLOSE_PORTS, "CONSOLE_STATE_FILE", state_file):
                CLOSE_PORTS.stop_console_port_forwards()
            self.assertFalse(state_file.exists())


if __name__ == "__main__":
    unittest.main()
