# SPDX-License-Identifier: AGPL-3.0-only
"""The sentences of the drawing reports in Traditional Chinese and English."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

UNITS: Mapping[int, tuple[str, str]] = {
    1: ("英吋", "inches"), 2: ("英呎", "feet"), 3: ("英里", "miles"), 4: ("公釐 (mm)", "millimetres (mm)"), 5: ("公分 (cm)", "centimetres (cm)"),
    6: ("公尺 (m)", "metres (m)"), 7: ("公里 (km)", "kilometres (km)"), 8: ("微吋", "microinches"), 9: ("密耳 (mil)", "mils"), 10: ("碼", "yards"),
    11: ("埃", "angstroms"), 12: ("奈米 (nm)", "nanometres (nm)"), 13: ("微米 (µm)", "microns (µm)"), 14: ("公寸 (dm)", "decimetres (dm)"),
    15: ("公丈 (dam)", "decametres (dam)"), 16: ("公引 (hm)", "hectometres (hm)"), 17: ("百萬公里 (Gm)", "gigametres (Gm)"),
    18: ("天文單位", "astronomical units"), 19: ("光年", "light years"), 20: ("秒差距", "parsecs"), 21: ("美制測量英呎", "US survey feet"),
    22: ("美制測量英吋", "US survey inches"), 23: ("美制測量碼", "US survey yards"), 24: ("美制測量英里", "US survey miles")}

_ZH: Mapping[str, Any] = {
    "title": "圖面報告", "source": "檔案：{title} ({file})，版本 {version}，SHA-256 `{sha}`",
    "method": "本報告由 PADOS 直接讀取 DXF 檔案的內容產生，沒有使用 AI，也不判斷設計是否正確。圖層與處理碼（handle）可用來在 CAD 軟體中找到原物件。",
    "file": "檔案", "fact": ("項目", "內容"), "version": "DXF 版本", "unknown_version": "{code}（未知的版本）", "no_version": "檔案沒有寫明",
    "binary": "二進位 DXF", "ascii": "文字 DXF", "page": "檔案寫明的字碼頁", "read_as": "文字讀取方式", "none": "沒有寫明",
    "only_ascii": "只讀英數字，因為檔案沒有寫明可用的字碼頁", "unit": "圖面單位", "unit_none": "檔案沒有寫明，PADOS 不猜測", "unit_less": "檔案寫明為「無單位」",
    "unit_unknown": "檔案寫了未知的代碼 {code}", "system": "填充線與線型的制式 ($MEASUREMENT)", "metric": "公制", "imperial": "英制",
    "system_note": "這不是圖面單位", "stated": "檔案寫明的範圍", "calculated": "由圖形計算的模型空間範圍", "size": "{w} × {h}（X {x0} 至 {x1}，Y {y0} 至 {y1}）",
    "extents_none": {"TOO_MUCH": "圖形太多，沒有計算", "NOTHING_TO_DRAW": "模型空間沒有可計算的圖形"},
    "extents_note": "計算包含隱藏圖層；文字只算插入點；不含下方列為未讀取的物件。",
    "layers": "圖層", "layer_head": ("圖層", "模型空間", "圖紙空間", "圖塊定義內", "狀態"),
    "states": {"defined": "圖層表中沒有定義", "shown": "關閉", "frozen": "凍結", "locked": "鎖定", "plotted": "不列印"},
    "entities": "物件類型", "entity_head": ("類型", "模型空間", "圖紙空間", "圖塊定義內"),
    "blocks": "圖塊", "block_head": ("圖塊", "參考", "模型空間實際數量", "圖紙空間實際數量", "備註"),
    "block_note": "「參考」是檔案中寫出的插入次數（陣列算每一個）；「實際數量」包含圖塊中的圖塊展開後的數量。標註的箭頭與尺寸圖塊不列入。",
    "external": "外部參考，內容未讀取：{path}", "undefined": "檔案中沒有這個圖塊的定義", "endless": "包含自己，無法計數", "variants": "含 {n} 個動態圖塊變體",
    "many": "超過 10 的 12 次方", "no_count": "無法計數",
    "parts": "帶屬性的圖塊（標題欄、零件）", "part_head": ("圖塊", "位置", "圖層", "處理碼", "屬性"), "parts_none": "沒有帶屬性的圖塊。",
    "texts": "文字", "text_head": ("位置", "圖層", "類型", "處理碼", "文字"),
    "dimensions": "尺寸標註", "dimension_head": ("類型", "量測值", "覆寫文字", "圖層", "位置", "處理碼"),
    "dimension_note": "「量測值」是檔案儲存的數值；標示 * 的是檔案沒有儲存、由 PADOS 依標註點計算。角度以度表示。覆寫文字中的 <> 代表量測值。",
    "factor": "標註樣式的長度比例為 {factor}，未套用", "blank": "（空白：圖面不顯示數值）", "missing": "檔案沒有寫明",
    "kinds": {"LINEAR": "線性", "ALIGNED": "對齊", "ANGULAR": "角度", "DIAMETER": "直徑", "RADIUS": "半徑", "ORDINATE": "座標式", "ARC_LENGTH": "弧長", "OTHER": "其他"},
    "overridden": "有 {n} 個標註的文字被改寫，畫面上看到的可能不是量測值。",
    "not_read": "沒有讀取的內容", "not_read_head": ("類型", "數量", "圖層", "說明"), "all_read": "沒有發現未讀取的物件類型。",
    "why": {"SOLID": "3D 實體、曲面或網格：只計數，形狀沒有讀取", "PICTURE": "圖片、底圖或點雲：只計數，檔案沒有開啟", "FILL": "填充或遮罩：只計數，預覽中沒有",
            "EMBEDDED": "內嵌物件：只計數，沒有開啟", "TEXT_ONLY": "只讀文字，引線與框線不在預覽中", "LINES": "只計數，預覽中沒有",
            "PROXY": "其他程式的代理物件：內容無法得知", "VIEW": "圖紙視埠：只計數", "OTHER": "PADOS 不認得這種物件：只計數"},
    "always": "PADOS 從不讀取：外部參考圖檔與圖片檔的內容、線型、樣式、列印設定、圖面配置名稱與自訂資料。", "sections": "檔案中未讀取的區段：{names}",
    "notices": "請注意", "preview": "預覽", "preview_file": "`preview.svg` 是{place}的簡化線條圖，只供辨認，不可量測。關閉或凍結的圖層沒有畫出。",
    "places": {"MODEL": "模型空間", "PAPER": "圖紙空間"}, "preview_none": {"TOO_MUCH": "沒有預覽：圖形太多。", "NOTHING_TO_DRAW": "沒有預覽：沒有可畫的圖形。"},
    "preview_partial": "預覽不完整：有圖塊因包含自己、陣列太大或巢狀太深而沒有畫出。", "more": "還有 {n} 列，請見 `{file}`。", "nothing": "沒有。",
    "place": {"MODEL": "模型空間", "PAPER": "圖紙空間", "BLOCK": "圖塊 {name}"}, "and": "等 {n} 個",
    "notice": {
        "END_MISSING": "檔案沒有結尾標記，可能在儲存或傳送時被截斷；後面的內容可能遺失。", "TEXT_DAMAGED": "{v} 個文字含有無法以檔案寫明的字碼頁解讀的字元，顯示為 �。",
        "TEXT_BY_CODE_PAGE": "{v} 個文字不是此版本應有的 UTF-8，已改用檔案寫明的字碼頁讀取。", "TEXT_CUT": "{v} 個文字過長，只保留前面的部分。",
        "CODE_PAGE_UNKNOWN": "檔案沒有寫明可用的字碼頁，因此無法讀取非英數文字。請在 CAD 軟體中另存為 DXF 2007 或更新版本。",
        "CODE_PAGE_DOUBTFUL": "檔案寫明的字碼頁可能錯誤：所有文字也符合 {v}。PADOS 沒有自行更換；請在 CAD 軟體中確認文字後，另存為 DXF 2007 或更新版本。",
        "COORDINATES_NOT_USABLE": "{v} 個圖形的座標不是數字、無限大或超出範圍，沒有計入範圍與預覽。", "COORDINATES_NOT_USABLE_AT": "其中的處理碼：{v}",
        "BLOCKS_ENDLESS": "這些圖塊包含自己，或包含這樣的圖塊，無法計數或畫出：{v}", "BLOCKS_MISSING": "檔案使用了這些圖塊，但沒有定義：{v}"}}

_EN: Mapping[str, Any] = {
    "title": "Drawing report", "source": "File: {title} ({file}), version {version}, SHA-256 `{sha}`",
    "method": "PADOS read the DXF file directly for this report. No AI was used, and it does not judge whether the design is right. The layer and "
              "the handle let you find an object in your CAD program.",
    "file": "File", "fact": ("Fact", "Value"), "version": "DXF version", "unknown_version": "{code} (unknown version)", "no_version": "not stated in the file",
    "binary": "binary DXF", "ascii": "text DXF", "page": "Code page that the file states", "read_as": "Texts were read as", "none": "not stated",
    "only_ascii": "plain ASCII only, because the file states no code page that can be used", "unit": "Drawing unit",
    "unit_none": "not stated in the file; PADOS does not guess", "unit_less": "the file states \"no unit\"",
    "unit_unknown": "the file states the unknown code {code}", "system": "System for hatches and line types ($MEASUREMENT)", "metric": "metric", "imperial": "imperial",
    "system_note": "this is not the drawing unit", "stated": "Extents that the file states", "calculated": "Extents of model space, calculated from the shapes",
    "size": "{w} × {h} (X {x0} to {x1}, Y {y0} to {y1})",
    "extents_none": {"TOO_MUCH": "not calculated: too many shapes", "NOTHING_TO_DRAW": "model space has no shape to calculate with"},
    "extents_note": "The calculation includes hidden layers, takes only the insertion point of a text, and leaves out what is listed below as not read.",
    "layers": "Layers", "layer_head": ("Layer", "Model space", "Paper space", "In block definitions", "State"),
    "states": {"defined": "not defined in the layer table", "shown": "off", "frozen": "frozen", "locked": "locked", "plotted": "not plotted"},
    "entities": "Types of objects", "entity_head": ("Type", "Model space", "Paper space", "In block definitions"),
    "blocks": "Blocks", "block_head": ("Block", "References", "Really in model space", "Really in paper space", "Remarks"),
    "block_note": "\"References\" counts the insertions written in the file (an array counts each of its places). \"Really\" also counts blocks inside "
                  "blocks. The arrows and pictures of dimensions are left out.",
    "external": "external reference, its content was not read: {path}", "undefined": "the file has no definition of this block",
    "endless": "contains itself and can not be counted", "variants": "with {n} variants of a dynamic block", "many": "more than 10 to the power 12",
    "no_count": "can not be counted",
    "parts": "Blocks with attributes (title block, parts)", "part_head": ("Block", "Place", "Layer", "Handle", "Attributes"),
    "parts_none": "There is no block with attributes.",
    "texts": "Texts", "text_head": ("Place", "Layer", "Type", "Handle", "Text"),
    "dimensions": "Dimensions", "dimension_head": ("Type", "Measured", "Overridden text", "Layer", "Place", "Handle"),
    "dimension_note": "\"Measured\" is the value stored in the file. With * the file stores none and PADOS calculated it from the points of the "
                      "dimension. Angles are in degrees. <> in an overridden text stands for the measured value.",
    "factor": "the dimension style scales lengths by {factor}; not applied", "blank": "(blank: the drawing shows no value)", "missing": "not stated in the file",
    "kinds": {"LINEAR": "linear", "ALIGNED": "aligned", "ANGULAR": "angular", "DIAMETER": "diameter", "RADIUS": "radius", "ORDINATE": "ordinate",
              "ARC_LENGTH": "arc length", "OTHER": "other"},
    "overridden": "Dimensions with an overridden text: {n}. What the drawing shows can differ from what was measured.",
    "not_read": "What was not read", "not_read_head": ("Type", "Count", "Layers", "Meaning"), "all_read": "No type of object was found that is not read.",
    "why": {"SOLID": "3D solid, surface or mesh: only counted, its shape was not read", "PICTURE": "picture, underlay or point cloud: only counted, no file was opened",
            "FILL": "hatch or mask: only counted, not in the preview", "EMBEDDED": "embedded object: only counted, not opened",
            "TEXT_ONLY": "only its text was read; its lines are not in the preview", "LINES": "only counted, not in the preview",
            "PROXY": "proxy object of another program: its content is unknown", "VIEW": "viewport of a layout: only counted",
            "OTHER": "PADOS does not know this type of object: only counted"},
    "always": "PADOS never reads: the content of external references and picture files, line types, styles, plot settings, names of layouts, and custom data.",
    "sections": "Sections of the file that were not read: {names}",
    "notices": "Please note", "preview": "Preview", "preview_file": "`preview.svg` is a simple line picture of {place}, to recognize the drawing, not to measure in it. "
                                                                 "Layers that are off or frozen are not drawn.",
    "places": {"MODEL": "model space", "PAPER": "paper space"}, "preview_none": {"TOO_MUCH": "No preview: too many shapes.", "NOTHING_TO_DRAW": "No preview: there is no shape to draw."},
    "preview_partial": "The preview is not complete: blocks that contain themselves, very large arrays, or very deep nesting are not drawn.",
    "more": "{n} more rows are in `{file}`.", "nothing": "None.",
    "place": {"MODEL": "model space", "PAPER": "paper space", "BLOCK": "block {name}"}, "and": "and {n} more",
    "notice": {
        "END_MISSING": "The file has no end mark. It may have been cut off while it was saved or sent, and what followed may be lost.",
        "TEXT_DAMAGED": "{v} texts have characters that the stated code page can not read. They are shown as �.",
        "TEXT_BY_CODE_PAGE": "{v} texts are not UTF-8, as this version should be, and were read with the code page that the file states.",
        "TEXT_CUT": "{v} texts are too long, and only their beginning was kept.",
        "CODE_PAGE_UNKNOWN": "The file states no code page that can be used, so texts other than plain English could not be read. In your CAD program, save it as DXF 2007 or later.",
        "CODE_PAGE_DOUBTFUL": "The stated code page may be wrong: every text also fits {v}. PADOS did not change it. Check the texts in your CAD program and save the drawing as DXF 2007 or later.",
        "COORDINATES_NOT_USABLE": "{v} shapes have coordinates that are not a number, infinite or out of range. They are not in the extents or the preview.",
        "COORDINATES_NOT_USABLE_AT": "Handles of some of them: {v}",
        "BLOCKS_ENDLESS": "These blocks contain themselves, or contain such a block. They can not be counted or drawn: {v}",
        "BLOCKS_MISSING": "The drawing uses these blocks but does not define them: {v}"}}
WORDS: Mapping[str, Mapping[str, Any]] = {"zh": _ZH, "en": _EN}
