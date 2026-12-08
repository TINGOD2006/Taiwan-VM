# 台灣 VPS Windows 客戶端

`Launch-Claude.cmd` 在 Windows 開啟獨立 Brave，瀏覽 `https://claude.ai/code`。Brave 只使用本機 `127.0.0.1:17915` 的 SOCKS5 代理，OpenSSH 透過 Google IAP 接到台灣 VM。`Remote-Claude-Code.cmd` 則開啟 VM 上的 `tmux`，Claude Code CLI 在該 VM 中工作。

| Windows 入口 | 用途 |
| --- | --- |
| `Launch-Taiwan-Claude.cmd` | 開啟 Claude 專用 Brave，連線走台灣 VM。 |
| `Manage-Taiwan-VM.cmd` 或 `Manage-Taiwan-TUN.cmd` | 在同一面板開關 VM 與全域 TUN，並查看路由、斷線封鎖及系統代理。 |

## 首次設定

需要 Windows 10／11 x64、Python 3.11 以上（可從命令列執行 `python`）、Windows OpenSSH Client，以及有既有台灣 VM 的 IAP 與 OS Login 權限的 Google Cloud 帳號。

1. 執行 `Setup-Claude.cmd`。它會準備專用 Brave 和 Google Cloud CLI、從官方下載後核對 SHA-256，並在這台電腦建立連線設定。必要時會請你登入 Google Cloud。切換 Google 帳號時，可以執行 `Setup-Claude.cmd reauth`。
2. 在系統管理員終端切到此資料夾，執行 `python private_browser.py install-firewall`，安裝只套用到專用 Brave 執行檔的規則。
3. 開啟 `Launch-Taiwan-Claude.cmd`，用專用 Brave 登入 Claude 帳號。

在另一台 Windows 電腦下載此儲存庫後，照上述步驟設定。用有權連入既有台灣 VM 的 Google Cloud 帳號登入。設定程式會在該台電腦產生 SSH 金鑰及連線設定。

從新加坡版更新時，重新執行 `Setup-Claude.cmd` 和第 2 步的防火牆安裝命令。首次設定會改用台灣 VM，既有的專用 Brave 設定檔可繼續使用。

## 開關台灣 VM

- `Launch-Taiwan-Claude.cmd` 會在背景啟動台灣 VM 並核對 IAP 代理及台灣出口，接著顯示一個 Claude Code 分頁。舊分頁的還原資料會備份在專用設定檔的 `SavedTabSessions` 資料夾。
- `Manage-Taiwan-VM.cmd` 會開啟台灣 VPS 控制面板。可在同一個視窗開關 VM、啟用或關閉 Windows 全域 TUN。也可從 `Manage-Taiwan-TUN.cmd` 開啟同一個面板。

可以把入口的 `.cmd` 捷徑放到 Windows 桌面。控制面板使用 Python 的 Tkinter，開關機需要 Google Cloud 帳號具有對該 VM 執行開關機的權限。

關機會中斷雲端正在執行的工作與台灣代理。若斷線封鎖仍啟用，可從同一個面板關閉全域 TUN，恢復本機網路。磁碟與已存檔案會保留。

## 全域 TUN 與斷線封鎖

1. 先完成首次設定並開啟台灣 VM。另一台 Windows 需使用自己的 Google Cloud 登入和 SSH 金鑰。
2. 安裝 [v2rayN Windows 含核心版本](https://github.com/2dust/v2rayN/releases)，匯入你自己的台灣 VLESS／REALITY 節點，選擇「全域」路由。使用台灣 VM 的公網 IPv4 和 TCP 443。開啟 v2rayN，讓 TUN 的自動路由與嚴格路由保持啟用。初次接手前，請先關閉 v2rayN 自行啟用的 TUN。
3. 開啟 `Manage-Taiwan-TUN.cmd`，按「啟用全域 TUN」。面板會從 Google Cloud 讀取 VM 的公網 IPv4，核對選中的節點後再要求 Windows 管理員授權。首輪測試會短暫中斷網路。測試成功後保留斷線封鎖，IPv4 從台灣 VPS 出口，公網 IPv6 封鎖。
4. 按「關閉全域 TUN」會還原原本的 v2rayN 模式並解除斷線封鎖。要完全使用原網路，再從 v2rayN 選「系統代理 → 清除系統代理」。面板無法開啟時，可執行 `Restore-Taiwan-VPS-Network.cmd`。操作紀錄在 `%ProgramFiles%\TaiwanVpsGuard\status.log`。

TUN 啟用期間請讓 v2rayN 在背景執行。若退出 v2rayN，斷線封鎖仍會生效。Claude Brave 的專用 IAP 代理可以獨立使用，開啟全域 TUN 後，本機其他程式的公網 IPv4 也會使用台灣節點。

## 從網頁使用 VM 上的 Claude Code

要在自己的台灣 VM 執行命令與存取專案檔案，先從 `Remote-Claude-Code.cmd` 連入 VM，再由 VM 啟動 Remote Control，並用它產生的連結開啟同一工作階段。一般網頁的「新增工作階段」可建立 Anthropic 託管的雲端工作階段。

1. 開啟 `Remote-Claude-Code.cmd`，在既有 VM 的測試專案執行 `~/.local/bin/claude auth login`。把 CLI 顯示的授權網址開在專用 Brave，使用與網頁相同且支援 [Remote Control](https://code.claude.com/docs/en/remote-control#requirements) 的 Claude 訂閱帳號授權。
2. 在同一個終端執行 `~/.local/bin/claude rc --name "Taiwan Claude Code" --spawn session`，確認 Remote Control 和測試專案信任提示。點開 VM 印出的工作階段連結。

雲端終端機驗證指定台灣 VM 的 SSH 主機金鑰，關閉本機指令與 SSH 轉發功能，並用獨立的 `tmux` 伺服器限制其行程透過 `sudo` 等方式取得額外權限。

`vm/sshd_config.d/00-claude-vm-hardening.conf` 記錄台灣 VM 上的 SSH 安全設定，供伺服器維護使用。Windows 客戶端連線只需完成上面的首次設定。

要讓工作繼續執行，可按 `Ctrl+B` 後按 `D`，從 `tmux` 分離。重開 `Remote-Claude-Code.cmd` 可以接回終端。關閉 Brave 會關閉瀏覽器代理隧道。隧道意外停止時，啟動器會限時重連並重新核對台灣出口 IP。若無法恢復驗證過的隧道，啟動器會關閉專用 Brave。

啟動器使用 `%LOCALAPPDATA%\ClaudeCodePrivateBrowser\browser\brave.exe`，資料在同一資料夾的 `profile` 下。防火牆規則針對這個執行檔封鎖對外的 IPv4 和 IPv6 單播連線及所有對外 UDP。啟動前會核對規則與 `connection.json` 指定的出口國家。使用台灣 VM 時，也會比對實際出口 IP 和 Google Cloud 指派給 VM 的外部 IP。舊版升級後請用系統管理員權限再執行一次安裝防火牆命令，讓 Windows 補上 UDP 規則。

專用 Brave 取消本機位址的代理例外，限制 WebRTC 的非代理 UDP，停用擴充功能與同步，並在啟動時封鎖網站定位和本機網路權限。專用設定檔使用繁體中文（台灣）語言偏好，台灣 VM 的出口檢查使用 `TW`。關閉專用 Brave 後可執行 `python private_browser.py verify-route`，測試出口與斷線，並檢查定位、語言、WebRTC 本機候選位址與時區可見性。更新專用 Brave 時請從官方發行頁取得較新的 Windows ZIP，驗證雜湊後維持同一執行檔路徑。

Brave 在 Windows 上執行。網站指令碼仍可讀取瀏覽器所提供的 Windows 時區及其他裝置訊號。Google Cloud 會接收本機發出的 IAP 與帳號驗證連線，Claude 帳號也可能帶有先前的地區資料。

Google Cloud 憑證、SSH 私鑰、VLESS 分享連結和 QR Code、Brave 設定檔及首次設定產生的 `connection.json` 僅保存在各台電腦。儲存庫內的 `known-hosts` 是用來確認 VM 身分的公開主機金鑰。
