"""Windows project transfer client for the existing IAP connection."""

import base64
import json
import os
import queue
import re
import shlex
import subprocess
import tempfile
import threading
import tkinter as tk
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from claude_transfer_archive import PROJECT_ID, pack_project, unpack_project


WORK = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CLAUDE_VM_CLIENT_DATA", WORK)).resolve()
PROJECT = "project-5d9d62e9-939f-44f3-92e"
VM = "claude-code-sg"
ZONE = "asia-southeast1-b"
VM_CONSOLE = (
    f"https://console.cloud.google.com/compute/instancesDetail/zones/{ZONE}"
    f"/instances/{VM}?project={PROJECT}"
)


class TransferError(Exception):
    pass


class IapTransfer:
    def __init__(self):
        sdk = DATA / "google-cloud-sdk"
        self.gcloud = [sdk / "platform/bundledpython/python.exe", "-S", sdk / "lib/gcloud.py"]
        self.ssh = Path(os.environ["SystemRoot"]) / "System32/OpenSSH/ssh.exe"
        self.config = DATA / "claude-desktop-ssh.conf"
        self.public_key = DATA / "claude-sg-ssh.pub"
        self.env = os.environ.copy()
        self.env["CLOUDSDK_CONFIG"] = str(DATA / "gcloud-config")
        self.env["CLOUDSDK_CORE_DISABLE_USAGE_REPORTING"] = "true"
        self.remote_source = "\n".join(
            (WORK / name).read_text(encoding="utf-8")
            for name in ("claude_transfer_archive.py", "claude_transfer_remote.py")
        )

    def run(self, command, label, *, stdin=None, stdout=subprocess.PIPE, timeout=None):
        result = subprocess.run(
            command, stdin=stdin if stdin is not None else subprocess.DEVNULL,
            stdout=stdout, stderr=subprocess.PIPE, env=self.env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=timeout,
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise TransferError(f"{label}失敗\n\n{detail[-1800:]}")
        return result

    def connect(self):
        if not self.config.is_file() or not self.public_key.is_file():
            raise TransferError("找不到現有 IAP 連線設定。請先開啟原有的遠端桌面啟動器。")
        status = self.run(
            self.gcloud + [
                "compute", "instances", "describe", VM, f"--zone={ZONE}",
                f"--project={PROJECT}", "--format=value(status)", "--quiet",
            ], "讀取 VM 狀態", timeout=45,
        ).stdout.strip()
        if status != b"RUNNING":
            raise TransferError("新加坡 VM 尚未開機。請在 Google Cloud 啟動 VM，再回來傳輸。")
        self.run(
            self.gcloud + [
                "compute", "os-login", "ssh-keys", "add", f"--key-file={self.public_key}",
                "--ttl=8h", f"--project={PROJECT}", "--quiet", "--format=none",
            ], "授權 IAP SSH 金鑰", timeout=45,
        )

    def remote(self, operation, args=(), **options):
        command = shlex.join(["python3", "-c", self.remote_source, operation, *args])
        return self.run(
            [self.ssh, "-F", self.config, "-o", "ClearAllForwardings=yes", "-T", VM, command],
            "IAP 檔案傳輸", **options,
        )

    def list_projects(self, report):
        self.connect()
        projects = json.loads(self.remote("list", timeout=45).stdout)
        for project in projects:
            if not PROJECT_ID.fullmatch(project["id"]) or not isinstance(project["name"], str):
                raise TransferError("雲端專案清單格式不正確。")
        return projects

    def upload(self, folder, report):
        self.connect()
        report("正在打包選取的專案…")
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", folder.name).strip("_-")[:48] or "project"
        project_id = f"{slug}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"
        encoded_name = base64.urlsafe_b64encode(folder.name.encode("utf-8")).decode("ascii")
        with tempfile.TemporaryFile() as archive:
            skipped = pack_project(folder, archive)
            archive.seek(0)
            report("正在透過 IAP 上傳…")
            self.remote("upload", (project_id, encoded_name), stdin=archive)
        return {"id": project_id, "name": folder.name}, skipped

    def download(self, project, destination, report):
        project_id = project["id"]
        if not PROJECT_ID.fullmatch(project_id):
            raise TransferError("無法辨識所選的雲端專案。")
        self.connect()
        report("正在下載 VM 上的專案…")
        target = destination / f"{project_id}-download-{uuid.uuid4().hex[:8]}"
        with tempfile.TemporaryDirectory(prefix=".claude-transfer-", dir=destination) as temp:
            staging = Path(temp)
            archive_path = staging / "project.zip"
            with archive_path.open("xb") as archive:
                result = self.remote("download", (project_id,), stdout=archive)
            report("正在解開並檢查下載的專案…")
            tree = staging / "project"
            tree.mkdir()
            unpack_project(archive_path, tree)
            tree.rename(target)
        match = re.search(rb"(?m)^CLAUDE_TRANSFER_SKIPPED=(\d+)\r?$", result.stderr)
        return target, int(match.group(1)) if match else 0


def cloud_path(project_id):
    return f"~/ClaudeTransfers/{project_id}/project"


class TransferWindow:
    def __init__(self, root, transfer):
        self.root = root
        self.transfer = transfer
        self.events = queue.Queue()
        self.projects = {}
        self.busy = False
        root.title("Claude 專案傳輸")
        root.geometry("870x425")
        root.minsize(660, 350)
        root.protocol("WM_DELETE_WINDOW", self.close)

        main = ttk.Frame(root, padding=18)
        main.pack(fill="both", expand=True)
        ttk.Label(main, text="新加坡 VM 專案", font=("Microsoft JhengHei UI", 16, "bold")).pack(anchor="w")
        ttk.Label(
            main, text="透過 Google IAP 傳輸 · 下載會建立一份新的專案副本",
        ).pack(anchor="w", pady=(5, 12))

        toolbar = ttk.Frame(main)
        toolbar.pack(fill="x", pady=(0, 8))
        self.upload_button = ttk.Button(toolbar, text="上傳專案…", command=self.choose_upload)
        self.refresh_button = ttk.Button(toolbar, text="更新雲端清單", command=self.refresh)
        self.download_button = ttk.Button(toolbar, text="下載所選專案…", command=self.choose_download)
        for button in (self.upload_button, self.refresh_button, self.download_button):
            button.pack(side="left", padx=(0, 6))
        ttk.Button(toolbar, text="開啟 VM 控制台", command=lambda: webbrowser.open(VM_CONSOLE)).pack(side="right")

        listing = ttk.Frame(main)
        listing.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(listing, columns=("name", "path"), show="headings", selectmode="browse")
        self.tree.heading("name", text="專案")
        self.tree.heading("path", text="VM 上的工作目錄")
        self.tree.column("name", width=170)
        self.tree.column("path", width=610)
        self.tree.pack(side="left", expand=True, fill="both")
        scrollbar = ttk.Scrollbar(listing, orient="vertical", command=self.tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.bind("<<TreeviewSelect>>", self.update_buttons)

        self.path = tk.StringVar()
        ttk.Entry(main, textvariable=self.path, state="readonly").pack(fill="x", pady=(8, 4))
        self.status = tk.StringVar(value="選擇本機資料夾上傳，或更新清單查看雲端專案。")
        ttk.Label(main, textvariable=self.status, wraplength=800).pack(fill="x", pady=(4, 5))
        self.progress = ttk.Progressbar(main, mode="indeterminate")
        self.progress.pack(fill="x")
        self.root.after(100, self.poll)
        self.update_buttons()

    def update_buttons(self, _event=None):
        selected = self.tree.selection()
        self.path.set(cloud_path(selected[0]) if selected else "")
        for button in (self.upload_button, self.refresh_button):
            button.configure(state="disabled" if self.busy else "normal")
        self.download_button.configure(state="normal" if selected and not self.busy else "disabled")

    def start(self, working, task, completed):
        self.busy = True
        self.status.set(working)
        self.progress.start(12)
        self.update_buttons()

        def worker():
            try:
                result = task(lambda status: self.events.put(("status", status)))
                self.events.put(("done", completed, result))
            except Exception as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        while not self.events.empty():
            kind, *values = self.events.get()
            if kind == "status":
                self.status.set(values[0])
                continue
            self.busy = False
            self.progress.stop()
            self.update_buttons()
            if kind == "done":
                callback, result = values
                callback(result)
            else:
                self.status.set("傳輸未完成。")
                messagebox.showerror("Claude 專案傳輸", values[0], parent=self.root)
        self.root.after(100, self.poll)

    def add_project(self, project):
        project_id = project["id"]
        self.projects[project_id] = project
        self.tree.insert("", "end", iid=project_id, values=(project["name"], cloud_path(project_id)))

    def refresh(self):
        def display(projects):
            self.tree.delete(*self.tree.get_children())
            self.projects.clear()
            for project in projects:
                self.add_project(project)
            self.update_buttons()
            self.status.set(f"雲端有 {len(projects)} 個專案。")

        self.start("正在讀取雲端專案…", self.transfer.list_projects, display)

    def choose_upload(self):
        path = filedialog.askdirectory(title="選擇要上傳的專案資料夾", parent=self.root, mustexist=True)
        if not path:
            return
        folder = Path(path).resolve()
        if folder == folder.parent:
            messagebox.showerror("選擇專案", "請選擇專案資料夾。", parent=self.root)
            return

        def uploaded(result):
            project, skipped = result
            self.add_project(project)
            self.tree.selection_set(project["id"])
            self.tree.see(project["id"])
            self.update_buttons()
            note = f" 跳過 {skipped} 個連結或特殊項目。" if skipped else ""
            self.status.set(f"上傳完成。可在 VM 開啟所選的工作目錄。{note}")

        self.start("正在連線到新加坡 VM…", lambda report: self.transfer.upload(folder, report), uploaded)

    def choose_download(self):
        selected = self.tree.selection()
        if not selected:
            return
        destination = filedialog.askdirectory(title="選擇下載副本要存放的位置", parent=self.root, mustexist=True)
        if not destination:
            return
        project = self.projects[selected[0]]

        def downloaded(result):
            path, skipped = result
            note = f"\n\n跳過 {skipped} 個連結或特殊項目。" if skipped else ""
            self.status.set(f"下載完成。{path}")
            if messagebox.askyesno("下載完成", f"{path}{note}\n\n要開啟下載資料夾嗎？", parent=self.root):
                os.startfile(path)

        self.start(
            "正在準備下載…",
            lambda report: self.transfer.download(project, Path(destination), report),
            downloaded,
        )

    def close(self):
        if self.busy:
            messagebox.showinfo("Claude 專案傳輸", "傳輸進行中，請等操作完成。", parent=self.root)
        else:
            self.root.destroy()


def main():
    root = tk.Tk()
    root.option_add("*Font", ("Microsoft JhengHei UI", 10))
    TransferWindow(root, IapTransfer())
    root.mainloop()


if __name__ == "__main__":
    main()
