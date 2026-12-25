import argparse
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "request-update.py"
SPEC = importlib.util.spec_from_file_location("scripts.request_update", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
REQUEST_UPDATE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REQUEST_UPDATE)


def node(name: str) -> dict[str, object]:
    return {
        "metadata": {
            "name": name,
            "labels": {REQUEST_UPDATE.OS_VERSION_LABEL: "4000.0.0"},
        },
        "spec": {},
        "status": {
            "nodeInfo": {
                "bootID": f"boot-{name}",
                "kubeletVersion": "v1.36.0+k3s1",
            }
        },
    }


class RequestUpdateTests(unittest.TestCase):
    def run_main(self, stage: str, names: list[str], events: list[str]) -> dict[str, Mock]:
        template = Mock()
        template.render.side_effect = lambda **values: values["node_name"]
        environment = Mock()
        environment.get_template.return_value = template

        patches = {
            "configure_logging": patch.object(REQUEST_UPDATE, "configure_logging"),
            "parse_args": patch.object(
                REQUEST_UPDATE,
                "parse_args",
                return_value=argparse.Namespace(
                    os_version="4459.2.1",
                    k3s_version="v1.37.4+k3s1",
                ),
            ),
            "require_command": patch.object(REQUEST_UPDATE, "require_command"),
            "run": patch.object(REQUEST_UPDATE, "run"),
            "node_names": patch.object(
                REQUEST_UPDATE, "node_names", return_value=names
            ),
            "get_node": patch.object(
                REQUEST_UPDATE,
                "get_node",
                side_effect=lambda name, _environment: node(name),
            ),
            "apply_job": patch.object(
                REQUEST_UPDATE,
                "apply_job",
                side_effect=lambda document, _environment: events.append(
                    f"stage:{document}"
                ),
            ),
            "pause_reboot": patch.object(
                REQUEST_UPDATE,
                "pause_reboot",
                side_effect=lambda name, _environment, paused: events.append(
                    f"pause:{name}:{str(paused).lower()}"
                ),
            ),
            "wait_for_job": patch.object(
                REQUEST_UPDATE,
                "wait_for_job",
                side_effect=lambda name, _environment: events.append(
                    f"job:{name}"
                ),
            ),
            "wait_for_reboot_needed": patch.object(
                REQUEST_UPDATE,
                "wait_for_reboot_needed",
                side_effect=lambda name, _environment: events.append(
                    f"reboot-needed:{name}"
                ),
            ),
            "drain_node": patch.object(
                REQUEST_UPDATE,
                "drain_node",
                side_effect=lambda name, _environment: events.append(
                    f"drain:{name}"
                ),
            ),
            "wait_for_node_update": patch.object(
                REQUEST_UPDATE,
                "wait_for_node_update",
                side_effect=lambda name, *_args, **_kwargs: events.append(
                    f"ready:{name}"
                ),
            ),
            "Environment": patch.object(
                REQUEST_UPDATE, "Environment", return_value=environment
            ),
        }

        mocks: dict[str, Mock] = {}
        with tempfile.TemporaryDirectory() as directory:
            kubeconfig = Path(directory) / "config"
            kubeconfig.write_text("apiVersion: v1\n", encoding="utf-8")
            with patch.object(REQUEST_UPDATE, "KUBECONFIG", kubeconfig), patch.dict(
                REQUEST_UPDATE.os.environ, {"STAGE": stage}
            ):
                for name, patcher in patches.items():
                    mocks[name] = patcher.start()
                try:
                    REQUEST_UPDATE.main()
                finally:
                    for patcher in reversed(list(patches.values())):
                        patcher.stop()
        return mocks

    def test_production_updates_nodes_one_at_a_time_after_drain(self) -> None:
        events: list[str] = []

        self.run_main(
            "production",
            ["node-c", "node-a", "node-b"],
            events,
        )

        first_cycle = events[:7]
        self.assertEqual(
            first_cycle,
            [
                "pause:node-a:true",
                "stage:node-a",
                f"job:{REQUEST_UPDATE.job_name('node-a', '4459.2.1', 'v1.37.4+k3s1')}",
                "reboot-needed:node-a",
                "drain:node-a",
                "pause:node-a:false",
                "ready:node-a",
            ],
        )
        self.assertEqual(events[7:14][0], "pause:node-b:true")
        self.assertEqual(events[14:21][0], "pause:node-c:true")

    def test_staging_reboots_through_fluo_without_manual_drain(self) -> None:
        events: list[str] = []

        mocks = self.run_main("staging", ["node-a"], events)

        self.assertEqual(events, ["stage:node-a"])
        mocks["pause_reboot"].assert_not_called()
        mocks["drain_node"].assert_not_called()
        mocks["wait_for_node_update"].assert_not_called()

    @patch.object(REQUEST_UPDATE, "run")
    @patch.object(REQUEST_UPDATE.subprocess, "run")
    def test_wait_for_node_update_uncordons_after_reboot(
        self, subprocess_run: Mock, command_run: Mock
    ) -> None:
        rebooted_node = node("node-a")
        rebooted_node["spec"] = {"unschedulable": True}  # type: ignore[index]
        rebooted_node["metadata"]["labels"][REQUEST_UPDATE.OS_VERSION_LABEL] = "4459.2.1"  # type: ignore[index]
        rebooted_node["status"]["nodeInfo"] = {  # type: ignore[index]
            "bootID": "new-boot",
            "kubeletVersion": "v1.37.4+k3s1",
        }
        rebooted_node["status"]["conditions"] = [  # type: ignore[index]
            {"type": "Ready", "status": "True"}
        ]
        subprocess_run.return_value = Mock(
            returncode=0,
            stdout=json.dumps(rebooted_node),
        )

        REQUEST_UPDATE.wait_for_node_update(
            "node-a",
            "boot-node-a",
            "4459.2.1",
            "v1.37.4+k3s1",
            {},
        )

        command_run.assert_called_once_with(
            ["kubectl", "uncordon", "node-a"],
            environment={},
        )


if __name__ == "__main__":
    unittest.main()
