# 記憶與 Obsidian（Memory and Obsidian）

兩個頁面都在 Control Center（`/operator.html`）的 **知識** 分組。English summary at the end.

規則不變：**模型的文字是草稿，不是事實**。只有經人確認（或受治理檢查）而生效的記憶，才會提供給 worker。

## 1. 記憶

| 您想做的事 | 在哪裡 | 需要什麼 |
| --- | --- | --- |
| 依專案、狀態、來源篩選，用中文或英文搜尋 | **記憶** 清單 | 配對的瀏覽器 |
| 看證據、來源、歷程 | 開啟一筆記憶 | 配對的瀏覽器 |
| 新增筆記、撰寫取代內容、提出決定 | 右側表單 | 配對的瀏覽器；結果都只是提案 |
| 拒絕提案 | 開啟提案，寫下原因 | 配對的瀏覽器 |
| 確認、停用、回答決定 | 開啟記憶 | control token，每次操作輸入一次 |

- **接受結果之後**，PADOS 會自動提出一筆記憶：要求的是什麼、各目標的結果、由誰接受，以及結果、執行與收據的編號。
  它不含 worker 的輸出，也不會自動生效，要由您確認。
- 若這筆記憶沒有寫入成功，接受仍然有效。該結果會列在 **已接受但沒有記憶的結果**，按 **重新提案** 即可；不會重複。
- **取代**：新文字確認之後，舊文字才停用。
- **停用** 後無法復原，只能新增記憶。歷程中，停用的執行者顯示為 PADOS 的記憶服務，不會記錄是誰按的。

### 依語意搜尋

已安裝本機語意模型時（在 **知識庫** 頁面或以 `pados model embedding install` 安裝，見 [KNOWLEDGE_BASE.md](KNOWLEDGE_BASE.md)），記憶也會依語意搜尋，並與文字
搜尋的結果合併。清單上方會說明目前的方式；沒有模型時會寫出原因，並只依文字搜尋。新增或變更的記憶會自動由模型讀取，不必按按鈕；
向量存在 PADOS 的資料庫裡，不會送到其他地方。以中文找英文的短記憶（或相反）時，相似度常低於門檻，可能找不到，請改用原文的字詞。
**搜尋** 頁面與交給工作的記憶也採用同一種方式；執行頁面會寫出每個步驟用的是哪一種。哪些記憶可以用於哪個專案、哪個分級，以及確認與
停用的規則都不變。

### 來源變更

來自檔案、證據檔或已接受結果的記憶，會保存來源的雜湊。搜尋、開啟記憶或組成 worker 的內容時，PADOS 會再比對一次；
來源變更或不見時，標為 **來源已變更，內容過時**，不再提供給 worker，但不會刪除。**與所有來源比對** 會檢查整個專案。

不會比對：網址、專案資料夾以外的檔案、網路磁碟、超過 32 MB 的檔案、沒有保存雜湊的記憶。

## 2. Obsidian

### 設定 vault 資料夾

在 PADOS 的設定（`.env`）加入，然後重新啟動：

```
PADOS_OBSIDIAN_VAULT=C:\路徑\到\您的\vault
PADOS_OBSIDIAN_MAX_CLASSIFICATION=INTERNAL
```

資料夾必須已經存在。高於此等級的專案不會匯出，高於此等級的文件只計數。不設定 vault 也可以 **下載 ZIP**，解壓縮到
vault 即可；之後若設定了資料夾，匯出會接續同一批筆記。

### 匯出

**更新 vault 資料夾**（需要 control token）會寫入 `PADOS/<專案>/`：專案首頁、目標、任務與相依、決定、記憶、證據清單、
文件清單。每則筆記有 frontmatter，彼此以 wikilink 連結。

- `Project map.canvas` 是專案地圖（JSON Canvas 1.0），可在 Obsidian 的 Canvas 開啟。它和筆記一樣：您移動或改過之後，PADOS
  不會再覆寫；刪除檔案後再匯出，就會得到新的地圖。
- 不是 PADOS 寫的檔案不會被取代或刪除。
- 您改過的筆記不會被取代；它會列在 **未更動**。
- 在每則筆記最後一行標記之後可以寫自己的內容，更新時會保留。
- 看起來像金鑰的文字以 `[withheld: ...]` 代替。文件清單只有標題與等級，沒有內容。
- 筆記是副本。請把 vault 的同步（例如雲端）視為把這些內容交給該服務。

### 帶回修改

修改筆記中的文字，或在 `Inbox` 資料夾新增筆記：

```
---
type: note
title: 備份規則
---
每週日備份一次。
```

`type` 可以是 `note`（記憶）、`decision`（決定，另需 `reason:`）或 `work_request`（工作請求）。

在 **在 Obsidian 做的修改** 會並列目前內容與您的內容。勾選後按 **建立提案**：

| 修改了什麼 | 會成為 |
| --- | --- |
| 記憶 | 取代它的記憶提案 |
| 決定 | 新的決定提案 |
| 目標、任務 | 工作請求；目標與任務本身仍在它們的頁面修改 |

匯出之後 PADOS 中的內容若已改變，會顯示 **衝突**，不能匯入。處理方式：把您的文字另存到 `Inbox`，刪除該筆記，再匯出一次。
只改 frontmatter 或標題行會顯示 **修改的地方不在可匯入的文字內**；該則筆記也不再更新，刪除它再匯出即可恢復。

### Obsidian 外掛

把 `integrations/obsidian/pados-control-surface/dist` 的三個檔案複製到 vault 的
`.obsidian/plugins/pados-control-surface/`，在 Obsidian 的「第三方外掛」啟用。僅限桌面版。指令：

- **更新專案筆記**：請 PADOS 匯出；目前的 vault 名稱必須與 PADOS 設定的相同；
- **列出待決定項目**：只顯示在哪裡決定，外掛不能替您決定；
- **提出工作請求**：仍需在 PADOS 核准；
- **選擇專案**、**忘記 control token**。

第一次使用時會要求 control token。它只留在記憶體，關閉 Obsidian 就清除，不會寫入筆記或外掛的資料檔，也只會送到
`127.0.0.1`。PADOS 若不是使用 8088 埠，請在該外掛資料夾的 `data.json` 設定 `{"apiBaseUrl": "http://127.0.0.1:<埠>"}`。
請注意：同一個 vault 的其他外掛與它在同一個程式中執行；只在您信任的 vault 中使用。

尚未提供：在 Obsidian 內核准或預覽匯入、行動版。

## English summary

- **Memory** page: filter by project, state and source; search in Chinese or English; read evidence and history; add a note,
  a replacement or a decision (always a proposal); decline a proposal. Confirming, retiring and answering a decision ask
  for the control token.
- An accepted result proposes one memory with its evidence. If that fails, the acceptance stands, and the result is listed
  with **Propose again**.
- A memory whose source file, evidence file or result changed is marked out of date and is no longer given to workers.
- With the installed local model, memory search also works by meaning, joined with the word search; the page says which way is
  used and why. The general search and the memories given to workers use the same way. New and changed memories are read
  without a button. Which memories may be used in a project, and at which level, is unchanged.
- The export has a project map, `Project map.canvas` (JSON Canvas 1.0). Once you have changed it, PADOS leaves it alone.
- **Obsidian** page: download a project's notes as a ZIP, or update the folder in `PADOS_OBSIDIAN_VAULT`. Files PADOS did not
  write and notes you edited are left alone. Edits and new notes in `Inbox` come back as proposals, after a preview;
  a text that changed in PADOS meanwhile is a conflict and is not imported.
- The desktop plugin refreshes the notes, lists open decisions and submits a work request. It decides nothing, and it keeps
  the control token in memory only.
