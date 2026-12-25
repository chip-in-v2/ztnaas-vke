import importlib.util
import unittest
from pathlib import Path


SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent
    / "scripts"
    / "issue-spn-client-certificate.py"
)
SPEC = importlib.util.spec_from_file_location(
    "scripts.issue_spn_client_certificate", SCRIPT_PATH
)
assert SPEC is not None and SPEC.loader is not None
ISSUE_CERTIFICATE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ISSUE_CERTIFICATE)


class IssueSpnClientCertificateTests(unittest.TestCase):
    def test_client_certificate_always_uses_step_issuer(self) -> None:
        document = ISSUE_CERTIFICATE.certificate_document(
            "provider-www",
            "provider-www.clients.example.com",
            "provider-www-tls",
        )

        self.assertEqual(document["spec"]["usages"], ["client auth"])
        self.assertEqual(
            document["spec"]["issuerRef"],
            {
                "group": "certmanager.step.sm",
                "kind": "StepIssuer",
                "name": "step-issuer",
            },
        )
        self.assertEqual(document["spec"]["secretName"], "provider-www-tls")

    def test_rejects_invalid_kubernetes_name(self) -> None:
        with self.assertRaisesRegex(ValueError, "Invalid certificate name"):
            ISSUE_CERTIFICATE.validate_name("Invalid_Name", "certificate name")


if __name__ == "__main__":
    unittest.main()
