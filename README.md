# 新加坡 Claude VM｜Windows 連線工具

這個套件連到現有的 **claude-code-sg**（Google Cloud 新加坡區）。Windows 用 Google IAP／SSH 連線，Claude Desktop 和專案執行都在 Ubuntu VM 上。

## 在另一台電腦開始

1. 將下載的 ZIP 完整解壓到資料夾。
2. 在 Windows 10／11 x64 雙擊 **Claude-VM-Manager.cmd**。電腦需要能上網，並啟用 Windows 的 **OpenSSH Client** 選用功能。
3. 第一次開啟會準備 Google Cloud CLI 與 Python（已有相容版本就沿用），並請你在瀏覽器登入**原本管理這台 VM 的 Google Cloud 帳號**。
4. 管理面板出現後，按 **啟動並連線**。它會開啟 VM 裡的 Claude Desktop，再用 Windows 瀏覽器顯示遠端畫面。按 **關閉雲端** 可停機。

## 在 Windows 與 VM 之間傳檔

雙擊 **Claude-Project-Transfer.cmd**。選擇要上傳的專案資料夾，或從雲端清單下載一份更新後的副本。檔案經 IAP／SSH 在 Windows 與 VM 之間傳輸。

## 登入與費用

- Google Cloud 授權與這台電腦產生的 SSH 私鑰存放於 **%LOCALAPPDATA%\ClaudeSingaporeVM**。ZIP 和 GitHub 儲存庫內只有程式和 VM 的公開主機金鑰。
- 若第一次用了不同的 Google 帳號，可在命令提示字元進入套件資料夾，再執行 `Claude-VM-Manager.cmd reauth` 重新選擇帳號。
- Claude 登入、金鑰圈及倉頡都在原本的 Ubuntu VM 上。若出現 **Unlock Keyring**，該視窗需要的是 Ubuntu 金鑰圈的密碼。
- 管理面板在開啟時查詢狀態。按 **啟動並連線** 才會啟動一台目前已關閉的 VM，Google Cloud 按開機時間計費。
