"""Manage the power state of the configured Taiwan VM."""

import queue
import subprocess
import threading
import tkinter as tk
from datetime import datetime
from tkinter import ttk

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


TITLE = "台灣 VM 電源管理"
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
    def __init__(self, root):
        self.root = root
        self.results = queue.Queue()
        self.pending = False
        self.refresh_timer = None
        self.state = tk.StringVar(value="查詢中")
        self.detail = tk.StringVar(value="正在讀取 Google Cloud 狀態…")

        root.title(TITLE)
        root.configure(bg=BACKGROUND)
        root.geometry("480x316")
        root.minsize(448, 316)

        frame = tk.Frame(root, bg=BACKGROUND, padx=24, pady=22)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text=TITLE, bg=BACKGROUND, fg=INK,
                 font=("Microsoft JhengHei UI", 16, "bold")).pack(anchor="w")
        tk.Label(frame, text=f"{TAIWAN_VM}  ·  {TAIWAN_ZONE}", bg=BACKGROUND,
                 fg=MUTED, font=TEXT_FONT).pack(anchor="w", pady=(4, 16))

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
                                      command=lambda: self.submit(False))
        self.refresh_button = ttk.Button(actions, text="重新整理", style="Power.TButton",
                                         command=self.submit)
        self.start_button.pack(side="left", padx=(0, 8))
        self.stop_button.pack(side="left", padx=(0, 8))
        self.refresh_button.pack(side="right")
        tk.Label(frame, text="關機會中斷雲端工作，磁碟上的檔案會保留。", bg=BACKGROUND,
                 fg=MUTED, font=TEXT_FONT).pack(anchor="w")
        self.submit()

    def submit(self, start=None):
        if self.pending:
            return
        if self.refresh_timer is not None:
            self.root.after_cancel(self.refresh_timer)
            self.refresh_timer = None
        self.pending = True
        self.detail.set({None: "正在讀取 Google Cloud 狀態…",
                         True: "正在向 Google Cloud 發出開機指令…",
                         False: "正在向 Google Cloud 發出關機指令…"}[start])
        self.set_controls(None)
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
        self.pending = False
        label, color = describe_state(state)
        self.state.set(label)
        self.status_label.configure(fg=color)
        if error:
            first_line = str(error).splitlines()[0] if str(error) else ""
            self.detail.set(first_line or "無法讀取 VM 狀態，請重新整理。")
        else:
            updated_at = datetime.now().strftime("%H:%M:%S")
            self.detail.set(f"更新於 {updated_at}")
        self.set_controls(state)
        self.refresh_timer = self.root.after(REFRESH_MS, self.submit)

    def set_controls(self, state):
        self.start_button.configure(text="恢復" if state == "SUSPENDED" else "開機",
                                    state="normal" if state in START_ACTIONS else "disabled")
        self.stop_button.configure(state="normal" if state == "RUNNING" else "disabled")
        self.refresh_button.configure(state="disabled" if self.pending else "normal")


def main():
    root = tk.Tk()
    PowerPanel(root)
    root.mainloop()


if __name__ == "__main__":
    main()
