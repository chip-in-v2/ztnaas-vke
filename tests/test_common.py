import json
import os
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from scripts.common import (
    environment_with_default,
    request_json,
    terraform_environment,
)


class CommonEnvironmentTests(unittest.TestCase):
    def test_environment_with_default_uses_default_for_blank_value(self) -> None:
        with patch.dict(os.environ, {"VULTR_REGION": "  "}):
            self.assertEqual(environment_with_default("VULTR_REGION", "nrt"), "nrt")

    def test_environment_with_default_preserves_configured_value(self) -> None:
        with patch.dict(os.environ, {"VULTR_REGION": " sgp "}):
            self.assertEqual(environment_with_default("VULTR_REGION", "nrt"), "sgp")

    @patch("scripts.common.resolve_cloudflare_zone_id", return_value="zone-id")
    @patch("scripts.common.resolve_vultr_flatcar_os_id", return_value="2077")
    @patch(
        "scripts.common.assume_role_environment",
        return_value={
            "TF_VAR_vultr_region": "",
            "AWS_ACCESS_KEY_ID": "access-key",
            "AWS_SECRET_ACCESS_KEY": "secret-key",
            "AWS_SESSION_TOKEN": "session-token",
            "AWS_DEFAULT_REGION": "ap-northeast-1",
            "AWS_REGION": "ap-northeast-1",
        },
    )
    def test_terraform_variables_override_stale_process_exports(
        self,
        _assume_role_environment,
        _resolve_vultr_os_id,
        _resolve_cloudflare_zone_id,
    ) -> None:
        required = {
            "ZONE": "example.com",
            "VULTR_API_KEY": "vultr-key",
            "AWS_REGION": "ap-northeast-1",
            "CLOUDFLARE_ACCOUNT_ID": "account-id",
            "CLOUDFLARE_ACCESS_TOKEN": "cloudflare-token",
            "SUPPORT_EMAIL": "ops@example.net",
            "STEP_CA_URL": "https://ca.example.com",
            "STEP_CA_FINGERPRINT": "fingerprint",
            "TF_VAR_vultr_region": "",
        }
        with patch.dict(os.environ, required, clear=True):
            environment = terraform_environment()

        self.assertEqual(environment["TF_VAR_vultr_region"], "nrt")

    @patch("scripts.common.run")
    def test_ssm_lookup_reports_visible_connection_status(self, run) -> None:
        run.return_value.stdout = json.dumps(
            {
                "InstanceInformationList": [
                    {
                        "InstanceId": "mi-staging",
                        "ComputerName": "ztnaas-staging-1",
                        "PingStatus": "ConnectionLost",
                    }
                ]
            }
        )

        with (
            patch.dict(os.environ, {"STAGE": "staging"}),
            self.assertRaisesRegex(
                RuntimeError,
                "mi-staging:ConnectionLost",
            ),
        ):
            from scripts.common import resolve_ssm_instance_id

            resolve_ssm_instance_id({"AWS_REGION": "ap-northeast-1"})


class RequestJsonTests(unittest.TestCase):
    @patch("scripts.common.time.sleep")
    @patch("scripts.common.urllib.request.urlopen")
    def test_retries_transient_http_error(self, urlopen, sleep) -> None:
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'{"status": "ok"}'
        urlopen.side_effect = [
            urllib.error.HTTPError(
                "https://example.com/api", 503, "Unavailable", None, None
            ),
            response,
        ]

        payload = request_json(
            "https://example.com/api",
            bearer_token="token",
        )

        self.assertEqual(payload, {"status": "ok"})
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(2.0)

    @patch("scripts.common.time.sleep")
    @patch("scripts.common.urllib.request.urlopen")
    def test_does_not_retry_non_transient_http_error(self, urlopen, sleep) -> None:
        urlopen.side_effect = urllib.error.HTTPError(
            "https://example.com/api",
            400,
            "Bad Request",
            None,
            MagicMock(read=MagicMock(return_value=b'{"error":"Invalid request"}')),
        )

        with self.assertRaisesRegex(
            RuntimeError, "status 400: Invalid request"
        ):
            request_json("https://example.com/api", bearer_token="token")

        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()

    @patch("scripts.common.time.sleep")
    @patch("scripts.common.urllib.request.urlopen")
    def test_caps_retry_delay(self, urlopen, sleep) -> None:
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"{}"
        urlopen.side_effect = [
            urllib.error.HTTPError(
                "https://example.com/api", 503, "Unavailable", None, None
            ),
            urllib.error.HTTPError(
                "https://example.com/api", 503, "Unavailable", None, None
            ),
            response,
        ]

        request_json(
            "https://example.com/api",
            bearer_token="token",
            max_attempts=3,
            max_retry_delay=3,
        )

        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list],
            [2.0, 3.0],
        )
