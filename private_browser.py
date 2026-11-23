"""Open the official Claude Code website only after verifying the private browser route."""

import argparse
import ctypes
import ipaddress
import json
import msvcrt
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from browser_diagnostics import probe_page


HERE = Path(__file__).resolve().parent
DATA = Path(os.environ["LOCALAPPDATA"]) / "ClaudeCodePrivateBrowser"
SYSTEM = Path(os.environ["SystemRoot"]) / "System32"
BROWSER = DATA / "browser" / "brave.exe"
PROFILE = DATA / "profile"
SSH = SYSTEM / "OpenSSH" / "ssh.exe"
CURL = SYSTEM / "curl.exe"
POWERSHELL = SYSTEM / "WindowsPowerShell" / "v1.0" / "powershell.exe"
PROXY = "127.0.0.1:17915"
BROWSER_LANGUAGE = "zh-TW"
CLAUDE_CODE = "https://claude.ai/code"
IP_TEST = "https://www.cloudflare.com/cdn-cgi/trace"


def firewall(action):
    env = os.environ.copy()
    env["CLAUDE_PRIVATE_BRAVE_EXE"] = str(BROWSER)
    env["CLAUDE_PRIVATE_FIREWALL_MODE"] = action
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", (HERE / "firewall.ps1").read_text()],
        env=env, capture_output=True, text=True, errors="replace", timeout=45,
    )
    if result.returncode or "Firewall guard active" not in result.stdout:
        raise RuntimeError((result.stderr or "Windows Firewall guard is not active.").strip())


def read_connection():
    path = HERE / "connection.json"
    if not path.is_file():
        raise RuntimeError("尚未設定遠端主機。請先準備 connection.json 與 SSH 主機金鑰。")
    options = json.loads(path.read_text(encoding="utf-8-sig"))
    host = options.get("ssh_host", "")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", host):
        raise ValueError("ssh_host must be an OpenSSH host name or alias.")
    config = Path(options.get("ssh_config", "")).expanduser()
    if not config.is_absolute() or not config.is_file():
        raise ValueError("ssh_config must be an absolute path to a dedicated OpenSSH configuration file.")
    country = options.get("expected_country", "")
    if not re.fullmatch(r"[A-Z]{2}", country):
        raise ValueError("請在 connection.json 設定 expected_country，例如 TW。")
    env = os.environ.copy()
    if sdk_config := options.get("cloudsdk_config"):
        env["CLOUDSDK_CONFIG"] = str(Path(sdk_config))
        env["CLOUDSDK_CORE_DISABLE_USAGE_REPORTING"] = "true"
    return host, config, country, env, options.get("iap")


def ensure_iap(host, env, iap, *, allow_start):
    if not iap:
        return
    sdk = Path(iap["sdk_root"])
    gcloud = [sdk / "platform/bundledpython/python.exe", "-S", sdk / "lib/gcloud.py"]
    flags = [f"--project={iap['project']}", "--quiet"]
    zone = f"--zone={iap['zone']}"
    compute = [*gcloud, "compute", "instances"]
    state = subprocess.run(
        [*compute, "describe", host, zone, *flags, "--format=value(status)"],
        env=env, capture_output=True, text=True, check=True, timeout=45,
    ).stdout.strip()
    if state != "RUNNING":
        actions = {"TERMINATED": "start", "SUSPENDED": "resume"}
        if not allow_start or state not in actions:
            raise RuntimeError(f"VM 目前狀態：{state or '未知'}。")
        reply = input(f"VM 目前為 {state}，啟動後會計費。要啟動嗎？[y/N] ").strip().lower()
        if reply != "y":
            raise RuntimeError("未啟動 VM。")
        subprocess.run([*compute, actions[state], host, zone, *flags], env=env, check=True, timeout=180)
    subprocess.run(
        [*gcloud, "compute", "os-login", "ssh-keys", "add", f"--key-file={iap['public_key']}",
         "--ttl=8h", "--format=none", *flags], env=env, check=True, timeout=45,
    )


def ssh_command(config, host):
    command = [SSH, "-F", config, "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
               "-o", "ExitOnForwardFailure=yes", "-o", "PermitLocalCommand=no",
               "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "Tunnel=no",
               "-o", "ControlMaster=no", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=20",
               "-o", "ServerAliveCountMax=3"]
    settings = subprocess.run([*command, "-G", host], capture_output=True, text=True, check=True).stdout
    if any(line.split(" ", 1)[0] in {"localforward", "remoteforward", "dynamicforward"}
           for line in settings.splitlines()):
        raise RuntimeError("The dedicated SSH config must not define any port forwarding.")
    return [*command, "-N", "-T", "-D", PROXY, host]


def check_proxy(tunnel, country):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline and tunnel.poll() is None:
        reply = subprocess.run(
            [CURL, "--disable", "--noproxy", "", "--socks5-hostname", PROXY,
             "--fail", "--silent", "--max-time", "5", IP_TEST],
            capture_output=True, text=True,
        )
        if reply.returncode == 0 and tunnel.poll() is None:
            values = dict(line.split("=", 1) for line in reply.stdout.splitlines() if "=" in line)
            address = ipaddress.ip_address(values.get("ip", ""))
            actual = values.get("loc", "")
            if not address.is_global or actual != country:
                raise RuntimeError(f"代理出口不符預期。國家代碼：{actual or '未知'}。")
            return actual
        time.sleep(0.4)
    raise RuntimeError("SSH 代理未通過連線檢查。請檢查 ssh-tunnel.log。")


def browser_flags(profile):
    return [BROWSER, f"--user-data-dir={profile}", "--profile-directory=Default",
            f"--proxy-server=socks5://{PROXY}", "--proxy-bypass-list=<-loopback>",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-quic",
            "--disable-extensions", "--disable-background-networking", "--disable-background-mode",
            "--disable-sync", "--disable-features=MediaRouter", f"--lang={BROWSER_LANGUAGE}",
            "--no-first-run", "--no-default-browser-check"]


def prepare_browser_profile(profile):
    """Set privacy preferences before Brave starts and revoke older site grants."""
    preferences = profile / "Default" / "Preferences"
    original = preferences.read_bytes() if preferences.exists() else b"{}"
    settings = json.loads(original)
    browser_profile = settings.setdefault("profile", {})
    defaults = browser_profile.setdefault("default_content_setting_values", {})
    blocked = {"geolocation": 2, "geolocation_with_options": {"approximate": 2, "precise": 2},
               "local_network_access": 2, "local_network": 2, "loopback_network": 2}
    defaults.update(blocked)
    content = browser_profile.setdefault("content_settings", {})
    for key in ("exceptions", "partitioned_exceptions"):
        exceptions = content.get(key, {})
        for permission in blocked:
            exceptions.pop(permission, None)
    languages = f"{BROWSER_LANGUAGE},{BROWSER_LANGUAGE.split('-')[0]}"
    settings.setdefault("intl", {}).update(accept_languages=languages, selected_languages=languages)
    settings.setdefault("webrtc", {})["ip_handling_policy"] = "disable_non_proxied_udp"
    updated = json.dumps(settings, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if updated == original:
        return
    preferences.parent.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.NamedTemporaryFile(dir=preferences.parent, delete=False)
    staged = Path(temporary.name)
    try:
        with temporary:
            temporary.write(updated)
        staged.replace(preferences)
    finally:
        staged.unlink(missing_ok=True)


@contextmanager
def lock_browser():
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / "browser.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError("專用 Brave 已在執行，請從工作列切換。") from error
        yield


@contextmanager
def tunnel_connection(*, allow_start):
    host, config, country, env, iap = read_connection()
    ensure_iap(host, env, iap, allow_start=allow_start)
    address, port = PROXY.split(":")
    with socket.socket() as check:
        check.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            check.bind((address, int(port)))
        except OSError as error:
            raise RuntimeError(f"本機代理埠 {port} 已被使用。") from error
    with (DATA / "ssh-tunnel.log").open("wb") as log:
        tunnel = subprocess.Popen(ssh_command(config, host), env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=log)
    try:
        print("正在確認代理出口…", flush=True)
        yield tunnel, check_proxy(tunnel, country)
    finally:
        if tunnel.poll() is None:
            tunnel.terminate()
            tunnel.wait(timeout=8)


def launch():
    with lock_browser():
        firewall("verify")
        prepare_browser_profile(PROFILE)
        with tunnel_connection(allow_start=True) as (tunnel, actual):
            print(f"代理已就緒（{actual}）。關閉專用 Brave 時會關閉隧道。", flush=True)
            browser = subprocess.Popen([*browser_flags(PROFILE), CLAUDE_CODE])
            while browser.poll() is None and tunnel.poll() is None:
                time.sleep(0.7)
            if browser.poll() is None:
                browser.terminate()
                browser.wait(timeout=8)
                raise RuntimeError("代理已斷線，專用 Brave 已關閉。請重開捷徑。")


def verify_route():
    _, _, _, _, iap = read_connection()
    if not iap:
        raise RuntimeError("The Brave route diagnostic needs the configured Google Cloud CLI.")
    sdk = Path(iap["sdk_root"])

    def trace(endpoint=IP_TEST, *, direct=False, inspect_privacy=False):
        with tempfile.TemporaryDirectory(prefix="route-test-", dir=DATA, ignore_cleanup_errors=True) as folder:
            profile = Path(folder)
            prepare_browser_profile(profile)
            flags = browser_flags(profile)
            if direct:
                flags = [part for part in flags if not str(part).startswith(("--proxy-server=", "--host-resolver-rules="))]
                flags.append("--no-proxy-server")
            language = BROWSER_LANGUAGE if inspect_privacy else None
            return probe_page(flags, profile, endpoint, sdk, expected_language=language)

    with lock_browser():
        firewall("verify")
        with tunnel_connection(allow_start=False) as (_, country):
            via_proxy, error = trace(inspect_privacy=True)
            if error or via_proxy != country:
                raise RuntimeError(f"Brave 未能在代理啟用時取得預期出口：{error or via_proxy}。")
            print(f"Brave egress country: {via_proxy}", flush=True)
        _, error = trace()
        if error != "net::ERR_PROXY_CONNECTION_FAILED":
            raise RuntimeError("代理已停止，但 Brave 仍可連外。")
        print(f"Brave route unavailable after tunnel shutdown: {error}", flush=True)
        for target in ("localhost", "127.0.0.1", "[::1]"):
            _, error = trace(f"http://{target}:17916/")
            if error != "net::ERR_PROXY_CONNECTION_FAILED":
                raise RuntimeError("Brave 繞過代理嘗試連接本機位址。")
        print("IPv4 and IPv6 loopback URLs did not bypass the proxy.", flush=True)
        for version, target in ((4, "1.1.1.1"), (6, "[2606:4700:4700::1111]")):
            _, error = trace(f"https://{target}/cdn-cgi/trace", direct=True)
            if error not in {"net::ERR_NETWORK_ACCESS_DENIED", "net::ERR_ADDRESS_UNREACHABLE",
                             "net::ERR_CONNECTION_FAILED", "net::ERR_INTERNET_DISCONNECTED"}:
                raise RuntimeError(f"專用 Brave 可直接使用 IPv{version} 連線。")
            print(f"Direct Brave IPv{version} test did not connect: {error}", flush=True)


def open_remote_terminal():
    host, config, _, env, iap = read_connection()
    ensure_iap(host, env, iap, allow_start=True)
    command = ('export TERM=xterm-256color; '
               'exec tmux new-session -A -s claude-code-browser -c "$HOME/ClaudeCodeProjects/browser-test"')
    subprocess.run([SSH, "-F", config, "-o", "StrictHostKeyChecking=yes", "-o",
                    "ClearAllForwardings=yes", "-o", "ForwardAgent=no", "-o", "ForwardX11=no",
                    "-o", "Tunnel=no", "-tt", host, command], env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("launch", "remote", "verify-firewall", "install-firewall", "verify-route"))
    action = parser.parse_args().action
    if action == "launch":
        launch()
    elif action == "remote":
        open_remote_terminal()
    elif action == "verify-route":
        verify_route()
    elif action == "verify-firewall":
        firewall("verify")
        print("Firewall guard active")
    else:
        diagnostic = HERE / "firewall-setup.log"
        try:
            if not ctypes.windll.shell32.IsUserAnAdmin():
                raise RuntimeError("請用系統管理員權限安裝專用 Brave 防火牆規則。")
            firewall("install")
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            diagnostic.write_text(str(error), encoding="utf-8")
            raise
        diagnostic.write_text("Firewall guard active\n", encoding="utf-8")
        print("Firewall guard active")


if __name__ == "__main__":
    try:
        main()
    except (EOFError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
