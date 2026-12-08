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
from datetime import datetime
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
TAIWAN_PROJECT = "project-5d9d62e9-939f-44f3-92e"
TAIWAN_ZONE = "asia-east1-a"
TAIWAN_VM = "claude-code-tw"
START_ACTIONS = {"TERMINATED": "start", "SUSPENDED": "resume"}
STARTING_STATES = {"PENDING", "PROVISIONING", "STAGING"}
STOPPING_STATES = {"PENDING_STOP", "STOPPING", "SUSPENDING"}


class ProxyUnavailable(RuntimeError):
    pass


class BrowserAlreadyRunning(RuntimeError):
    pass


def firewall(action):
    env = os.environ.copy()
    env["CLAUDE_PRIVATE_BRAVE_EXE"] = str(BROWSER)
    env["CLAUDE_PRIVATE_FIREWALL_MODE"] = action
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", (HERE / "firewall.ps1").read_text()],
        env=env, capture_output=True, text=True, errors="replace", timeout=45,
        creationflags=subprocess.CREATE_NO_WINDOW,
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


def is_taiwan_vm(host, iap):
    return bool(iap) and (host, iap.get("zone"), iap.get("project")) == (
        TAIWAN_VM, TAIWAN_ZONE, TAIWAN_PROJECT,
    )


def read_taiwan_connection():
    host, config, country, env, iap = read_connection()
    if country != "TW" or not is_taiwan_vm(host, iap):
        raise RuntimeError("請執行 Setup-Claude.cmd 設定台灣 VM。")
    return host, config, country, env, iap


def gcloud_command(iap):
    sdk = Path(iap["sdk_root"])
    return [sdk / "platform/bundledpython/python.exe", "-S", sdk / "lib/gcloud.py",
            f"--project={iap['project']}", "--quiet"]


def instance_command(host, env, iap, action, output_format, *, timeout):
    result = subprocess.run(
        [*gcloud_command(iap), "compute", "instances", action, host,
         f"--zone={iap['zone']}", f"--format={output_format}"],
        env=env, capture_output=True, text=True, errors="replace", timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Google Cloud 操作失敗。")
    return result.stdout.strip()


def instance_status(host, env, iap):
    state = instance_command(host, env, iap, "describe", "value(status)", timeout=45)
    if not state:
        raise RuntimeError("Google Cloud 未回傳 VM 狀態。")
    return state


def taiwan_instance_details(host, env, iap):
    return json.loads(instance_command(host, env, iap, "describe", "json(status,networkInterfaces)", timeout=45))


def assigned_external_ips(details):
    ips = set()
    for nic in details.get("networkInterfaces", []):
        for records, key in (("accessConfigs", "natIP"), ("ipv6AccessConfigs", "externalIpv6")):
            ips.update(ipaddress.ip_address(record[key]) for record in nic.get(records, []) if record.get(key))
    if not ips:
        raise RuntimeError("Google Cloud 未提供台灣 VM 的外部 IP，無法驗證代理出口。")
    return ips


def expected_taiwan_egress(host, env, iap):
    if not is_taiwan_vm(host, iap):
        return None
    return assigned_external_ips(taiwan_instance_details(host, env, iap))


def set_instance_power(host, env, iap, *, start):
    target = "RUNNING" if start else "TERMINATED"
    pending = STARTING_STATES if start else STOPPING_STATES - {"SUSPENDING"}
    state = instance_status(host, env, iap)
    if state == target or state in pending:
        return state
    actions = START_ACTIONS if start else {"RUNNING": "stop"}
    if state not in actions:
        raise RuntimeError(f"VM 目前狀態為 {state}，請等狀態更新後再試。")
    try:
        instance_command(host, env, iap, actions[state], "none", timeout=240)
    except (RuntimeError, subprocess.TimeoutExpired):
        # A second launcher or the Cloud Console may have completed the same action.
        state = instance_status(host, env, iap)
        if state == target or state in pending:
            return state
        raise
    return instance_status(host, env, iap)


def wait_for_instance_start(host, env, iap, state):
    deadline = time.monotonic() + 180
    while state in STARTING_STATES and time.monotonic() < deadline:
        time.sleep(4)
        state = instance_status(host, env, iap)
    return state


def ensure_iap(host, env, iap, *, allow_start, start_without_prompt=False, include_egress=False):
    if not iap:
        return
    pinned = include_egress and is_taiwan_vm(host, iap)
    details = taiwan_instance_details(host, env, iap) if pinned else None
    state = details.get("status") if details is not None else instance_status(host, env, iap)
    if not state:
        raise RuntimeError("Google Cloud 未回傳 VM 狀態。")
    if start_without_prompt and state in STARTING_STATES:
        print("等待 VM 啟動…", flush=True)
        state = wait_for_instance_start(host, env, iap, state)
    if state != "RUNNING":
        if not allow_start or state not in START_ACTIONS:
            raise RuntimeError(f"VM 目前狀態：{state}。")
        if not start_without_prompt:
            reply = input(f"VM 目前為 {state}，啟動後會計費。要啟動嗎？[y/N] ").strip().lower()
            if reply != "y":
                raise RuntimeError("未啟動 VM。")
        print("正在啟動 VM…", flush=True)
        state = set_instance_power(host, env, iap, start=True)
        state = wait_for_instance_start(host, env, iap, state)
        if state != "RUNNING":
            raise RuntimeError(f"VM 目前狀態：{state}。")
    expected_ips = None
    if details is not None:
        # A stopped or starting VM's initial metadata may not contain its new external IP.
        if details.get("status") != "RUNNING":
            details = taiwan_instance_details(host, env, iap)
            if details.get("status") != "RUNNING":
                raise RuntimeError("台灣 VM 已離開運作狀態，請重新開啟捷徑。")
        expected_ips = assigned_external_ips(details)
    subprocess.run(
        [*gcloud_command(iap), "compute", "os-login", "ssh-keys", "add",
         f"--key-file={iap['public_key']}", "--ttl=8h", "--format=none"],
        env=env, check=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return expected_ips


def ssh_command(config, host):
    command = [SSH, "-F", config, "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
               "-o", "ExitOnForwardFailure=yes", "-o", "PermitLocalCommand=no",
               "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "Tunnel=no",
               "-o", "ControlMaster=no", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=20",
               "-o", "ServerAliveCountMax=3"]
    settings = subprocess.run(
        [*command, "-G", host], capture_output=True, text=True, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout
    if any(line.split(" ", 1)[0] in {"localforward", "remoteforward", "dynamicforward"}
           for line in settings.splitlines()):
        raise RuntimeError("The dedicated SSH config must not define any port forwarding.")
    return [*command, "-N", "-T", "-D", PROXY, host]


def check_proxy(tunnel, country, *, expected_ips=None, cancelled=None):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline and tunnel.poll() is None:
        if cancelled is not None and cancelled():
            break
        reply = subprocess.run(
            [CURL, "--disable", "--noproxy", "", "--socks5-hostname", PROXY,
             "--fail", "--silent", "--max-time", "5", IP_TEST],
            capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if reply.returncode == 0 and tunnel.poll() is None:
            values = dict(line.split("=", 1) for line in reply.stdout.splitlines() if "=" in line)
            address = ipaddress.ip_address(values.get("ip", ""))
            actual = values.get("loc", "")
            if not address.is_global or actual != country:
                raise RuntimeError(f"代理出口不符預期。國家代碼：{actual or '未知'}。")
            if expected_ips is not None and address not in expected_ips:
                raise RuntimeError("代理出口 IP 與 Google Cloud 指派給台灣 VM 的外部 IP 不符。")
            return actual
        time.sleep(0.4)
    raise ProxyUnavailable("SSH 代理未通過連線檢查。請檢查 ssh-tunnel.log。")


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


def archive_previous_tabs(profile):
    """Keep the dedicated profile's saved tabs separate from a fresh launch."""
    profile = profile.resolve()
    sessions = profile / "Default" / "Sessions"
    if not sessions.is_dir():
        return
    archive = profile / "SavedTabSessions"
    if sessions.resolve() != sessions or archive.resolve() != archive:
        raise RuntimeError("專用 Brave 的分頁資料路徑不符預期。")
    archive.mkdir(exist_ok=True)
    sessions.rename(archive / str(time.time_ns()))


@contextmanager
def lock_browser(lock_name="browser.lock"):
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / lock_name).open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise BrowserAlreadyRunning("專用 Brave 已在執行，請從工作列切換。") from error
        yield


def prepare_tunnel(*, allow_start, start_without_prompt):
    read_target = read_taiwan_connection if start_without_prompt else read_connection
    host, config, country, env, iap = read_target()
    expected_ips = ensure_iap(host, env, iap, allow_start=allow_start,
                              start_without_prompt=start_without_prompt, include_egress=True)
    return ssh_command(config, host), env, country, expected_ips


@contextmanager
def verified_tunnel(command, env, country, expected_ips, *, retry, cancelled=None):
    address, port = PROXY.split(":")
    with socket.socket() as check:
        check.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            check.bind((address, int(port)))
        except OSError as error:
            raise RuntimeError(f"本機代理埠 {port} 已被使用。") from error
    deadline = time.monotonic() + 65
    print("正在確認代理出口…", flush=True)
    with (DATA / "ssh-tunnel.log").open("ab") as log:
        while True:
            if cancelled is not None and cancelled():
                raise ProxyUnavailable("專用 Brave 已關閉。")
            log.write(f"\n[{datetime.now().isoformat(timespec='seconds')}] Starting SSH tunnel.\n".encode())
            log.flush()
            tunnel = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=log,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                try:
                    actual = check_proxy(tunnel, country, expected_ips=expected_ips, cancelled=cancelled)
                except ProxyUnavailable:
                    if (not retry or time.monotonic() >= deadline
                            or (cancelled is not None and cancelled())):
                        raise
                else:
                    log.write(b"Verified Taiwan exit.\n")
                    log.flush()
                    yield tunnel, actual, expected_ips
                    return
            finally:
                if tunnel.poll() is None:
                    tunnel.terminate()
                    tunnel.wait(timeout=8)
                log.write(f"SSH tunnel exited with status {tunnel.returncode}.\n".encode())
                log.flush()
            time.sleep(3)


@contextmanager
def tunnel_connection(*, allow_start, start_without_prompt=False):
    settings = prepare_tunnel(allow_start=allow_start, start_without_prompt=start_without_prompt)
    with verified_tunnel(*settings, retry=start_without_prompt) as connection:
        yield connection


def launch(*, start_without_prompt=False):
    with lock_browser():
        firewall("verify")
        prepare_browser_profile(PROFILE)
        settings = prepare_tunnel(allow_start=True, start_without_prompt=start_without_prompt)
        browser = None

        def browser_closed():
            return browser is not None and browser.poll() is not None

        try:
            while not browser_closed():
                reconnecting = browser is not None
                if reconnecting:
                    firewall("verify")
                with verified_tunnel(*settings, retry=start_without_prompt or reconnecting,
                                     cancelled=browser_closed) as (tunnel, actual, _):
                    if browser_closed():
                        return
                    if browser is None:
                        if start_without_prompt:
                            archive_previous_tabs(PROFILE)
                        browser = subprocess.Popen([*browser_flags(PROFILE), CLAUDE_CODE])
                    print(f"代理已就緒（{actual}）。關閉專用 Brave 時會關閉隧道。", flush=True)
                    while not browser_closed() and tunnel.poll() is None:
                        time.sleep(0.7)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            if browser is None:
                raise
            if not browser_closed():
                raise RuntimeError(f"IAP 代理無法恢復，已關閉專用 Brave。\n{error}") from error
        finally:
            if browser is not None and not browser_closed():
                browser.terminate()
                browser.wait(timeout=8)


def verify_route():
    _, _, _, _, iap = read_connection()
    if not iap:
        raise RuntimeError("The Brave route diagnostic needs the configured Google Cloud CLI.")
    sdk = Path(iap["sdk_root"])

    def trace(endpoint=IP_TEST, *, direct=False, inspect_privacy=False, expected_ips=None):
        with tempfile.TemporaryDirectory(prefix="route-test-", dir=DATA, ignore_cleanup_errors=True) as folder:
            profile = Path(folder)
            prepare_browser_profile(profile)
            flags = browser_flags(profile)
            if direct:
                flags = [part for part in flags if not str(part).startswith(("--proxy-server=", "--host-resolver-rules="))]
                flags.append("--no-proxy-server")
            language = BROWSER_LANGUAGE if inspect_privacy else None
            return probe_page(flags, profile, endpoint, sdk, expected_language=language, expected_ips=expected_ips)

    with lock_browser():
        firewall("verify")
        with tunnel_connection(allow_start=False) as (_, country, expected_ips):
            via_proxy, error = trace(inspect_privacy=True, expected_ips=expected_ips)
            if error or via_proxy != country:
                raise RuntimeError(f"Brave 未能在代理啟用時取得預期出口：{error or via_proxy}。")
            print(f"Brave egress country: {via_proxy}", flush=True)
            if expected_ips is not None:
                print("Brave egress IP matches the Taiwan VM's assigned external IP.", flush=True)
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
    host, config, _, env, iap = read_taiwan_connection()
    ensure_iap(host, env, iap, allow_start=True)
    # Use a separate tmux server so this path never attaches to an older admin shell.
    command = ('export TERM=xterm-256color; '
               'exec /usr/bin/setpriv --no-new-privs /usr/bin/tmux -L claude-code-vm '
               'new-session -A -s claude-code-browser -c "$HOME/ClaudeCodeProjects/browser-test"')
    subprocess.run([SSH, "-F", config, "-o", "StrictHostKeyChecking=yes", "-o",
                    "BatchMode=yes", "-o", "PermitLocalCommand=no", "-o", "EscapeChar=none",
                    "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no", "-o", "ForwardX11=no",
                    "-o", "Tunnel=no", "-tt", host, command], env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("launch", "remote", "verify-firewall", "install-firewall", "verify-route"))
    parser.add_argument("--start-vm", action="store_true", help="Power on the configured Taiwan VM and open Brave.")
    args = parser.parse_args()
    action = args.action
    if args.start_vm and action != "launch":
        parser.error("--start-vm requires the launch action")
    if action == "launch":
        launch(start_without_prompt=args.start_vm)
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
