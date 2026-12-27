from __future__ import annotations

import getpass
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Sequence


ROOT = Path(__file__).resolve().parent.parent
TERRAFORM_DIR = ROOT / "terraform"
RENDERED_DIR = ROOT / "rendered"
HTTP_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
HTTP_MAX_ATTEMPTS = 5
HTTP_MAX_RETRY_DELAY = 30.0


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


def require_command(command: str) -> str:
    path = shutil.which(command)
    if not path:
        raise RuntimeError(f"Required command is not installed: {command}")
    return path


def require_environment(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Required environment variable is not set: {name}")
    return value


def environment_with_default(name: str, default: str) -> str:
    return os.environ.get(name, "").strip() or default


def run(
    command: Sequence[str],
    *,
    cwd: Path = ROOT,
    environment: dict[str, str] | None = None,
    capture_output: bool = False,
) -> subprocess.CompletedProcess[str]:
    sanitized = []
    redact_next = False
    for argument in command:
        if redact_next or "authorization:" in argument.casefold():
            sanitized.append("<redacted>")
            redact_next = False
        else:
            sanitized.append(argument)
            if argument in {"--header", "--token-code"}:
                redact_next = True
    logging.info("Running: %s", " ".join(sanitized))
    return subprocess.run(
        list(command),
        cwd=cwd,
        env=environment or os.environ.copy(),
        check=True,
        text=True,
        capture_output=capture_output,
    )


def terraform_environment(extra: dict[str, str] | None = None) -> dict[str, str]:
    environment = os.environ.copy()
    environment.update(
        {
            "TF_VAR_stage": os.environ.get("STAGE", "staging"),
            "TF_VAR_zone": require_environment("ZONE"),
            "TF_VAR_vultr_api_key": require_environment("VULTR_API_KEY"),
            "TF_VAR_vultr_region": environment_with_default(
                "VULTR_REGION", "nrt"
            ),
            "TF_VAR_vultr_server_plan": environment_with_default(
                "VULTR_SERVER_PLAN", "vc2-6c-16gb"
            ),
            "TF_VAR_vultr_os_id": resolve_vultr_flatcar_os_id(),
            "TF_VAR_aws_region": require_environment("AWS_REGION"),
            "TF_VAR_cloudflare_account_id": require_environment(
                "CLOUDFLARE_ACCOUNT_ID"
            ),
            "TF_VAR_cloudflare_zone_id": resolve_cloudflare_zone_id(),
            "TF_VAR_cloudflare_access_token": require_environment(
                "CLOUDFLARE_ACCESS_TOKEN"
            ),
            "TF_VAR_support_email": require_environment("SUPPORT_EMAIL"),
            "TF_VAR_step_ca_url": require_environment("STEP_CA_URL"),
            "TF_VAR_step_ca_fingerprint": require_environment(
                "STEP_CA_FINGERPRINT"
            ),
        }
    )
    if extra:
        environment.update(extra)
    role_environment = assume_role_environment()
    for name in (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_DEFAULT_REGION",
        "AWS_REGION",
    ):
        environment[name] = role_environment[name]
    return environment


def resolve_vultr_flatcar_os_id() -> str:
    configured = os.environ.get("VULTR_OS_ID", "").strip()
    if configured:
        if not configured.isdigit():
            raise RuntimeError("VULTR_OS_ID must contain only digits")
        return configured

    payload = request_json(
        "https://api.vultr.com/v2/os?per_page=500",
        bearer_token=require_environment("VULTR_API_KEY"),
    )
    matches = [
        item
        for item in payload.get("os", [])
        if item.get("family", "").casefold() == "flatcar"
        and item.get("arch", "").casefold() == "x64"
        and item.get("name", "").casefold().startswith(
            "flatcar container linux stable"
        )
    ]
    if len(matches) != 1:
        raise RuntimeError(
            "Unable to identify the Flatcar Container Linux Stable OS ID; "
            "set VULTR_OS_ID explicitly"
        )
    return str(matches[0]["id"])


def resolve_cloudflare_zone_id() -> str:
    configured = os.environ.get("CLOUDFLARE_ZONE_ID", "").strip()
    if configured:
        return configured

    query = urllib.parse.urlencode(
        {"name": require_environment("ZONE"), "status": "active"}
    )
    payload = request_json(
        f"https://api.cloudflare.com/client/v4/zones?{query}",
        bearer_token=require_environment("CLOUDFLARE_ACCESS_TOKEN"),
    )
    zones = payload.get("result", []) if payload.get("success") else []
    matches = [zone for zone in zones if zone.get("name") == os.environ["ZONE"]]
    if len(matches) != 1:
        raise RuntimeError(
            "Unable to identify exactly one active Cloudflare zone; "
            "set CLOUDFLARE_ZONE_ID explicitly"
        )
    return str(matches[0]["id"])


def request_json(
    url: str,
    *,
    bearer_token: str,
    method: str = "GET",
    body: bytes | None = None,
    max_attempts: int = HTTP_MAX_ATTEMPTS,
    max_retry_delay: float = HTTP_MAX_RETRY_DELAY,
) -> dict[str, Any]:
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    if max_retry_delay <= 0:
        raise ValueError("max_retry_delay must be greater than 0")

    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {bearer_token}",
            "Content-Type": "application/json",
            "User-Agent": "ztnaas-vke",
        },
    )
    request_path = urllib.parse.urlsplit(url).path
    for attempt in range(1, max_attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                content = response.read().decode("utf-8")
                return json.loads(content) if content else {}
        except urllib.error.HTTPError as error:
            error_body = error.read().decode("utf-8", errors="replace")
            detail = http_error_detail(error_body)
            if error.code not in HTTP_RETRY_STATUSES or attempt == max_attempts:
                raise RuntimeError(
                    f"HTTP request to {request_path} failed with status {error.code}"
                    f"{detail}"
                ) from error
            delay = min(
                2.0 * (2 ** (attempt - 1)),
                max_retry_delay,
            )
            logging.warning(
                "HTTP request to %s returned %d; retrying in %.0f seconds "
                "(attempt %d/%d)%s",
                request_path,
                error.code,
                delay,
                attempt + 1,
                max_attempts,
                detail,
            )
            error.close()
            time.sleep(delay)
        except urllib.error.URLError as error:
            raise RuntimeError(
                f"HTTP request to {request_path} failed: {error.reason}"
            ) from error
    raise AssertionError("unreachable")


def http_error_detail(error_body: str) -> str:
    if not error_body:
        return ""
    try:
        message = json.loads(error_body).get("error")
    except (json.JSONDecodeError, AttributeError):
        message = None
    if isinstance(message, str) and message:
        return f": {message}"
    return ""


def terraform_output(name: str, environment: dict[str, str]) -> Any:
    result = run(
        ["terraform", "output", "-json", name],
        cwd=TERRAFORM_DIR,
        environment=environment,
        capture_output=True,
    )
    return json.loads(result.stdout)


def assume_role_environment() -> dict[str, str]:
    require_command("aws")
    role_arn = require_environment("AWS_ROLE_ARN")
    if not re.fullmatch(r"arn:[^:]+:iam::\d{12}:role/.+", role_arn):
        raise RuntimeError(
            "AWS_ROLE_ARN must be an IAM role ARN "
            "(arn:...:iam::<account-id>:role/<role-name>), not an IAM user ARN"
        )
    region = require_environment("AWS_REGION")
    mfa_serial = require_environment("AWS_MFA_SERIAL")
    token_code = getpass.getpass("AWS MFA one-time code: ").strip()
    if not re.fullmatch(r"\d{6}", token_code):
        raise RuntimeError("AWS MFA one-time code must contain exactly six digits")
    result = run(
        [
            "aws",
            "sts",
            "assume-role",
            "--role-arn",
            role_arn,
            "--role-session-name",
            f"ztnaas-vke-{int(time.time())}",
            "--serial-number",
            mfa_serial,
            "--token-code",
            token_code,
            "--duration-seconds",
            "3600",
            "--output",
            "json",
        ],
        capture_output=True,
    )
    credentials = json.loads(result.stdout)["Credentials"]
    environment = os.environ.copy()
    environment.update(
        {
            "AWS_ACCESS_KEY_ID": credentials["AccessKeyId"],
            "AWS_SECRET_ACCESS_KEY": credentials["SecretAccessKey"],
            "AWS_SESSION_TOKEN": credentials["SessionToken"],
            "AWS_DEFAULT_REGION": region,
            "AWS_REGION": region,
        }
    )
    return environment


def resolve_ssm_instance_id(environment: dict[str, str]) -> str:
    stage = os.environ.get("STAGE", "staging")
    computer_name = f"ztnaas-{stage}-1"
    result = run(
        [
            "aws",
            "ssm",
            "describe-instance-information",
            "--output",
            "json",
        ],
        environment=environment,
        capture_output=True,
    )
    instances = json.loads(result.stdout).get("InstanceInformationList", [])
    named_matches = [
        item
        for item in instances
        if item.get("ComputerName") == computer_name
    ]
    matches = [
        item
        for item in named_matches
        if item.get("PingStatus") == "Online"
    ]
    if len(matches) != 1:
        if named_matches:
            statuses = ", ".join(
                f"{item.get('InstanceId', 'unknown')}:"
                f"{item.get('PingStatus', 'unknown')}"
                for item in named_matches
            )
            detail = f"matching instances have status {statuses}"
        else:
            visible_names = sorted(
                {
                    str(item.get("ComputerName"))
                    for item in instances
                    if item.get("ComputerName")
                }
            )
            detail = (
                f"visible managed instances are {', '.join(visible_names)}"
                if visible_names
                else "no managed instances are visible in the configured region"
            )
        raise RuntimeError(
            f"Expected one online SSM instance named {computer_name}, "
            f"found {len(matches)}; {detail}"
        )
    return str(matches[0]["InstanceId"])


def fail_with_message(error: BaseException) -> None:
    logging.error("%s", error)
    raise SystemExit(1) from error
