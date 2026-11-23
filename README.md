# Claude Code 專用 Brave

`Launch-Claude.cmd` 在 Windows 開啟獨立 Brave，瀏覽 `https://claude.ai/code`。Brave 只使用本機 `127.0.0.1:17915` 的 SOCKS5 代理，OpenSSH 透過 Google IAP 接到新加坡 VM。`Remote-Claude-Code.cmd` 則開啟 VM 上的 `tmux`，Claude Code CLI 在該 VM 中工作。

## 首次設定

需要 Windows 10／11 x64、Python 3.11 以上（可從命令列執行 `python`）、Windows OpenSSH Client，以及有既有新加坡 VM 的 IAP 與 OS Login 權限的 Google Cloud 帳號。

1. 執行 `Setup-Claude.cmd`。它會準備專用 Brave 和 Google Cloud CLI、從官方下載後核對 SHA-256，並在這台電腦建立連線設定。必要時會請你登入 Google Cloud。切換 Google 帳號時，可以執行 `Setup-Claude.cmd reauth`。
2. 在系統管理員終端切到此資料夾，執行 `python private_browser.py install-firewall`，安裝只套用到專用 Brave 執行檔的規則。
3. 開啟 `Launch-Claude.cmd`，用專用 Brave 登入 Claude 帳號。可以把此 `.cmd` 的捷徑放到桌面。

## 從網頁使用 VM 上的 Claude Code

1. 開啟 `Remote-Claude-Code.cmd`，在既有 VM 的測試專案執行 `~/.local/bin/claude auth login`。把 CLI 顯示的授權網址開在專用 Brave，使用與網頁相同且支援 [Remote Control](https://code.claude.com/docs/en/remote-control#requirements) 的 Claude 訂閱帳號授權。
2. 在同一個終端執行 `~/.local/bin/claude rc --name "Singapore Claude Code" --spawn session`，確認 Remote Control 和測試專案信任提示。從 `claude.ai/code` 的工作階段列表開啟它。

要讓工作繼續執行，可按 `Ctrl+B` 後按 `D`，從 `tmux` 分離。重開 `Remote-Claude-Code.cmd` 可以接回終端。關閉 Brave 會關閉瀏覽器代理隧道。

啟動器使用 `%LOCALAPPDATA%\ClaudeCodePrivateBrowser\browser\brave.exe`，資料在同一資料夾的 `profile` 下。防火牆規則針對這個執行檔封鎖對外的 IPv4 和 IPv6 單播連線，啟動前會檢查規則和代理。可用 `python private_browser.py verify-route` 做出口與斷線測試。更新專用 Brave 時請從 Brave 官方發行頁取得較新的 Windows ZIP，驗證雜湊後維持同一執行檔路徑。

Google Cloud 憑證、SSH 私鑰、Brave 設定檔及首次設定產生的 `connection.json` 僅保存在這台電腦。儲存庫內的 `known-hosts` 是用來確認 VM 身分的公開主機金鑰。
