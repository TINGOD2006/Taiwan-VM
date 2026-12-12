# 台灣 VPS Windows 客戶端

`Launch-Claude.cmd` 在 Windows 開啟獨立 Brave，瀏覽 `https://claude.ai/code`。Brave 只使用本機 `127.0.0.1:17915` 的 SOCKS5 代理，OpenSSH 透過 Google IAP 接到台灣 VM。`Remote-Claude-Code.cmd` 則開啟 VM 上的 `tmux`，Claude Code CLI 在該 VM 中工作。

| Windows 入口 | 用途 |
| --- | --- |
| `Setup-Taiwan-TUN.cmd` | 新電腦首次安裝全域 TUN、準備 Google Cloud 連線並開啟控制面板。 |
| `Launch-Taiwan-Claude.cmd` | 開啟 Claude 專用 Brave，連線走台灣 VM。 |
| `Manage-Taiwan-VM.cmd` 或 `Manage-Taiwan-TUN.cmd` | 在同一面板開關 VM 與全域 TUN，並查看路由、斷線封鎖及系統代理。 |

## 新電腦首次使用全域 TUN

在 Windows 10／11 x64 上，用可批准 UAC 的帳戶操作。先安裝 Python 3.11 以上（含 Tk，並加入 PATH），啟用 Windows OpenSSH Client。要準備有權管理現有 VM 的 Google Cloud 帳戶，並透過私人管道取得自己的 VLESS／REALITY 節點。

1. 下載本儲存庫的 ZIP，完整解壓到固定的可寫入資料夾，雙擊 `Setup-Taiwan-TUN.cmd`。它會驗證並準備 Google Cloud CLI，建立本機 SSH 金鑰和 `connection.json`，登入 Google Cloud 後開啟面板。只使用 TUN 可跳過下方的 Brave 設定。
2. 已開啟的 v2rayN 會沿用。若未開啟，設定程式會從官方下載並核對 v2rayN 7.25.6 x64 含核心版本，放在 `%LOCALAPPDATA%\ClaudeCodePrivateBrowser\v2rayN-7.25.6`。之後可從此處啟動 `v2rayN.exe`。
3. 由面板確認台灣 VM 已開機。將自己的節點匯入 v2rayN，設為使用中的伺服器，選擇「全域」路由。節點需使用此 VM 公網 IPv4 和 TCP 443。先中斷 Surfshark，並讓 v2rayN 的 TUN 開關保持關閉。
4. 按面板的「啟用全域 TUN」並批准 UAC。首次驗證會短暫中斷連線。看到「台灣出口已驗證」和「斷線封鎖已啟用」後即可使用。日常使用請開 `Manage-Taiwan-TUN.cmd`。

若舊版已啟用斷線封鎖，先關閉舊面板，再從新版開啟面板，按「更新自動重連」或「啟用自動重連」並批准 UAC。更新完成後確認「線路診斷」顯示新的測量結果。重新下載後若缺少本機連線設定，請在這台電腦重新執行設定程式。切換帳戶可執行 `Setup-Taiwan-TUN.cmd reauth`。

## Claude 專用 Brave 首次設定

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

「線路診斷」顯示實體網路類型、到 VM 的 TCP 443 握手時間和經 TUN 取得 HTTPS 回覆的耗時。兩種測量涵蓋的路徑不同。檢查主站失敗時會改用 AWS 和另一個 Cloudflare 網域比對 VM 出口。若回傳出口不符，會停止此次恢復並保留封鎖。若 VM 的 TCP 443 連續兩次無法連上，會等下一輪再查，避免重複重啟本機代理。

排程會記錄最近的異常，協助區分實體閘道、VM 連線、本機代理埠、TUN 和疑似 DNS 問題。每分鐘的摘要位於 %ProgramFiles%\TaiwanVpsGuard\link-health.jsonl，達 2 MiB 時輪替並保留上一份。摘要不含 IP、節點金鑰或網站內容。

面板先比對 Google Cloud 公網 IPv4 與選中的節點。它依本機網卡和閘道選路，優先選有線網路，保留既有的 VM 專用路由。自行新增的單一 VM 路由會在換網路或登入後重新檢查。TUN 使用 gVisor、MTU 1280、自動及嚴格路由。Windows 防火牆透過三條規則封鎖實體網卡直連、公網 IPv6 和非 TUN 來源的公網 IPv4。VM 端點和本機回環是例外。

工作排程器的 `TaiwanVpsGuard-AutoCheck` 在登入及每分鐘檢查一次。面板關閉後仍有效。出口檢查連續三次連線失敗才會重連。TUN 路由消失會先等待六秒再確認。恢復失敗時維持封鎖，重試間隔最長五分鐘。若節點、網卡保護或程式雜湊不符，會暫停自動重啟。檢查 `%ProgramFiles%\TaiwanVpsGuard\status.log`，確認設定或更新來源後，從面板關閉再重新啟用。

要停止自動重連並解除封鎖，請按「關閉全域 TUN」，單獨退出 v2rayN 會觸發重連。面板無法開啟時，執行 `Restore-Taiwan-VPS-Network.cmd`。解除封鎖後若需完全直連，再從 v2rayN 選「系統代理 → 清除系統代理」。每台電腦的排程、防火牆、節點及登入資料皆獨立。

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
