"""Manage Taiwan VM power and Windows TUN from one window."""

import ctypes
import queue
import subprocess
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from TaiwanTunPanel import GUARD, Panel as TunPanel

from private_browser import (
    START_ACTIONS,
    STARTING_STATES,
    STOPPING_STATES,
    TAIWAN_VM,
    TAIWAN_ZONE,
    instance_status,
    read_taiwan_connection,
    set_instance_power,
)


TITLE = "台灣 VPS 控制面板"
BACKGROUND = "#f2f5f9"
INK = "#162338"
MUTED = "#46566e"
TEXT_FONT = ("Microsoft JhengHei UI", 10)
REFRESH_MS = 15000


def describe_state(state):
    if state in STARTING_STATES:
        return "啟動中", "#845313"
    if state in STOPPING_STATES:
        return "關機中" if state != "SUSPENDING" else "暫停中", "#845313"
    return {
        "RUNNING": ("已開機", "#08734f"),
        "TERMINATED": ("已關機", "#45556b"),
        "SUSPENDED": ("已暫停", "#845313"),
        "REPAIRING": ("維護中", "#845313"),
    }.get(state, (state or "查詢失敗", "#a3273b"))


def query_power(start=None):
    host, _, _, env, iap = read_taiwan_connection()
    if start is None:
        return instance_status(host, env, iap)
    return set_instance_power(host, env, iap, start=start)


class PowerPanel:
    def __init__(self, root, *, tun_busy, network_changed):
        self.root = root
        self.tun_busy = tun_busy
        self.network_changed = network_changed
        self.results = queue.Queue()
        self.pending = False
        self.changing = False
        self.vm_state = None
        self.refresh_timer = None
        self.state = tk.StringVar(value="查詢中")
        self.detail = tk.StringVar(value="正在讀取 Google Cloud 狀態…")

        frame = tk.Frame(root, bg=BACKGROUND, padx=18, pady=13)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="VM 電源", bg=BACKGROUND, fg=INK,
                 font=("Microsoft JhengHei UI", 13, "bold")).pack(anchor="w")
        tk.Label(frame, text=f"{TAIWAN_VM}  ·  {TAIWAN_ZONE}", bg=BACKGROUND,
                 fg=MUTED, font=TEXT_FONT).pack(anchor="w", pady=(4, 8))

        card = tk.Frame(frame, bg="#ffffff", padx=16, pady=12, highlightthickness=1,
                        highlightbackground="#dce4ed")
        card.pack(fill="x")
        self.status_label = tk.Label(card, textvariable=self.state, bg="#ffffff", fg=INK,
                                     font=("Microsoft JhengHei UI", 16, "bold"))
        self.status_label.pack(anchor="w")
        tk.Label(card, textvariable=self.detail, bg="#ffffff", fg=MUTED, font=TEXT_FONT,
                 justify="left", wraplength=356).pack(anchor="w", pady=(3, 0))

        actions = ttk.Frame(frame)
        style = ttk.Style(root)
        style.configure("Actions.TFrame", background=BACKGROUND)
        style.configure("Power.TButton", padding=(12, 7), font=TEXT_FONT)
        actions.configure(style="Actions.TFrame")
        actions.pack(fill="x", pady=(16, 9))
        self.start_button = ttk.Button(actions, text="開機", style="Power.TButton",
                                       command=lambda: self.submit(True))
        self.stop_button = ttk.Button(actions, text="關機", style="Power.TButton",
                                         command=self.confirm_stop)
        self.refresh_button = ttk.Button(actions, text="重新整理", style="Power.TButton",
                                         command=self.submit)
        self.start_button.pack(side="left", padx=(0, 8))
        self.stop_button.pack(side="left", padx=(0, 8))
        self.refresh_button.pack(side="right")
        tk.Label(frame, text="關機會中斷雲端工作，磁碟上的檔案會保留。", bg=BACKGROUND,
                 fg=MUTED, font=TEXT_FONT).pack(anchor="w")
        self.submit()

    def confirm_stop(self):
        if self.pending or self.tun_busy() or self.vm_state != "RUNNING":
            return
        prompt = "關機會中斷此 VM 上的工作與台灣代理。"
        if (GUARD / "state.json").is_file():
            prompt += "\n\n若斷線封鎖仍啟用，本機可能暫時無法上網。你仍可從本面板關閉全域 TUN。"
        if messagebox.askyesno("關閉台灣 VM", prompt + "\n\n確定關機？", parent=self.root):
            self.submit(False)

    def submit(self, start=None):
        if self.pending:
            return
        if start is not None and (self.tun_busy() or self.vm_state not in
                                  (START_ACTIONS if start else {"RUNNING"})):
            return
        if self.refresh_timer is not None:
            self.root.after_cancel(self.refresh_timer)
            self.refresh_timer = None
        self.pending = True
        self.changing = start is not None
        self.detail.set({None: "正在讀取 Google Cloud 狀態…",
                         True: "正在向 Google Cloud 發出開機指令…",
                         False: "正在向 Google Cloud 發出關機指令…"}[start])
        self.set_controls()
        if self.changing:
            self.network_changed(False)
        threading.Thread(target=self.run_query, args=(start,), daemon=True).start()
        self.root.after(150, self.receive)

    def run_query(self, start):
        try:
            self.results.put((query_power(start), None))
        except (OSError, RuntimeError, KeyError, ValueError, subprocess.SubprocessError) as error:
            self.results.put((None, error))

    def receive(self):
        try:
            state, error = self.results.get_nowait()
        except queue.Empty:
            self.root.after(150, self.receive)
            return
        changed = self.changing
        self.pending = self.changing = False
        self.vm_state = state
        label, color = describe_state(state)
        self.state.set(label)
        self.status_label.configure(fg=color)
        if error:
            first_line = str(error).splitlines()[0] if str(error) else ""
            self.detail.set(first_line or "無法讀取 VM 狀態，請重新整理。")
        else:
            updated_at = datetime.now().strftime("%H:%M:%S")
            self.detail.set(f"更新於 {updated_at}")
        self.set_controls()
        if changed:
            self.network_changed(True)
        self.refresh_timer = self.root.after(REFRESH_MS, self.submit)

    def set_controls(self):
        state = self.vm_state
        available = not (self.pending or self.tun_busy())
        self.start_button.configure(text="恢復" if state == "SUSPENDED" else "開機",
                                    state="normal" if available and state in START_ACTIONS else "disabled")
        self.stop_button.configure(state="normal" if available and state == "RUNNING" else "disabled")
        self.refresh_button.configure(state="disabled" if self.pending else "normal")


class ControlPanel:
    def __init__(self, root):
        self.root = root
        root.title(TITLE)
        root.configure(bg=BACKGROUND)
        tk.Label(root, text=TITLE, bg=BACKGROUND, fg=INK,
                 font=("Microsoft JhengHei UI", 17, "bold")).pack(anchor="w", padx=24, pady=(14, 3))
        power_area = tk.Frame(root, bg=BACKGROUND)
        power_area.pack(fill="x", padx=6)
        ttk.Separator(root).pack(fill="x", padx=24, pady=4)
        tun_area = tk.Frame(root, bg=BACKGROUND)
        tun_area.pack(fill="both", expand=True)
        self.power = PowerPanel(power_area, tun_busy=lambda: hasattr(self, "tun") and self.tun.switching,
                                network_changed=self.on_power_change)
        self.tun = TunPanel(tun_area, power_busy=lambda: self.power.changing,
                            power_changed=self.on_tun_change)
        root.update_idletasks()
        width = max(540, root.winfo_reqwidth())
        height = root.winfo_reqheight()
        root.minsize(width, height)
        root.geometry(f"{max(608, width)}x{height + 24}")
        root.protocol("WM_DELETE_WINDOW", self.close)

    def on_power_change(self, finished):
        self.tun.controls()
        if finished:
            self.tun.query()

    def on_tun_change(self, finished):
        self.power.set_controls()
        if finished:
            self.power.submit()

    def close(self):
        if self.power.changing or self.tun.switching:
            self.root.bell()
        else:
            self.root.destroy()


def main():
    api = ctypes.windll.kernel32
    api.CreateMutexW.restype = ctypes.c_void_p
    handle = api.CreateMutexW(None, False, "Local\\TaiwanVpsControlPanel")
    if not handle:
        raise ctypes.WinError()
    if api.GetLastError() == 183:
        user = ctypes.windll.user32
        user.FindWindowW.restype = ctypes.c_void_p
        window = user.FindWindowW(None, TITLE)
        if window:
            user.ShowWindow(ctypes.c_void_p(window), 9)
            user.SetForegroundWindow(ctypes.c_void_p(window))
        api.CloseHandle(ctypes.c_void_p(handle))
        return
    try:
        root = tk.Tk()
        ControlPanel(root)
        root.mainloop()
    finally:
        api.CloseHandle(ctypes.c_void_p(handle))


if __name__ == "__main__":
    main()
