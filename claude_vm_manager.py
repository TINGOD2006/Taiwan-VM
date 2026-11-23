"""Start, connect to and stop the existing Singapore VM."""

import msvcrt
import os
import queue
import shlex
import socket
import subprocess
import threading
import time
import tkinter as tk
import urllib.request
import winreg
from pathlib import Path
from tkinter import messagebox, ttk

from claude_transfer import DATA, IapTransfer, PROJECT, TransferError, VM, WORK, ZONE


DESKTOP_PORT = 17913
DESKTOP_URL = f"http://127.0.0.1:{DESKTOP_PORT}/vnc.html?autoconnect=true&resize=scale"
STATE_LABELS = {
    "RUNNING": "運作中", "TERMINATED": "已停止",
    "STAGING": "開機中", "PROVISIONING": "開機中",
    "STOPPING": "停機中", "SUSPENDING": "暫停中", "SUSPENDED": "已暫停",
}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def open_viewer():
    candidates = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as key:
                candidates.append(Path(winreg.QueryValue(key, None)))
        except OSError:
            continue
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        folder = os.environ.get(variable)
        if folder:
            candidates.append(Path(folder) / "Google/Chrome/Application/chrome.exe")
    for executable in candidates:
        if executable.is_file():
            subprocess.Popen([executable, "--new-window", DESKTOP_URL])
            return
    os.startfile(DESKTOP_URL)


class CloudManager:
    def __init__(self):
        self.connection = IapTransfer()
        self.tunnel = None
        self.log = DATA / "claude-vm-manager-tunnel.log"
        self.direct_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def compute(self, action, label, *arguments):
        return self.connection.run(
            self.connection.gcloud + [
                "compute", "instances", action, VM, f"--zone={ZONE}", f"--project={PROJECT}",
                "--quiet", *arguments,
            ],
            label, timeout=45,
        ).stdout

    def state(self):
        state = self.compute("describe", "查詢 VM 狀態", "--format=value(status)").decode().strip()
        if state not in STATE_LABELS:
            raise TransferError(f"目前 VM 處於 {state or '未知'} 狀態。")
        return state

    def wait_for(self, expectations, label, seconds=210):
        deadline = time.monotonic() + seconds
        state = "未知"
        while time.monotonic() < deadline:
            state = self.state()
            if state in expectations:
                return state
            time.sleep(3)
        raise TransferError(f"{label}等待逾時。Google Cloud 最近回報的狀態為 {state}。")

    def start_vm(self):
        state = self.state()
        if state in ("STOPPING", "SUSPENDING"):
            state = self.wait_for({"TERMINATED", "SUSPENDED"}, "等待前一次電源操作")
        if state == "TERMINATED":
            self.compute("start", "啟動 VM", "--async")
        elif state == "SUSPENDED":
            self.compute("resume", "恢復 VM", "--async")
        if state != "RUNNING":
            self.wait_for({"RUNNING"}, "啟動 VM")

    def stop_vm(self, report):
        state = self.state()
        if state in ("STAGING", "PROVISIONING", "SUSPENDING"):
            state = self.wait_for({"RUNNING", "TERMINATED", "SUSPENDED"}, "等待前一次電源操作")
        if state not in ("STOPPING", "TERMINATED"):
            self.compute("stop", "關閉 VM", "--async")
        if state != "TERMINATED":
            report("正在等待 Google Cloud 確認停機…")
            self.wait_for({"TERMINATED"}, "關閉 VM")
        self.close_own_tunnel()
        return "已停止（TERMINATED）"

    def ssh_args(self, *opts):
        return [self.connection.ssh, "-F", self.connection.config, *opts, VM]

    def close_own_tunnel(self):
        if self.tunnel is not None and self.tunnel.poll() is None:
            self.tunnel.terminate()
            self.tunnel.wait(timeout=8)
        self.tunnel = None

    def viewer_ready(self):
        try:
            with self.direct_http.open(DESKTOP_URL, timeout=3) as reply:
                return b"<title>noVNC</title>" in reply.read()
        except (OSError, ValueError):
            return False

    @staticmethod
    def port_occupied():
        try:
            with socket.create_connection(("127.0.0.1", DESKTOP_PORT), timeout=0.3):
                return True
        except OSError:
            return False

    def open_tunnel(self):
        if self.viewer_ready():
            return
        self.close_own_tunnel()
        for _ in range(12):
            if not self.port_occupied():
                break
            if self.viewer_ready():
                return
            time.sleep(1)
        else:
            raise TransferError("本機遠端桌面連接埠仍被舊連線占用。")

        # Retry SSH while the guest OS starts its SSH and desktop services.
        deadline = time.monotonic() + 75
        try:
            while time.monotonic() < deadline:
                with self.log.open("wb") as error_log:
                    self.tunnel = subprocess.Popen(
                        self.ssh_args("-N", "-T"),
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=error_log,
                        env=self.connection.env, creationflags=NO_WINDOW,
                    )
                while self.tunnel.poll() is None and time.monotonic() < deadline:
                    if self.viewer_ready():
                        return
                    time.sleep(1)
                if self.viewer_ready():
                    return
                time.sleep(2)
            detail = self.log.read_text(encoding="utf-8", errors="replace")[-1000:]
            raise TransferError(f"IAP 遠端桌面連線逾時。\n\n{detail}")
        except Exception:
            self.close_own_tunnel()
            raise

    def show_cloud_claude(self):
        script = (WORK / "focus-claude-cloud-desktop.sh").read_text(encoding="utf-8")
        command = shlex.join(["bash", "-c", script])
        result = self.connection.run(
            self.ssh_args("-o", "ClearAllForwardings=yes", "-T") + [command],
            "開啟雲端 Claude Desktop", timeout=65,
        )
        if b"CLAUDE_DESKTOP_VISIBLE" not in result.stdout:
            raise TransferError("雲端視窗尚未確認。")

    def start_and_connect(self, report, show_browser=True):
        report("正在啟動新加坡 VM…")
        self.start_vm()
        report("正在等待 IAP 遠端桌面…")
        self.connection.connect()
        self.open_tunnel()
        report("正在開啟雲端 Claude Desktop…")
        try:
            self.show_cloud_claude()
        except (TransferError, subprocess.TimeoutExpired) as error:
            if not show_browser:
                raise
            open_viewer()
            return f"遠端桌面已連線。雲端 Claude 視窗尚未就緒。\n{error}"
        if show_browser:
            open_viewer()
        return "已連線，Claude Desktop 已在 VM 開啟。"


class ManagerWindow:
    def __init__(self, root, manager):
        self.root = root
        self.manager = manager
        self.events = queue.Queue()
        self.busy = False
        root.title("新加坡 Claude VM 管理")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        content = ttk.Frame(root, padding=24)
        content.pack(fill="both", expand=True)
        ttk.Label(
            content, text="新加坡 Claude VM", font=("Microsoft JhengHei UI", 18, "bold")
        ).pack(anchor="w")
        ttk.Label(content, text=f"{VM}  ·  {ZONE}").pack(anchor="w", pady=(4, 18))

        self.state = tk.StringVar(value="查詢中")
        ttk.Label(content, textvariable=self.state, font=("Microsoft JhengHei UI", 12, "bold")).pack(anchor="w")
        buttons = ttk.Frame(content)
        buttons.pack(fill="x", pady=(12, 12))
        self.start_button = ttk.Button(buttons, text="啟動並連線", width=23, command=self.start)
        self.stop_button = ttk.Button(buttons, text="關閉雲端", width=23, command=self.stop)
        self.start_button.pack(side="left", padx=(0, 8), ipady=8)
        self.stop_button.pack(side="left", ipady=8)
        self.progress = ttk.Progressbar(content, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 8))
        self.message = tk.StringVar(value="啟動後會自動在瀏覽器顯示雲端桌面。")
        ttk.Label(content, textvariable=self.message, wraplength=425, width=56).pack(anchor="w")
        self.root.after(100, self.poll)
        self.root.after(150, self.refresh)

    def update_buttons(self):
        mode = "disabled" if self.busy else "normal"
        self.start_button.configure(state=mode)
        self.stop_button.configure(state=mode)

    def execute(self, action, fallback, working, show_errors=True):
        if self.busy:
            return
        self.busy = True
        self.update_buttons()
        self.progress.start(12)
        if working:
            self.message.set(working)

        def worker():
            status = fallback
            try:
                message, status = action(lambda text: self.events.put(("progress", text)))
                self.events.put(("done", message, status))
            except Exception as error:
                try:
                    status = STATE_LABELS[self.manager.state()]
                except Exception:
                    status = "狀態未確認"
                self.events.put(("error" if show_errors else "status-error", str(error), status))

        threading.Thread(target=worker, daemon=True).start()

    def refresh(self):
        if not self.busy:
            self.execute(
                lambda _report: (None, STATE_LABELS[self.manager.state()]),
                "查詢中", None, show_errors=False,
            )
        self.root.after(20000, self.refresh)

    def start(self):
        self.state.set("啟動／連線中")
        self.execute(
            lambda report: (self.manager.start_and_connect(report), "運作中"),
            "啟動／連線中", "正在啟動並連線…",
        )

    def stop(self):
        self.state.set("停機中")
        self.execute(
            lambda report: (self.manager.stop_vm(report), "已停止"),
            "停機中", "正在關閉雲端…",
        )

    def poll(self):
        while not self.events.empty():
            kind, *data = self.events.get()
            if kind == "progress":
                self.message.set(data[0])
                continue
            self.busy = False
            self.progress.stop()
            self.update_buttons()
            message, status = data
            self.state.set(status)
            if message and kind != "status-error":
                self.message.set(message if kind == "done" else "操作未完成。")
            if kind == "error":
                messagebox.showerror("Claude VM 管理", message, parent=self.root)
        self.root.after(100, self.poll)

    def close(self):
        if self.busy:
            messagebox.showinfo("Claude VM 管理", "請等待目前操作完成。", parent=self.root)
        else:
            self.root.destroy()


def main():
    root = tk.Tk()
    root.option_add("*Font", ("Microsoft JhengHei UI", 10))
    with (DATA / "claude-vm-manager.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            root.withdraw()
            messagebox.showinfo("Claude VM 管理", "管理面板已經開啟。", parent=root)
            root.destroy()
            return
        ManagerWindow(root, CloudManager())
        root.mainloop()


if __name__ == "__main__":
    main()
