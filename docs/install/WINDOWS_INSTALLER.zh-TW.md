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

**請以滑鼠按兩下啟動安裝程式，不要使用「以系統管理員身分執行」。** PADOS 不需要系統管理員權限。如果已經以系統管理員身分執行：

- 使用您自己的帳號時，PADOS 仍會安裝到這個帳號，之後以一般方式啟動也能使用同一份資料。但安裝程式最後啟動的 PADOS 在停止之前會一直
  具有系統管理員權限，一般程式無法停止它；這時 PADOS 也不會讀取檔案或啟動 MCP 伺服器，每次匯入都會顯示
  `KNOWLEDGE_RUNS_AS_ADMINISTRATOR`。請重新啟動 Windows，再從開始功能表啟動 PADOS。
- 如果 Windows 要求輸入**另一個**帳號的名稱與密碼，PADOS 就會安裝到那個帳號，您的開始功能表看不到它。請在那個帳號解除安裝，再按兩下
  執行安裝程式。
- `FOLDER_OF_ADMINISTRATORS`：舊版本建立的資料夾只有系統管理員能開啟。
  修復方法：以系統管理員身分啟動 PADOS 一次。在開始功能表的 PADOS 上按右鍵，選擇「以系統管理員身分執行」，或在以系統管理員身分開啟的終端機執行「pados up」。接著重新啟動 Windows，再以一般方式啟動 PADOS。
  那次啟動會讓您的帳號取得這些資料夾的權限；只執行安裝程式不會處理。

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
pados provider-key set OPENAI_API_KEY --for https://api.openai.com    輸入兩次金鑰，畫面不顯示
pados provider-key list                                               只列出名稱、網址與時間
pados provider-key delete OPENAI_API_KEY
pados secret rotate database                                          更換私有資料庫的密碼
pados secret rotate control-token                                     更換控制權杖
```

金鑰只會送到您儲存時指定的網址。如果有相同名稱的環境變數，仍以環境變數優先。這些金鑰屬於這份安裝：
解除安裝並選擇刪除資料時會一起刪除，保留資料時也會保留。詳細說明：[OS_KEY_STORE.md](../security/OS_KEY_STORE.md)。

## 用這部電腦的 Windows Hello 核准結果

接受結果需要一把安全金鑰：Windows Hello、通行金鑰或 USB 金鑰。請在「這個瀏覽器與裝置」頁面註冊，頁面會顯示檢查碼。
第一把金鑰要在 PADOS 終端機執行 `pados key confirm` 並輸入檢查碼才會生效。只靠網頁永遠無法取得第一把金鑰，這是刻意的設計。
之後的金鑰用您已有的金鑰核准。`pados key list`、`pados key revoke`、`pados key reset` 用來管理金鑰。
詳見 [ACCEPTANCE_KEYS.md](../identity/ACCEPTANCE_KEYS.md)。

PADOS 會在 `http://localhost:<port>` 開啟，因為瀏覽器不會把金鑰給數字網址。如果有其他程式在這個連接埠佔用這個名稱，
PADOS 會改在 `http://127.0.0.1:<port>` 開啟：除了金鑰以外，其他功能都能使用。

## 讓 PADOS 詢問語言伺服器

PADOS 可以用 Pyright、basedpyright 或 TypeScript 7 找出名稱在哪裡定義、在哪裡使用，並列出原始碼檔案的問題。PADOS 不附帶這些程式。
請先自行安裝其中一個（Pyright 與 basedpyright 還需要 Node.js），再開啟「PADOS 終端機」：

```
pados language-server allow pyright      複製已安裝的伺服器，在沙箱中測試這份副本，並請您確認
pados language-server list               列出您允許的伺服器、版本與 SHA-256
pados language-server remove pyright
```

詳細說明（英文）：[LANGUAGE_SERVERS.md](../packs/language_servers/LANGUAGE_SERVERS.md)。

## 解除安裝

選「解除安裝 PADOS」，或從 Windows 的已安裝應用程式清單移除。您的資料會留在 `%LOCALAPPDATA%\PADOS`，再次安裝時會繼續使用。
只有在您勾選刪除資料，並在第二個問題確認後，才會刪除資料。這時會刪除這份安裝儲存在 Windows 裡的金鑰與密碼，以及 PADOS 在資料夾中自己建立的內容，
包括更新時的備份，以及開發工廠、專案檢查與語言伺服器的紀錄；您放在該資料夾的其他檔案，以及其他資料夾中的備份，都會保留。
資料夾 `models`（本機 AI 模型，包括語意搜尋的模型）也會保留。若要移除語意搜尋的模型，請在解除安裝前執行 `pados model embedding remove`，或在解除安裝後自行刪除該資料夾。

遇到以下情況時，即使您勾選刪除，解除安裝程式也會保留資料並告訴您：同一個帳號的另一份 PADOS 正在使用相同的資料、資料夾不是由 PADOS
自己建立（例如較早的 npm 安裝），或程式已經損壞。

## 程式檔案損壞

每次啟動時，PADOS 會先把所有程式檔案和建置時的清單比對（大小與 SHA-256，約需一秒）。如果有檔案遺失或被改變（例如磁碟已滿、磁碟錯誤或防毒軟體造成），
PADOS 不會啟動任何程式，而是顯示檔案名稱與處理方式。原因也會寫在程式資料夾的 `pados-start.log`。

- **停止：** 即使檔案已損壞，「停止 PADOS」與 `pados down` 仍可停止執行中的 PADOS，並告訴您哪個檔案損壞。
- **修復：** 重新執行安裝程式。它會停止 PADOS，再複製並逐一檢查所有檔案，全部正確後才更換程式，資料不會更動。損壞的安裝也可以直接解除安裝。
- PADOS 執行時使用資料資料夾裡的一份程式副本。副本的檔案損壞時，下一個指令會重新建立副本。
- 如果損壞的是 `PADOS.exe` 或 `pados-run.exe` 本身，Windows 無法啟動檢查，會顯示 Windows 自己的訊息。修復方式相同。
- **您刻意換掉某個程式庫時**（psycopg、libintl、libiconv 的授權允許這樣做）：檢查會拒絕啟動，直到您確認該檔案。在終端機執行：
  `"<程式資料夾>\package\runtime\python\python.exe" -I -B -m pados.install.program_files "<檔案>"`

## 資料夾

資料夾名稱可以使用任何語言的文字，但磁碟必須支援短檔名（C: 通常支援）。如果資料庫無法讀取該名稱，安裝程式會在更動任何內容之前說明，這時請改用英文字母的名稱。

資料夾名稱可以有空格與中文。Windows 的路徑長度上限是 259 個字元，PADOS 本身最多約用掉 140 個，因此程式資料夾與資料資料夾各只能有 100 個字元多一點。
安裝程式會顯示確切的上限，太長時會在複製任何檔案之前拒絕。

## 免安裝 ZIP

`PADOS-<版本>-windows-x64.zip` 的內容和安裝程式相同。請解壓縮到您使用者資料夾內的位置
（其他位置的檔案常常可被這部電腦的其他帳號更改），然後執行 `PADOS.exe` 啟動，執行 `Stop PADOS.cmd` 停止。檔案損壞時，請把 ZIP 解壓縮到新的資料夾。
它不會在開始功能表或程式清單建立項目。資料同樣放在 `%LOCALAPPDATA%\PADOS`，所以請不要和已安裝的 PADOS 同時使用。

## 不顯示問題的安裝方式

```
PADOS-Setup-<版本>-x64.exe /S [/AUTOSTART=yes] [/HOME=資料夾] [/D=程式資料夾]
"<程式資料夾>\uninstall.exe" /S [/DELETEDATA=yes]
```

`/D` 必須放在最後，而且不加引號。完成時傳回 0；拒絕安裝時傳回 2，這時原來的版本仍然存在。
另一個安裝程式正在處理同一個資料夾，或有檔案沒有正確寫入時，也會傳回 2。未完成的檔案會留在程式資料夾的 `new-<8 個字元>`，同一個安裝程式下次會繼續使用（最多約 320 MB，每個失敗的版本各一個）。先前版本如果沒有完全刪除，剩下的部分會在 `node.old`、`cli.old`、`package.old`、`postgres.old` 或 `old-<8 個字元>`。PADOS 不會使用這些資料夾，安裝與解除安裝程式也不會刪除它們，但會在結束時與紀錄檔中列出名稱與大小。**您可以自行刪除這些資料夾。**使用 `/S` 時不會顯示任何視窗；拒絕的原因寫在 `%TEMP%\PADOS-setup.log` 的最後面。
解除安裝時如果有部分程式無法刪除，也會傳回 2；請關閉使用該檔案的程式，再執行一次。
解除安裝程式已移除程式，但保留了原本要刪除的資料時，傳回 3；如果資料資料夾裡只剩下不是由 PADOS 建立的檔案或模型，也是如此，訊息會列出名稱。
如果 2 與 3 的情況同時發生，會傳回 2，紀錄檔也會說明資料已保留。使用 `/DELETEDATA=yes` 時會先刪除資料。如果之後有程式檔案無法刪除，訊息會說明資料已經刪除，再次執行時不需要這個選項。如果資料只刪除了一部分，程式會保留並傳回 2，訊息會列出資料資料夾；請再用同一個選項執行一次。
如果無法存取資料資料夾（磁碟或網路共用不存在），就不會刪除任何資料：程式會移除並傳回 3，紀錄檔會寫明資料原本的位置。如果只是找不到該資料夾，例如您曾重新命名它，同樣不會刪除任何資料，並傳回 3；紀錄檔會說明如何移除 PADOS 為這個資料夾儲存在 Windows 裡的金鑰與密碼。如果 PADOS 從未啟動過，就沒有資料夾也沒有金鑰，會傳回 0。

`PADOS.exe` 與 `pados-run.exe` 會傳回指令本身的結果，或：40 檔案損壞、41 程式無法執行或當掉、42 逾時（已結束相關程序）、43 安裝程式正在處理這個資料夾，或其中的 `setup.switch` 被其他程式佔用（訊息會說明是哪一種）、44 路徑太長、45 用法錯誤、48 PADOS 已損壞且無法完全停止（訊息會列出仍在執行的程式）。正在更新、備份或還原時，不會停止已損壞的 PADOS；這時傳回 4，`pados down` 則傳回 1。

請使用 NTFS 磁碟（Windows 的一般格式）。在 FAT32 或 exFAT 磁碟上，升級時如果停電，PADOS 的啟動程式可能會不見；重新執行安裝程式即可修復。

遇到問題請看[疑難排解](TROUBLESHOOTING.md)。
