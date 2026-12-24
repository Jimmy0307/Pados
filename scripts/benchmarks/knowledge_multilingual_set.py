# SPDX-License-Identifier: AGPL-3.0-only
"""Traditional Chinese and mixed-language questions for the knowledge retrieval benchmarks.

The documents are synthetic: written for this file, about no real person, company or product. The questions were fixed
before the first measurement and mostly avoid the words of the document that answers them. They are asked over these
documents and the repository's English ones together, so Chinese questions about English documents are measured too.
"""
from __future__ import annotations

DOCUMENTS: dict[str, str] = {
    "zh/請假規定.md": "# 請假規定\n\n員工到職滿六個月後有三天特別休假，滿一年為七天。特別休假應於三個工作天前在系統提出，由直屬主管核准。\n\n"
                      "病假一年內合計不得超過三十天，連續兩天以上須附診斷證明。未休完的特別休假於年度終結時折發工資。\n",
    "zh/出差費用報支.md": "# 出差費用報支\n\n國內出差搭乘高鐵以標準車廂為原則，住宿每晚上限新臺幣兩千五百元。返回後十四天內檢附收據與車票存根辦理報支。\n\n"
                          "逾期未辦理者，須由部門主管書面說明。計程車資只有在夜間十點以後或攜帶重物時可以申請。\n",
    "zh/咖啡機保養.md": "# 咖啡機保養\n\n每天結束營業前以清水沖洗沖煮頭，並用專用刷子清除殘渣。每週使用清潔錠做一次逆洗。\n\n"
                        "水箱每三個月除垢一次。若蒸氣管出現滴漏，先關閉電源，等機器冷卻後更換墊圈。\n",
    "zh/溫室番茄栽培.md": "# 溫室番茄栽培\n\n幼苗長出五片本葉後移植，株距四十五公分。日間維持攝氏二十四至二十八度，夜間不低於十五度。\n\n"
                          "葉片出現黃色斑點且葉背有灰色黴層時，通常是濕度過高造成的葉黴病，應加強通風並摘除病葉。\n",
    "zh/資料備份作業.md": "# 資料備份作業\n\n資料庫每晚兩點做完整備份，每小時保存一次交易紀錄。備份檔加密後存放於另一棟大樓。\n\n"
                          "每季進行一次還原演練，並記錄花費時間。備份保留九十天，之後自動刪除。\n",
    "zh/射出成型不良分析.md": "# 射出成型不良分析\n\n產品邊緣出現毛邊時，先確認鎖模力是否足夠，再檢查模具分模面是否磨損。\n\n"
                              "表面凹陷多半是保壓時間太短或冷卻不均。銀色條紋通常代表塑料含水，應於攝氏八十度烘乾四小時。\n",
    "zh/會議室使用須知.md": "# 會議室使用須知\n\n會議室須事先於行事曆登記，開始後十五分鐘無人到場即自動釋出。\n\n"
                            "使用完畢請關閉投影機與冷氣，並將白板擦拭乾淨。大型會議室需要部門助理協助開門。\n",
    "zh/機車定期檢查.md": "# 機車定期檢查\n\n機油每行駛一千公里更換一次，齒輪油每五千公里更換一次。胎紋深度低於一公釐就必須換胎。\n\n"
                          "煞車時若聽見金屬摩擦聲，代表來令片已經磨耗殆盡，應立即停止騎乘並更換。\n",
    "zh/新進人員資訊安全.md": "# 新進人員資訊安全\n\n帳號密碼至少十二個字元，不得與他人共用。離開座位時必須鎖定螢幕。\n\n"
                              "收到要求提供驗證碼的郵件，一律不要回覆，並轉寄給資安窗口。私人隨身碟不得接上公司電腦。\n",
    "zh/倉庫盤點流程.md": "# 倉庫盤點流程\n\n每月最後一個星期五停止進出貨，由兩人一組清點，一人唱數、一人記錄。\n\n"
                          "帳面與實際數量差異超過百分之二時，必須複盤並查明原因，經倉管主管簽核後才能調整帳目。\n",
    "zh/冷鏈運送標準.md": "# 冷鏈運送標準\n\n疫苗與生物製劑在運送途中須維持攝氏二至八度，每五分鐘記錄一次溫度。\n\n"
                          "溫度超出範圍達三十分鐘以上時，該批貨品應隔離並通知品保人員判定，不得直接出貨。\n",
    "zh/登山行前準備.md": "# 登山行前準備\n\n三千公尺以上的路線須先申請入山與入園許可。每人每天至少準備三公升飲水。\n\n"
                          "出現頭痛、噁心與走路不穩時，可能是高山症，應停止上升並儘快往低處移動。\n",
    "zh/客訴處理程序.md": "# 客訴處理程序\n\n接到抱怨後二十四小時內必須先回覆已受理，並給予案件編號。\n\n"
                          "確認為產品瑕疵者，提供換貨或全額退款；原因分析與改善對策應在十個工作天內完成並通知對方。\n",
    "zh/鋰電池儲存.md": "# 鋰電池儲存\n\n長期不用的電芯應保持在四成至六成電量，存放於陰涼乾燥處，溫度不超過攝氏二十五度。\n\n"
                        "外殼膨脹或漏液的電池不可再充電，應放入裝有乾砂的金屬容器，交由合格廠商處理。\n",
    "zh/API 金鑰管理.md": "# API 金鑰管理\n\n每個服務使用自己的 API key，存放於 secret manager，不得寫入程式碼或 Git repository。\n\n"
                          "金鑰每九十天輪替一次。懷疑外洩時立即 revoke，再發行新的金鑰並檢查 access log。\n",
    "zh/CNC 刀具更換.md": "# CNC 刀具更換\n\n刀具壽命由加工時間計算，達到設定值時 CNC 會顯示 T-LIFE 警告。更換後必須重新量測刀長補正。\n\n"
                          "主軸負載突然升高超過百分之二十，通常代表刀刃崩裂，應立即按下暫停並檢查工件表面。\n",
}

# question -> the documents that answer it
CHINESE: dict[str, tuple[str, ...]] = {
    "剛進公司半年可以放幾天假？": ("zh/請假規定.md",),
    "身體不舒服在家休息要交什麼文件？": ("zh/請假規定.md",),
    "去外縣市拜訪客戶，旅館最多可以花多少錢？": ("zh/出差費用報支.md",),
    "怎麼清掉沖泡設備裡的水垢？": ("zh/咖啡機保養.md",),
    "植物葉子背面發霉怎麼辦？": ("zh/溫室番茄栽培.md",),
    "系統壞掉時多久以前的資料還找得回來？": ("zh/資料備份作業.md",),
    "塑膠件表面有銀絲是什麼原因？": ("zh/射出成型不良分析.md",),
    "訂了開會的地方但沒有人來會怎樣？": ("zh/會議室使用須知.md",),
    "騎車減速時有刺耳的聲音": ("zh/機車定期檢查.md",),
    "有人寄信來要我的簡訊認證碼": ("zh/新進人員資訊安全.md",),
    "庫存數字和系統對不起來要怎麼處理？": ("zh/倉庫盤點流程.md",),
    "藥品在車上變熱了還能交給客戶嗎？": ("zh/冷鏈運送標準.md",),
    "爬高山時頭暈想吐": ("zh/登山行前準備.md",),
    "買到壞掉的東西可以拿回錢嗎？": ("zh/客訴處理程序.md",),
    "手機電池鼓起來了要丟哪裡？": ("zh/鋰電池儲存.md",),
    "切削時機台負荷忽然變大": ("zh/CNC 刀具更換.md",),
}
MIXED: dict[str, tuple[str, ...]] = {
    "API key 外洩了第一步做什麼？": ("zh/API 金鑰管理.md",),
    "CNC 的 tool life 到了要重新設定什麼 offset？": ("zh/CNC 刀具更換.md",),
    "database backup 要保留多久？": ("zh/資料備份作業.md",),
    "Google sign-in 的 redirect URI 要填什麼？": ("identity/OIDC_SETUP.md",),
    "sandbox 可以 mount 我的 home 目錄嗎？": ("sandbox/ARTIFACT_ONLY_DATA_EXCHANGE.md",),
    "Prometheus 可以抓哪些 counter？": ("operations/METRICS_AND_TRACE.md",),
}
ACROSS: dict[str, tuple[str, ...]] = {  # the question and its document are in different languages
    "移除 PADOS 之後我的資料還會在嗎？": ("install/USER_INSTALLATION_GUIDE.md", "install/INSTALLATION_ARCHITECTURE.md"),
    "稽核紀錄要保存多久才能清除？": ("lifecycle/RETENTION_MATRIX.md", "lifecycle/DATA_LIFECYCLE_V1.md"),
    "顯示卡的記憶體夠不夠跑本機模型？": ("resources/RESOURCE_AWARE_PLANNING_V1.md",),
    "網路斷線的時候系統會怎麼做？": ("remote/INTERMITTENT_CONNECTIVITY_V1.md", "remote/CONNECTIVITY_CLOSURE_V1.md"),
    "從手機上傳很大的檔案": ("remote/FILE_STAGING_AND_BULK_TRANSFER.md",),
    "請求失敗後什麼情況可以安全地再試一次？": ("operations/DEADLINE_RETRY_IDEMPOTENCY_LEASE.md", "operations/RECOVERY_RUNBOOKS.md"),
    "How many days of leave does a new employee get?": ("zh/請假規定.md",),
    "Vaccine shipment was too warm for an hour": ("zh/冷鏈運送標準.md",),
    "Plastic parts have flash on the edge": ("zh/射出成型不良分析.md",),
    "Is a swollen battery safe to charge?": ("zh/鋰電池儲存.md",),
}
SETS: dict[str, dict[str, tuple[str, ...]]] = {"chinese": CHINESE, "mixed": MIXED, "across": ACROSS}
UNANSWERABLE = ("怎麼做紅燒牛肉麵？", "1998 年世界盃足球賽冠軍是誰？", "鬱金香什麼時候種最好？", "玉山有多高？",
                "從巴黎到里昂的火車時刻表", "學吉他要先練哪些和弦？", "缺鐵有哪些症狀？", "best sourdough 麵包食譜")
