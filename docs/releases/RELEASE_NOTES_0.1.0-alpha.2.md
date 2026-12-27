# PADOS 0.1.0-alpha.2

[中文](#中文) · [English](#english) · Every change in detail: [CHANGELOG](../../CHANGELOG.md)

Status: candidate, not published. The date and the SHA-256 of the files are entered when the owner publishes it.

## 中文

這是試用版。請不要把唯一一份重要資料只放在 PADOS 裡，並定期備份。

### 這一版可以做什麼

- **安裝**：一個 Windows 安裝檔，或免安裝的 ZIP。不需要系統管理員權限，也不需要先安裝 Python、Node.js 或 PostgreSQL。更新前會先備份，失敗會自動退回。
- **專案**：目標、任務與相依關係、工作地圖、排程、「今天」總覽與進度。
- **知識**：匯入 PDF、Word、Excel、CSV、Markdown、HTML、JSON、圖片與 DXF 圖面，可以匯入整個資料夾。搜尋結果能回到原文的位置。安裝選用的本機模型後，也能依意思搜尋。
- **AI**：使用本機的 Ollama 或 llama.cpp，或您自己設定的雲端與企業服務。模型要先量測並由您授權才能用於工作。對話與工作會記錄用量；無法得知的費用會標示為未知。
- **工作請求**：摘要、比較、8D 與 A3 報告、資料分析與圖表、Word／Excel／PowerPoint 檔、程式碼導覽等。每件工作先由您核准，結果也由您決定是否接受。
- **開發工廠**：讓 Claude Code 或 Codex 在程式碼的副本上依計畫工作，並在沙箱內檢查。它只會建立草稿，不會合併。
- **手機與第二台電腦**：可以從手機查看並送出草稿，也可以把摘要工作交給另一台電腦。

### 安裝或更新前請先知道

- 安裝檔**沒有數位簽章**，Windows 會顯示警告。請先比對 SHA-256。
- 請以一般方式啟動，不要「以系統管理員身分執行」。
- 圖片與掃描 PDF 的文字辨識需要另外安裝 Tesseract；中文還需要它的繁體中文語言檔。
- 從較舊的版本更新時，資料會轉換成新格式。PADOS 會先問您並做備份。
- 備份不包含金鑰與密碼；在另一台電腦還原後要重新輸入。加密備份的通行碼遺失後無法救回。

### 已知限制

- 未加密的備份放在 USB 隨身碟（FAT／exFAT）或共用磁碟時，能開啟該位置的人都讀得到。請改用 `pados backup --encrypt`。
- 備份不能直接移到網路磁碟；請自行複製，再用 `pados backup --verify 位置` 檢查。
- 舊版留下、無法確認來源的暫存檔不會自動刪除。`pados doctor` 會列出找到的項目，由您決定。
- 以前新增的雲端連線要重新新增一次，才會檢查對方是否為公開位址。
- 已經送到雲端的問題無法收回，即使之後按了取消。

### 尚未在真實環境驗證

- 兩台實體電腦、真實手機、實體安全金鑰與 Windows Hello
- Entra ID、Google 登入與企業閘道
- 在真實的 GitHub 儲存庫讀取 issue 與建立 pull request
- 真正掃描的文件，以及由 CAD 軟體產生的 DXF 檔
- macOS

安裝說明：[在 Windows 上安裝 PADOS](../install/WINDOWS_INSTALLER.zh-TW.md) · 問題排除：[Troubleshooting](../install/TROUBLESHOOTING.md)

## English

This is a version for trying out. Do not keep the only copy of important data in PADOS, and make backups.

### What it does

- **Installation:** one setup program for Windows, or a portable ZIP. No administrator rights, Python, Node.js or PostgreSQL needed. An update makes a backup
  first and goes back by itself when it fails.
- **Projects:** goals, tasks and their dependencies, the work map, schedules, the page Today and progress.
- **Knowledge:** import PDF, Word, Excel, CSV, Markdown, HTML, JSON, pictures and DXF drawings, also whole folders. A search result leads back to its place in
  the text. With an optional local model the search also works by meaning.
- **AI:** Ollama or llama.cpp on this computer, or the cloud and company services that you set up. A model is measured, and authorized by you, before it is used
  for work. Usage is recorded; a cost that is not known is shown as unknown.
- **Work requests:** summaries, comparisons, 8D and A3 reports, data analysis and charts, Word, Excel and PowerPoint files, code navigation and more. You approve
  each piece of work before it runs and decide about its result.
- **Development factory:** Claude Code or Codex work by a plan on a copy of the code, which is checked in a sandbox. It makes drafts and never merges.
- **Phone and second computer:** look at work and send drafts from a phone; give summaries to another computer.

### Before you install or update

- The setup is **not signed**, so Windows shows a warning. Compare the SHA-256 first.
- Start it in the normal way, not as administrator.
- Reading text in pictures and scanned PDF files needs Tesseract, which you install yourself, and for Chinese its Traditional Chinese language file.
- An update from an older version converts the data. PADOS asks first and makes a backup.
- Backups hold no keys and passwords; enter them again after a restore on another computer. A lost passphrase of an encrypted backup cannot be recovered.

### Known limits

- A backup that is not encrypted can be read by everybody who can open its place, on a USB stick (FAT, exFAT) or a shared disk. Use `pados backup --encrypt`.
- A backup cannot be moved to a network drive. Copy it yourself, then check it with `pados backup --verify PLACE`.
- Temporary files of earlier versions whose origin is not proven are not deleted. `pados doctor` names what it finds, and you decide.
- A cloud connection from an earlier version is checked for a public address only after you add it again.
- A question that has left for the cloud cannot be taken back by a cancel.

All of them: [residual register](../audits/PADOS_OPERABILITY_RESIDUAL_REGISTER.md#known-limits-after-the-code-reviews-of-2026-12-26-and-2026-12-27)

### Not validated in the real world yet

- Two real computers, a real phone, physical security keys and Windows Hello
- Entra ID, Google sign-in and a company gateway
- Reading issues and opening pull requests in a real GitHub repository
- Documents from a real scanner, and DXF files from a CAD program
- macOS

Installation: [Install PADOS on Windows](../install/WINDOWS_INSTALLER.md) · [Troubleshooting](../install/TROUBLESHOOTING.md)
