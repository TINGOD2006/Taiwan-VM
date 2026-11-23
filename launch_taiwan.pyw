"""Open the Taiwan Claude shortcut without a console window."""

import ctypes
import subprocess

from private_browser import BrowserAlreadyRunning, launch


if __name__ == "__main__":
    try:
        launch(start_without_prompt=True)
    except BrowserAlreadyRunning:
        pass
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        ctypes.windll.user32.MessageBoxW(None, str(error), "無法開啟台灣 Claude Code", 0x10)
