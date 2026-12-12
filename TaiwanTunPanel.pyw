"""Windows control panel for the existing Taiwan TUN guard."""
import json
import hashlib
import os
import queue
import subprocess
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from private_browser import expected_taiwan_egress, read_taiwan_connection

TITLE = "台灣全域 TUN 控制面板"
HERE = Path(__file__).resolve().parent
GUARD = Path(os.environ["ProgramFiles"]) / "TaiwanVpsGuard"
SHELL = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
STATUS = r"""
$ErrorActionPreference='Stop'
$route=@(Find-NetRoute -RemoteIPAddress '1.1.1.1' -ErrorAction SilentlyContinue | Where-Object {$_.DestinationPrefix} | Select-Object -First 1)
$names=@('TaiwanVpsGuard-V4','TaiwanVpsGuard-V6','TaiwanVpsGuard-NIC')
$rules=@(Get-NetFirewallRule -PolicyStore ActiveStore -Name 'TaiwanVpsGuard-*' -ErrorAction SilentlyContinue |
    Where-Object {$names -contains $_.Name -and $_.Group -eq 'TaiwanVpsGuard'})
# Check that the firewall provider is accessible even when the group is absent.
$profiles=@(Get-NetFirewallProfile -PolicyStore ActiveStore)
$valid=@($rules | Where-Object {$_.Enabled -eq 'True' -and $_.Direction -eq 'Outbound' -and $_.Action -eq 'Block'})
$guard=Join-Path $env:ProgramFiles 'TaiwanVpsGuard'
$health = $null
$healthPath = Join-Path $guard 'health.json'
if (Test-Path -LiteralPath $healthPath) {
    try { $health = Get-Content -Raw -LiteralPath $healthPath | ConvertFrom-Json } catch { $health = $null }
}
$monitor = Get-ScheduledTask -TaskName 'TaiwanVpsGuard-AutoCheck' -ErrorAction SilentlyContinue
$proxy=Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
[ordered]@{
    nic=($route | Select-Object -ExpandProperty InterfaceAlias -First 1)
    guarded=($valid.Count -eq 3 -and $profiles.Count -eq 3 -and !@($profiles|Where-Object {$_.Enabled -ne 'True' -or $_.AllowLocalFirewallRules -eq 'False'}).Count)
    rules=$rules.Count
    manual=[bool]$proxy.ProxyEnable
    pac=[bool]$proxy.AutoConfigURL
    managed=(Test-Path -LiteralPath (Join-Path $guard 'state.json'))
    recovery=(Test-Path -LiteralPath (Join-Path $guard 'Restore.ps1'))
    automatic=($null -ne $monitor -and $monitor.State -ne 'Disabled')
    health=$health.status
    reason=$health.reason
    last_issue=$health.lastIssue
    uplink=$health.uplink
    https_ms=$health.httpsMs
    vm_ms=$health.vmMs
    vm_failures=$health.vmTimeouts
    age=([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - [long]$health.checked)
    client=[bool](Get-Process -Name v2rayN -ErrorAction SilentlyContinue)
} | ConvertTo-Json -Compress
"""
ELEVATE = r"""
$ErrorActionPreference='Stop'
$arguments='-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "'+$env:TW_PANEL_SCRIPT+'"'
if($env:TW_PANEL_MODE -eq 'restore') {
    $arguments+=' -Restore'
} elseif($env:TW_PANEL_MODE -eq 'recover') {
    $arguments+=' -Recover'
} elseif($env:TW_PANEL_MODE -eq 'automatic') {
    $arguments+=' -EnableAuto'
} else {
    $arguments+=' -VpsAddress '+$env:TW_PANEL_VPS
}
try{
    $p=Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -ArgumentList $arguments -Verb RunAs -WindowStyle Hidden -PassThru
    $p.WaitForExit()
    exit $p.ExitCode
}catch{
    if($_.Exception.NativeErrorCode -eq 1223 -or $_.Exception.InnerException.NativeErrorCode -eq 1223){exit 1223}
    throw
}
"""


def powershell(code, env=None, timeout=None):
    return subprocess.run([str(SHELL), "-NoProfile", "-NonInteractive", "-Command",
                           "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)\n"+code],
                          env=env, capture_output=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)


def snapshot():
    result = powershell(STATUS, timeout=40)
    if result.returncode:
        raise RuntimeError("無法讀取 Windows 網路狀態。請按重新整理。")
    state = json.loads(result.stdout)
    state["upgrade"] = False
    if state["managed"] and state["recovery"] and state["automatic"]:
        # ZIP downloads and Windows git checkouts can use different line endings.
        def digest(path):
            return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest()

        state["upgrade"] = digest(GUARD / "Restore.ps1") != digest(HERE / "TaiwanVpsGuard.ps1")
    return state


DIAGNOSIS = {
    "offline": "實體網卡沒有可用閘道",
    "vm-path": "無法連上台灣 VM 的 TCP 443",
    "tun-down": "TUN 路由消失",
    "core-down": "本機代理埠未啟動",
    "dns-suspected": "數字位址可通，疑似 DNS 或網域連線異常",
    "tun-path": "代理可用，全域 TUN 路徑異常",
    "relay-or-upstream": "VM 可達，代理或上游網站未回應",
    "vpn-conflict": "Surfshark 路由衝突",
    "route-error": "專用路由設定失敗",
    "exit-mismatch": "出口與台灣 VM 不符",
    "profile-invalid": "請核對 v2rayN 節點設定",
    "guard-invalid": "請核對防火牆規則及網卡",
    "client-changed": "v2rayN 已變更，請確認版本並重新啟用",
    "retry-ok": "主站未通，重試驗證成功",
}


def link_summary(s):
    if not s.get("managed"):
        return "尚未啟用"
    if s.get("age", 0) > 180:
        return "檢查紀錄已過期"
    reason = s.get("reason")
    if reason in DIAGNOSIS:
        return DIAGNOSIS[reason]
    if s.get("health") != "healthy" or s.get("https_ms") is None:
        return "等待檢查"
    path = {"ethernet": "有線", "wireless-or-other": "無線或其他", "custom": "既有路由"}
    tcp = f"VM {s['vm_ms']} ms" if s.get("vm_ms") is not None else "VM 握手未完成"
    if s.get("vm_failures") and s.get("vm_ms") is not None:
        tcp += "（重試）"
    return f"{path.get(s.get('uplink'), '台灣')} · {tcp} · HTTPS {s['https_ms']} ms"


def describe(s):
    nic = s.get("nic") or ""
    tun = any(word in nic.lower() for word in ("singbox", "sing-box", "wintun", "v2ray", "tun"))
    can_restore = s["managed"] and s["recovery"]
    conflict = "surfshark" in nic.lower()
    can_start = bool(nic and s["client"] and not (s["managed"] or s["rules"] or tun or conflict))
    if conflict:
        title = "Surfshark 正在接管路由，請先中斷 Surfshark"
    elif s["guarded"] and can_restore and s.get("health") in ("blocked", "recovering"):
        title = "正在重連台灣 TUN" if s["health"] == "recovering" else "台灣出口未通過驗證，斷線封鎖已啟用"
    elif s["guarded"] and tun and can_restore:
        title = "全域 TUN 已啟用"
    elif s["guarded"] and not tun:
        title = "TUN 未連線 · 斷線封鎖已啟用"
    elif tun or s["managed"] or s["rules"]:
        title = "TUN 與封鎖狀態需確認"
    else:
        title = "全域 TUN 已關閉"
    return title, tun, can_start, can_restore


def switch(enable, *, recover=False, install_auto=False):
    script = HERE / "TaiwanVpsGuard.ps1" if enable else GUARD / "Restore.ps1"
    if not script.is_file():
        raise RuntimeError("找不到操作腳本：" + str(script))
    log = GUARD / "status.log"
    offset = log.stat().st_size if log.exists() else 0
    address = ""
    if enable and not recover:
        host, _, _, env, iap = read_taiwan_connection()
        ipv4 = [ip for ip in expected_taiwan_egress(host, env, iap) if ip.version == 4 and ip.is_global]
        if len(ipv4) != 1:
            raise RuntimeError("台灣 VM 必須有且只有一個可核對的公網 IPv4。")
        address = str(ipv4[0])
    mode = "enable" if enable else "restore"
    if recover:
        mode = "automatic" if install_auto else "recover"
    result = powershell(ELEVATE, {**os.environ, "TW_PANEL_SCRIPT": str(script),
                                  "TW_PANEL_MODE": mode,
                                  "TW_PANEL_VPS": address})
    if result.returncode == 1223:
        raise RuntimeError("已取消 Windows 管理員授權。")
    if result.returncode:
        detail = ""
        if log.is_file():
            with log.open("rb") as stream:
                stream.seek(offset)
                raw = stream.read()
            encoding = "utf-16-le" if b"\x00" in raw[:80] else "utf-8"
            for line in raw.decode(encoding, errors="replace").splitlines():
                if "FAILED:" in line:
                    detail = "\n" + line.partition("FAILED:")[2].strip()
        raise RuntimeError(f"切換未完成（代碼 {result.returncode}）。{detail}")


class Panel:
    def __init__(self, root, *, power_busy, power_changed):
        self.root = root
        self.power_busy = power_busy
        self.power_changed = power_changed
        self.results = queue.Queue()
        self.version = 0
        self.timer = None
        self.switching = False
        self.can_start = self.can_restore = self.can_recover = False
        self.install_auto = False
        self.update_auto = False
        self.status = tk.StringVar(value="正在讀取網路狀態…")
        self.feedback = tk.StringVar()
        self.fields = {}
        body = tk.Frame(root, bg="#f4f6f4", padx=24, pady=18)
        body.pack(expand=True, fill="both")
        tk.Label(body, text="Windows 全域 TUN", bg="#f4f6f4", fg="#263732",
                 font=("Microsoft JhengHei UI", 13, "bold")).pack(anchor="w")
        tk.Label(body, textvariable=self.status, bg="#f4f6f4", fg="#245e4d",
                 font=("Microsoft JhengHei UI", 12, "bold")).pack(anchor="w", pady=(11, 8))
        box = tk.Frame(body, bg="white", padx=12, pady=9)
        box.pack(fill="x")
        for index, name in enumerate(("IPv4 對外路由", "斷線封鎖", "自動檢查與重連", "線路診斷", "Windows 系統代理")):
            self.fields[name] = tk.StringVar(value="讀取中")
            tk.Label(box, text=name, bg="white", fg="#475854").grid(row=index, column=0, sticky="w", pady=3)
            tk.Label(box, textvariable=self.fields[name], bg="white", fg="#152621").grid(
                row=index, column=1, sticky="w", padx=16)
        actions = tk.Frame(body, bg="#f4f6f4")
        actions.pack(fill="x", pady=(17, 7))
        self.on = ttk.Button(actions, text="啟用全域 TUN", command=lambda: self.action(True))
        self.off = ttk.Button(actions, text="關閉全域 TUN", command=lambda: self.action(False))
        self.refresh = ttk.Button(actions, text="重新整理", command=self.query)
        for button in (self.on, self.off):
            button.pack(side="left", padx=(0, 8))
        self.refresh.pack(side="right")
        tk.Label(body, text="啟用後每分鐘自動檢查，關閉面板後仍會執行。按「關閉全域 TUN」才會停止重連並解除封鎖。",
                 wraplength=480, justify="left", bg="#f4f6f4", fg="#53635f").pack(anchor="w")
        tk.Label(body, textvariable=self.feedback, wraplength=480, justify="left",
                 bg="#f4f6f4", fg="#354842").pack(anchor="w", pady=8)
        self.controls()
        root.after(120, self.drain)
        self.query()

    def controls(self):
        available = not (self.switching or self.power_busy())
        label = "啟用全域 TUN"
        if self.can_recover:
            label = "啟用自動重連" if self.install_auto else "檢查並重連 TUN"
            if self.update_auto:
                label = "更新自動重連"
        self.on.configure(text=label,
                          state="normal" if available and (self.can_start or self.can_recover) else "disabled")
        self.off.configure(state="normal" if available and self.can_restore else "disabled")

    def cancel_timer(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None

    def worker(self, mode, *, recover=False):
        self.version += 1
        version = self.version
        def work():
            error = ""
            try:
                if mode is not None:
                    if recover:
                        switch(mode, recover=True, install_auto=self.install_auto)
                    else:
                        switch(mode)
            except Exception as exc:
                error = str(exc)
            try:
                state = snapshot()
            except Exception as exc:
                state = None
                error = (error + "\n" + str(exc)).strip()
            self.results.put((version, mode, state, error))
        threading.Thread(target=work, daemon=True).start()

    def query(self):
        if self.switching:
            return
        self.cancel_timer()
        self.refresh.state(["disabled"])
        self.worker(None)

    def action(self, enable):
        if self.switching or self.power_busy() or not (
            (self.can_start or self.can_recover) if enable else self.can_restore
        ):
            return
        recover = enable and self.can_recover
        self.cancel_timer()
        self.switching = True
        self.controls()
        self.power_changed(False)
        self.refresh.state(["disabled"])
        self.status.set("正在安裝自動重連排程…" if recover and self.install_auto else
                        "正在檢查台灣出口，連續失敗才重連，斷線封鎖啟用中…" if recover else
                        "正在啟用全域 TUN…" if enable else "正在解除封鎖並恢復原模式…")
        self.feedback.set("請留意 Windows 管理員授權視窗。切換期間請保持面板開啟。")
        self.worker(enable, recover=recover)

    def drain(self):
        while not self.results.empty():
            version, mode, s, error = self.results.get()
            if version != self.version:
                continue
            self.switching = False
            self.refresh.state(["!disabled"])
            if s:
                title, tun, start, restore = describe(s)
                self.status.set(title)
                self.fields["IPv4 對外路由"].set(s["nic"] or "無可用路由")
                self.fields["斷線封鎖"].set("已啟用" if s["guarded"] else "規則不完整" if s["rules"] else "已關閉")
                auto = "已關閉"
                if s["managed"] and s.get("automatic"):
                    auto = "每分鐘檢查"
                    if not s["guarded"]:
                        auto = "封鎖規則異常，暫停重連"
                    elif s.get("age", 0) > 180:
                        auto = "檢查逾時，請確認排程"
                    elif s.get("health") == "blocked":
                        auto = "等待重試"
                    elif s.get("health") == "healthy":
                        auto = "台灣出口已驗證"
                self.fields["自動檢查與重連"].set(auto)
                self.fields["線路診斷"].set(link_summary(s))
                self.fields["Windows 系統代理"].set("已啟用" if s["manual"] else "自動設定腳本" if s["pac"] else "已關閉")
                self.can_start, self.can_restore = start, restore
                self.can_recover = restore and s["guarded"] and "surfshark" not in (s["nic"] or "").lower()
                self.update_auto = self.can_recover and s.get("upgrade", False)
                self.install_auto = self.can_recover and (not s["automatic"] or self.update_auto)
                if mode is True and not (s["guarded"] and restore and s["automatic"]):
                    error = error or "尚未確認 TUN 保護及自動重連排程均已生效。"
                if mode is False and (s["managed"] or tun or s["rules"]):
                    error = error or "尚未確認全域 TUN 已完全還原。"
                hint = "請先開啟 v2rayN 並選取台灣節點。" if not s["client"] and not restore else ""
                issue = s.get("last_issue") or {}
                if s["managed"] and s.get("health") == "healthy" and issue.get("reason") in DIAGNOSIS:
                    when = datetime.fromtimestamp(issue["at"]).strftime("%m/%d %H:%M")
                    hint = f"上次異常 {when} · {DIAGNOSIS[issue['reason']]}"
                self.feedback.set(error or hint or "更新於 " + datetime.now().strftime("%H:%M:%S"))
            else:
                self.status.set("狀態未知")
                for field in self.fields.values():
                    field.set("無法確認")
                self.can_start = False
                self.can_recover = False
                self.can_restore = (GUARD / "state.json").is_file() and (GUARD / "Restore.ps1").is_file()
                self.feedback.set(error)
            self.controls()
            if mode is not None:
                self.power_changed(True)
            if mode is not None and error:
                messagebox.showerror(TITLE, error, parent=self.root)
            self.timer = self.root.after(15000, self.query)
        self.root.after(120, self.drain)

if __name__ == "__main__":
    from vm_manager import main

    main()
