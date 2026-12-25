#!/usr/bin/env python3
import json
import logging
import os
import platform
import shutil
import stat
import subprocess
import tempfile
import urllib.request
from pathlib import Path


logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
LOGGER = logging.getLogger("post-create")
ROOT = Path(__file__).resolve().parent.parent
BUTANE_VERSION = "v0.29.0"
TF_VARIABLES = {
    "AWS_REGION": ("aws_region", None),
    "CLOUDFLARE_ACCOUNT_ID": ("cloudflare_account_id", None),
    "CLOUDFLARE_ACCESS_TOKEN": ("cloudflare_access_token", None),
    "GRAFANA_ADMIN_PASSWORD": ("grafana_admin_password", None),
    "STEP_CA_URL": ("step_ca_url", None),
    "STEP_CA_FINGERPRINT": ("step_ca_fingerprint", None),
    "STAGE": ("stage", None),
    "VULTR_API_KEY": ("vultr_api_key", None),
    "VULTR_REGION": ("vultr_region", "nrt"),
    "VULTR_SERVER_PLAN": ("vultr_server_plan", "vc2-6c-16gb"),
    "ZONE": ("zone", None),
}


def run(command: list[str]) -> None:
    LOGGER.info("Running: %s", " ".join(command))
    subprocess.run(command, cwd=ROOT, check=True)


def install_python_dependencies() -> None:
    requirements = ROOT / "requirements.txt"
    run(["python3", "-m", "pip", "install", "--user", "-r", str(requirements)])


def install_butane() -> None:
    if shutil.which("butane"):
        LOGGER.info("Butane is already installed")
        return

    machine = platform.machine().lower()
    architecture = {
        "x86_64": "x86_64",
        "aarch64": "aarch64",
        "arm64": "aarch64",
    }.get(machine)
    if not architecture:
        raise RuntimeError(f"Unsupported architecture for Butane: {machine}")

    asset = f"butane-{architecture}-unknown-linux-gnu"
    url = (
        "https://github.com/coreos/butane/releases/download/"
        f"{BUTANE_VERSION}/{asset}"
    )
    destination = Path.home() / ".local" / "bin" / "butane"
    destination.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        LOGGER.info("Downloading Butane %s", BUTANE_VERSION)
        urllib.request.urlretrieve(url, temporary_path)
        temporary_path.chmod(temporary_path.stat().st_mode | stat.S_IXUSR)
        shutil.move(str(temporary_path), destination)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    LOGGER.info("Installed Butane at %s", destination)


def install_session_manager_plugin() -> None:
    if shutil.which("session-manager-plugin"):
        LOGGER.info("Session Manager plugin is already installed")
        return
    if platform.machine().lower() not in {"x86_64", "amd64"}:
        raise RuntimeError("The x86-64 Session Manager plugin is required in Codespaces")

    url = (
        "https://s3.amazonaws.com/session-manager-downloads/plugin/latest/"
        "ubuntu_64bit/session-manager-plugin.deb"
    )
    prefix = Path.home() / ".local"
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        package = Path(temporary) / "session-manager-plugin.deb"
        LOGGER.info("Downloading the AWS Session Manager plugin")
        urllib.request.urlretrieve(url, package)
        run(["dpkg-deb", "-x", str(package), str(prefix)])

    binary = prefix / "usr" / "local" / "sessionmanagerplugin" / "bin" / (
        "session-manager-plugin"
    )
    if not binary.is_file():
        raise RuntimeError("Session Manager plugin extraction did not produce a binary")
    destination = bin_dir / "session-manager-plugin"
    destination.unlink(missing_ok=True)
    destination.symlink_to(binary)
    LOGGER.info("Installed the Session Manager plugin at %s", destination)


def configure_terraform_variables() -> None:
    config_dir = Path.home() / ".ztnaas-vke"
    config_dir.mkdir(mode=0o700, exist_ok=True)
    env_file = config_dir / "terraform.env.sh"
    lines = [
        f'export TF_VAR_{tf_name}="${{{source_name}:-{default or ""}}}"'
        for source_name, (tf_name, default) in TF_VARIABLES.items()
    ]
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    env_file.chmod(0o600)

    bashrc = Path.home() / ".bashrc"
    source_line = 'source "$HOME/.ztnaas-vke/terraform.env.sh"'
    existing = bashrc.read_text(encoding="utf-8") if bashrc.exists() else ""
    if source_line not in existing:
        with bashrc.open("a", encoding="utf-8") as stream:
            stream.write(f"\n{source_line}\n")
    LOGGER.info("Configured Codespaces environment-to-TF_VAR forwarding")


def main() -> None:
    install_python_dependencies()
    install_butane()
    install_session_manager_plugin()
    configure_terraform_variables()
    LOGGER.info("Development environment setup completed")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        LOGGER.error("Development environment setup failed: %s", error)
        raise SystemExit(1) from error
