"""Set up a per-PC Google IAP client and run the existing Windows tools."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from claude_transfer import DATA, PROJECT, VM, ZONE


HERE = Path(__file__).resolve().parent
SYSTEM = Path(os.environ["SystemRoot"]) / "System32"
KEYGEN = SYSTEM / "OpenSSH" / "ssh-keygen.exe"
SSH = SYSTEM / "OpenSSH" / "ssh.exe"
SDK_URL = (
    "https://dl.google.com/dl/cloudsdk/channels/rapid/downloads/"
    "google-cloud-sdk-594.0.1-windows-x86_64-bundled-python.zip"
)
SDK_SHA256 = "9612ee5a32a13e917fda84a0dce8028264c3fec1e8ca2738d1d43c312c675332"
HOST_FINGERPRINT = "SHA256:/JqFVL2DXbWTQvodokfkpU0n1BXrIlnXsCE/CM1cjVw"
FIXED_FLAGS = [f"--project={PROJECT}", "--quiet"]


def checked(command, **opts):
    return subprocess.run(command, check=True, **opts)


def ensure_sdk(root):
    sdk = root / "google-cloud-sdk"
    if sdk.is_dir():
        if not (sdk / "platform/bundledpython/python.exe").is_file() or not (sdk / "lib/gcloud.py").is_file():
            raise RuntimeError(f"Google Cloud CLI setup is incomplete at {sdk}.")
        return sdk
    print("正在從 Google 下載可攜版 Cloud CLI（約 106 MB）…")
    with tempfile.TemporaryDirectory(dir=root, prefix="sdk-stage-") as temporary:
        stage = Path(temporary).resolve()
        if stage.parent != root.resolve():
            raise RuntimeError("Unexpected Cloud CLI staging path.")
        archive_path = stage / "sdk.zip"
        digest = hashlib.sha256()
        with urllib.request.urlopen(SDK_URL, timeout=45) as response, archive_path.open("xb") as archive:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                archive.write(chunk)
        if digest.hexdigest() != SDK_SHA256:
            raise RuntimeError("Google Cloud CLI download SHA256 did not match the official release.")
        print("正在解壓已驗證的 Google Cloud CLI…")
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(stage)
        candidate = stage / "google-cloud-sdk"
        if candidate.resolve().parent != stage or not (candidate / "lib/gcloud.py").is_file():
            raise RuntimeError("The Google Cloud CLI archive did not contain the expected layout.")
        candidate.rename(sdk)
    return sdk


def sdk_command(sdk):
    return [sdk / "platform/bundledpython/python.exe", "-S", sdk / "lib/gcloud.py"]


def ensure_key(root):
    private = root / "claude-sg-ssh"
    public = private.with_suffix(".pub")
    if not private.exists():
        checked([KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "Claude-Singapore-VM", "-f", private])
    # The Windows OpenSSH generator creates the key with restricted permissions.
    # Reading its public half also checks that OpenSSH accepts the private ACL.
    generated = checked([KEYGEN, "-y", "-f", private], capture_output=True).stdout
    if not public.exists():
        public.write_bytes(generated)
    elif public.read_bytes().split()[:2] != generated.split()[:2]:
        raise RuntimeError("The Windows SSH key pair does not match.")
    return private, public


def authorize(gcloud, public, reauth):
    active = checked(
        gcloud + ["auth", "list", "--filter=status:ACTIVE", "--format=value(account)", "--quiet"],
        capture_output=True,
    ).stdout.strip()
    if reauth or not active:
        print("請在瀏覽器登入原本管理新加坡 VM 的 Google Cloud 帳號。")
        checked(gcloud + ["auth", "login", "--brief"])
    checked(
        gcloud + ["compute", "instances", "describe", VM, f"--zone={ZONE}", "--format=none", *FIXED_FLAGS]
    )
    checked(
        gcloud + ["compute", "os-login", "ssh-keys", "add", f"--key-file={public}", "--ttl=8h",
                  "--format=none", *FIXED_FLAGS]
    )
    result = checked(
        gcloud + ["compute", "os-login", "describe-profile", "--format=json(posixAccounts)", *FIXED_FLAGS],
        capture_output=True,
    )
    return os_login_username(json.loads(result.stdout))


def os_login_username(profile):
    accounts = profile.get("posixAccounts") or []
    selected = [account for account in accounts if account.get("primary")] or accounts
    if len(selected) != 1:
        raise RuntimeError("Google Cloud did not return a unique OS Login account for this project.")
    username = selected[0].get("username", "")
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]*", username):
        raise RuntimeError("Google Cloud returned an unexpected OS Login username.")
    return username


def write_ssh_config(root, sdk, private, user):
    trusted = HERE / "known-hosts"
    fingerprint = checked([KEYGEN, "-lf", trusted], capture_output=True).stdout.decode()
    if HOST_FINGERPRINT not in fingerprint:
        raise RuntimeError("The bundled VM SSH host key did not match the verified fingerprint.")

    def quote(path):
        return '"' + path.as_posix().replace("%", "%%") + '"'

    python = quote(sdk / "platform/bundledpython/python.exe")
    gcloud = quote(sdk / "lib/gcloud.py")
    config = f"""Host {VM}
  HostName {VM}
  HostKeyAlias {VM}
  User {user}
  UserKnownHostsFile {quote(trusted)}
  StrictHostKeyChecking yes
  HostKeyAlgorithms ssh-ed25519
  IdentityFile {quote(private)}
  IdentitiesOnly yes
  BatchMode yes
  ExitOnForwardFailure yes
  ConnectTimeout 20
  ServerAliveInterval 30
  ServerAliveCountMax 3
  ProxyCommand {python} -S {gcloud} compute start-iap-tunnel {VM} 22 --listen-on-stdin --project={PROJECT} --zone={ZONE} --verbosity=warning
  LocalForward 127.0.0.1:17913 /run/claude-remote-desktop/web.sock
"""
    destination = root / "claude-desktop-ssh.conf"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=root, delete=False) as temp:
        path = Path(temp.name)
        temp.write(config)
    try:
        path.replace(destination)
    finally:
        path.unlink(missing_ok=True)
    return destination


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("manager", "transfer"))
    parser.add_argument("--reauth", action="store_true")
    options = parser.parse_args()
    if not SSH.is_file() or not KEYGEN.is_file():
        raise RuntimeError("Install the Windows OpenSSH Client optional feature.")
    DATA.mkdir(parents=True, exist_ok=True)
    os.environ["CLAUDE_VM_CLIENT_DATA"] = str(DATA)
    os.environ["CLOUDSDK_CONFIG"] = str(DATA / "gcloud-config")
    os.environ["CLOUDSDK_CORE_DISABLE_USAGE_REPORTING"] = "true"

    sdk = ensure_sdk(DATA)
    private, public = ensure_key(DATA)
    user = authorize(sdk_command(sdk), public, options.reauth)
    write_ssh_config(DATA, sdk, private, user)
    application = "claude_vm_manager.py" if options.mode == "manager" else "claude_transfer.py"
    subprocess.Popen([Path(sys.executable).with_name("pythonw.exe"), HERE / application])


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"設定未完成：{error}", file=sys.stderr)
        sys.exit(1)
