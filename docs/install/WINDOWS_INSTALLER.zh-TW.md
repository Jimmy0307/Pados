# 在 Windows 上安裝 PADOS

[English](WINDOWS_INSTALLER.md)

一個檔案就能為您自己的 Windows 帳號安裝 PADOS。不需要系統管理員權限，也不需要先安裝 Node.js、Python 或 PostgreSQL。
PADOS 使用自己帶的版本，不會更動您電腦上原有的程式。

需要 64 位元的 Windows 10 或 11，程式約需 1 GB 可用空間，另外還要保留資料所需的空間與 2 GB 備用空間。

## 安裝

1. 取得 `PADOS-Setup-<版本>-x64.exe`，以及一起公布的 SHA-256 值。
2. **請先檢查檔案，因為它沒有數位簽章。** PADOS 目前沒有程式碼簽章憑證，所以 Windows 會顯示「Windows 已保護您的電腦」
   （SmartScreen），發行者為未知。這個訊息不代表檔案內容好或壞，要靠 SHA-256 判斷。在檔案所在的資料夾開啟「終端機」並比對：

   ```
   certutil -hashfile PADOS-Setup-<版本>-x64.exe SHA256
   ```

   值不同就刪除檔案。值相同才啟動檔案，選「其他資訊」，再選「仍要執行」。
3. 依照畫面操作。安裝程式會詢問資料夾，以及登入 Windows 時是否啟動 PADOS（預設為不啟動）。
   建議使用預設的資料夾。在您的使用者資料夾以外，安裝程式只接受直接位於本機磁碟下的新資料夾（例如 `D:\PADOS`），
   而且其他帳號必須無法更換它的上層資料夾。
4. 保留勾選「現在啟動 PADOS」。

如果電腦由公司或學校管理，SmartScreen 或其他規則可能禁止未簽章的程式。請詢問管理人員，不要繞過規則。

## 第一次啟動

瀏覽器會開啟一個頁面，顯示目前進度。第一次需要一到兩分鐘：PADOS 會建立自己的資料庫、密碼與設定。完成後頁面會自動切換到
PADOS，而且這個瀏覽器已經完成配對，不需要複製任何代碼。

資料夾由 PADOS 自己建立。如果該資料夾已存在，而且裡面有其他檔案，PADOS 不會更動任何內容，並顯示 `HOME_NOT_EMPTY`。

配對連結只能使用一次，五分鐘內有效。如果要使用這部電腦上的另一個瀏覽器，請先把它設為預設瀏覽器，再從開始功能表選「PADOS」；
或開啟「PADOS 終端機」，執行 `pados device pair`。

## 平常使用

| 開始功能表 | 作用 |
|---|---|
| PADOS | 需要時啟動 PADOS，並開啟頁面 |
| PADOS 狀態 | 顯示是否執行中、網址、版本與資料夾 |
| 停止 PADOS | 停止 PADOS 與它的資料庫。如果正在更新、備份或執行終端機指令，會稍候一下，然後拒絕停止 |
| PADOS 終端機 | 可以使用 `pados` 指令的視窗，例如 `pados doctor` |
| 解除安裝 PADOS | 請見下方說明 |

關閉瀏覽器後 PADOS 仍會執行。只有這部電腦能連到它。

## 安裝新版本

1. 執行新的安裝程式。它會停止 PADOS、更換程式，並保留您的資料。
2. 從開始功能表選「PADOS」。如果新版本會改變資料的格式，PADOS 會先詢問，然後做一份備份並重新讀取檢查，接著轉換資料，再試著啟動一次。
3. 如果轉換或試啟動失敗，PADOS 會用那份備份還原資料，並繼續使用原來的版本，頁面會顯示代碼。更新途中程式被強制結束或停電時也一樣：
   下次啟動 PADOS 會先還原資料。如果還原失敗（`UPDATE_NOT_UNDONE`，例如磁碟已滿），PADOS 不會啟動，會保留備份，並在下次啟動時再試。

之後想回到舊版本，請停止 PADOS，在 PADOS 終端機執行其中一個指令：

```
pados update --rollback
pados update --rollback --with-backup
```

第二個指令用於改變過資料的更新，它也會把資料庫還原到那次更新前的備份。之後新增的內容會留在另一個名稱的資料庫，但 PADOS 不再顯示。
更新時的備份放在 `%LOCALAPPDATA%\PADOS\backups`。PADOS 不會自動刪除，需要空間時請自行刪除舊的備份。

## 備份與還原

先停止 PADOS，再於 PADOS 終端機執行：

```
pados backup --to D:\Backups\pados-2026-12-24 --encrypt
pados restore --from D:\Backups\pados-2026-12-24 --activate
pados restore --switch-back
```

`restore --activate` 會把備份還原到新的資料庫與新的資料夾，然後改用它們。現有的資料不會被刪除，用 `--switch-back` 就能換回來。還原過好幾次時，`--switch-back --original` 會回到第一次還原前的資料。
如果那份資料是舊版本的格式，PADOS 下次啟動時會先詢問，並做好備份才轉換。
詳細說明：[備份與還原](../operations/BACKUP_RESTORE.md)。

## 金鑰與密碼

私有資料庫的密碼、控制權杖以及您儲存的金鑰，都放在 Windows 認證管理員（控制台 → 認證管理員 → Windows 認證），名稱以 `PADOS/` 開頭，
並以您的帳號加密。以您的帳號執行的程式都能讀取，這和其他使用認證管理員的程式一樣。

```
pados secret set OPENAI_API_KEY       會詢問內容，不會顯示
pados secret list                     只列出名稱
pados secret rotate database          更換私有資料庫的密碼
pados secret remove OPENAI_API_KEY
```

如果有相同名稱的環境變數，仍以環境變數優先。

## 用這部電腦的 Windows Hello 核准結果

接受結果需要一個已註冊的裝置。在 PADOS 終端機執行 `pados remote setup`，它會顯示一次存取碼，請妥善保存。
重新啟動 PADOS，開啟指令顯示的網址並登入，選「註冊這個裝置」，頁面會顯示檢查碼。再執行 `pados remote confirm`，輸入檢查碼，
然後再重新啟動一次 PADOS。只靠網頁永遠無法註冊裝置，這是刻意的設計。新增專案後，請再執行一次 `pados remote setup`。

## 解除安裝

選「解除安裝 PADOS」，或從 Windows 的已安裝應用程式清單移除。您的資料會留在 `%LOCALAPPDATA%\PADOS`，再次安裝時會繼續使用。
只有在您勾選刪除資料，並在第二個問題確認後，才會刪除資料。這時會刪除 PADOS 在資料夾中自己建立的內容，
包括更新時的備份；您放在該資料夾的其他檔案，以及其他資料夾中的備份，都會保留。
資料夾 `models`（本機 AI 模型，包括語意搜尋的模型）也會保留。若要移除語意搜尋的模型，請在解除安裝前執行 `pados model embedding remove`，或在解除安裝後自行刪除該資料夾。

遇到以下情況時，即使您勾選刪除，解除安裝程式也會保留資料並告訴您：同一個帳號的另一份 PADOS 正在使用相同的資料、資料夾不是由 PADOS
自己建立（例如較早的 npm 安裝），或程式已經損壞。

**安裝損壞或只完成一半時：** 重新執行安裝程式即可修復程式，資料不會更動。也可以直接解除安裝。

## 免安裝 ZIP

`PADOS-<版本>-windows-x64.zip` 的內容和安裝程式相同。請解壓縮到您使用者資料夾內的位置
（其他位置的檔案常常可被這部電腦的其他帳號更改），然後執行 `Start PADOS.cmd` 啟動，執行 `Stop PADOS.cmd` 停止。
它不會在開始功能表或程式清單建立項目。資料同樣放在 `%LOCALAPPDATA%\PADOS`，所以請不要和已安裝的 PADOS 同時使用。

## 不顯示問題的安裝方式

```
PADOS-Setup-<版本>-x64.exe /S [/AUTOSTART=yes] [/HOME=資料夾] [/D=程式資料夾]
"<程式資料夾>\uninstall.exe" /S [/DELETEDATA=yes]
```

`/D` 必須放在最後，而且不加引號。完成時傳回 0；拒絕安裝時傳回 2，這時原來的版本仍然存在。
解除安裝程式已移除程式，但保留了原本要刪除的資料時，傳回 3。

遇到問題請看[疑難排解](TROUBLESHOOTING.md)。
