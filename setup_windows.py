"""Prepare verified Windows binaries and an SSH configuration for the Taiwan VM."""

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

from private_browser import BROWSER, DATA, HERE, POWERSHELL, SSH, SYSTEM
from private_browser import TAIWAN_PROJECT as PROJECT, TAIWAN_VM as VM, TAIWAN_ZONE as ZONE


HOST_FINGERPRINT = "SHA256:tfGe2zTNCkB5ULzNPQijfdmRggF2ysZ/LN61TjfbXzE"
KEYGEN = SYSTEM / "OpenSSH/ssh-keygen.exe"
LEGACY = DATA.with_name("ClaudeSingaporeVM")
BRAVE_URL = "https://github.com/brave/brave-browser/releases/download/v1.100.58/brave-v1.100.58-win32-x64.zip"
BRAVE_SHA = "4da0032c59caeb76b5669aed562b399826bd7c2156c685855d461e169b8dd9c8"
SDK_URL = ("https://dl.google.com/dl/cloudsdk/channels/rapid/downloads/"
           "google-cloud-sdk-594.0.1-windows-x86_64-bundled-python.zip")
SDK_SHA = "9612ee5a32a13e917fda84a0dce8028264c3fec1e8ca2738d1d43c312c675332"
V2RAY_URL = "https://github.com/2dust/v2rayN/releases/download/7.25.6/v2rayN-windows-64.zip"
V2RAY_SHA = "9b94718c2a214a246b04dec84b9a27f1f0ced8489c2dd25eb80a0fbb806bd13f"
V2RAY_FILES = ("bin/xray/xray.exe", "bin/sing_box/sing-box.exe")


def verified_archive(url, sha256, archive):
    if not archive.exists():
        with urllib.request.urlopen(url, timeout=45) as response, archive.open("xb") as target:
            shutil.copyfileobj(response, target)
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != sha256:
            raise RuntimeError(f"Downloaded file did not match the expected SHA-256: {archive.name}")


def unpack_package(url, sha256, destination, marker, *, cache=None, required=()):
    if destination.exists():
        raise RuntimeError(f"Setup found an incomplete package at {destination}.")
    with tempfile.TemporaryDirectory(dir=DATA, prefix="setup-") as temporary:
        stage = Path(temporary)
        archive = cache if cache is not None and cache.is_file() else stage / "package.zip"
        verified_archive(url, sha256, archive)
        files = stage / "files"
        files.mkdir()
        with zipfile.ZipFile(archive) as package:
            for entry in package.infolist():
                entries = entry.filename.rstrip("/").split("/")
                if any(part in ("", ".", "..") or "\\" in part or ":" in part for part in entries):
                    raise RuntimeError("The verified ZIP contains an unexpected path.")
            package.extractall(files)
        marker_path = Path(marker)
        parts = marker_path.parts
        roots = [match.parents[len(parts) - 1] for match in files.rglob(marker_path.name)
                 if match.is_file() and match.parts[-len(parts):] == parts]
        if len(roots) != 1 or not all((roots[0] / relative).is_file() for relative in required):
            raise RuntimeError(f"Setup could not locate {marker} in the verified ZIP.")
        roots[0].rename(destination)


def ensure_sdk():
    for root in (DATA, LEGACY):
        sdk = root / "google-cloud-sdk"
        if (sdk / "platform/bundledpython/python.exe").is_file() and (sdk / "lib/gcloud.py").is_file():
            return root, sdk
    print("正在下載並驗證 Google Cloud CLI…", flush=True)
    sdk = DATA / "google-cloud-sdk"
    unpack_package(SDK_URL, SDK_SHA, sdk, "lib/gcloud.py", required=("platform/bundledpython/python.exe",))
    return DATA, sdk


def prepare_tun():
    import tkinter  # Check that this Python can run the panel before downloading.

    if not tkinter.TkVersion or not (SYSTEM / "curl.exe").is_file():
        raise RuntimeError("請安裝支援 Tk 的 Python 和 Windows curl.exe。")
    running = subprocess.check_output(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
         "@(Get-Process -Name v2rayN -ErrorAction SilentlyContinue).Count"],
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).strip()
    if running == b"1":
        print("沿用正在執行的 v2rayN。", flush=True)
        return None
    if running != b"0":
        raise RuntimeError("請只保留一個 v2rayN 程序。")
    folder = DATA / "v2rayN-7.25.6"
    if not folder.exists():
        print("正在準備 v2rayN、Xray 與 sing-box…", flush=True)
        unpack_package(V2RAY_URL, V2RAY_SHA, folder, "v2rayN.exe", required=V2RAY_FILES)
    if not all((folder / name).is_file() for name in ("v2rayN.exe", *V2RAY_FILES)):
        raise RuntimeError(f"v2rayN 安裝不完整，請檢查 {folder}")
    return folder / "v2rayN.exe"


def ensure_key(root):
    key = root / "claude-sg-ssh"
    public = key.with_suffix(".pub")
    if not key.exists():
        subprocess.run([KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "ClaudeCodePrivateBrowser", "-f", key],
                       check=True)
    generated = subprocess.check_output([KEYGEN, "-y", "-f", key])
    if not public.exists():
        public.write_bytes(generated)
    elif public.read_bytes().split()[:2] != generated.split()[:2]:
        raise RuntimeError("The existing SSH key files do not match.")
    return key, public


def gcloud_user(gcloud, env, reauth):
    active = subprocess.check_output(
        [*gcloud, "auth", "list", "--filter=status:ACTIVE", "--format=value(account)", "--quiet"], env=env,
    ).strip()
    if reauth or not active:
        print("請登入有權使用台灣 VM 的 Google Cloud 帳號。", flush=True)
        subprocess.run([*gcloud, "auth", "login", "--brief"], check=True, env=env)
    flags = [f"--project={PROJECT}", "--quiet"]
    subprocess.run([*gcloud, "compute", "instances", "describe", VM, f"--zone={ZONE}",
                    "--format=none", *flags], check=True, env=env)
    result = subprocess.check_output([*gcloud, "compute", "os-login", "describe-profile",
                                      "--format=json(posixAccounts)", *flags], env=env)
    accounts = json.loads(result).get("posixAccounts") or []
    accounts = [entry for entry in accounts if entry.get("primary")] or accounts
    if len(accounts) != 1 or not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]*", accounts[0].get("username", "")):
        raise RuntimeError("Google Cloud did not return a unique OS Login username.")
    return accounts[0]["username"]


def write_configuration(root, sdk, key, public, user):
    def quote(path):
        return '"' + path.as_posix().replace("%", "%%") + '"'

    bundled_host = HERE / "known-hosts"
    fingerprint = subprocess.check_output([KEYGEN, "-lf", bundled_host], text=True).split()
    if len(fingerprint) < 2 or fingerprint[1] != HOST_FINGERPRINT:
        raise RuntimeError("The bundled public host key does not match the expected VM fingerprint.")
    known_hosts = DATA / "known-hosts"
    shutil.copyfile(bundled_host, known_hosts)
    config = DATA / "ssh-config"
    python = quote(sdk / "platform/bundledpython/python.exe")
    gcloud = quote(sdk / "lib/gcloud.py")
    config.write_text(f"""Host {VM}
  HostName {VM}
  HostKeyAlias {VM}
  User {user}
  UserKnownHostsFile {quote(known_hosts)}
  StrictHostKeyChecking yes
  HostKeyAlgorithms ssh-ed25519
  IdentityFile {quote(key)}
  IdentitiesOnly yes
  ProxyCommand {python} -S {gcloud} compute start-iap-tunnel {VM} 22 --listen-on-stdin --project={PROJECT} --zone={ZONE} --verbosity=warning
""", encoding="utf-8")
    settings = {
        "ssh_host": VM,
        "ssh_config": str(config),
        "expected_country": "TW",
        "cloudsdk_config": str(root / "gcloud-config"),
        "iap": {"sdk_root": str(sdk), "project": PROJECT, "zone": ZONE, "public_key": str(public)},
    }
    (HERE / "connection.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reauth", action="store_true")
    parser.add_argument("--tun", action="store_true", help="Prepare v2rayN and the Taiwan TUN control panel")
    args = parser.parse_args()
    if not SSH.is_file() or not KEYGEN.is_file():
        raise RuntimeError("請啟用 Windows 的 OpenSSH Client 選用功能。")
    DATA.mkdir(parents=True, exist_ok=True)
    if args.tun:
        client = prepare_tun()
    elif not BROWSER.is_file():
        print("正在下載並驗證專用 Brave…", flush=True)
        unpack_package(BRAVE_URL, BRAVE_SHA, BROWSER.parent, "brave.exe",
                       cache=DATA / "brave-v1.100.58-win32-x64.zip")
    root, sdk = ensure_sdk()
    key, public = ensure_key(root)
    env = os.environ.copy()
    env["CLOUDSDK_CONFIG"] = str(root / "gcloud-config")
    env["CLOUDSDK_CORE_DISABLE_USAGE_REPORTING"] = "true"
    gcloud = [sdk / "platform/bundledpython/python.exe", "-S", sdk / "lib/gcloud.py"]
    user = gcloud_user(gcloud, env, args.reauth)
    write_configuration(root, sdk, key, public, user)
    if args.tun:
        if client:
            subprocess.Popen([client], cwd=client.parent)
        print("請在 v2rayN 匯入並選取自己的台灣節點，選擇全域路由。由控制面板啟用 TUN。", flush=True)
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        subprocess.Popen([pythonw if pythonw.is_file() else sys.executable, HERE / "vm_manager.py"],
                         cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW)
        return
    print("設定完成。請依 README 安裝防火牆規則，再開啟 Launch-Taiwan-Claude.cmd。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ImportError, RuntimeError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        print(f"設定未完成：{error}", file=sys.stderr)
        sys.exit(1)
