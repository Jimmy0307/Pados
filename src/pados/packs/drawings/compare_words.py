# SPDX-License-Identifier: AGPL-3.0-only
"""The sentences of the comparison in Traditional Chinese and English."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

TEXT: Mapping[str, Mapping[str, Any]] = {
    "zh": {
        "title": "圖面版本比較", "before": "之前", "after": "之後", "source": "{side}：{title} ({file})，版本 {version}，SHA-256 `{sha}`",
        "method": "每一節先寫出比較了哪些欄位；「沒有差異」只針對這些欄位。**沒有比較圖形的形狀與位置**，因此沒有差異不代表兩張圖相同。",
        "same_file": "兩個檔案的內容完全相同（SHA-256 相同）。", "summary": "摘要", "summary_head": ("比較項目", "新增", "移除", "變更", "無法判斷"),
        "changes": {"ADDED": "新增", "REMOVED": "移除", "CHANGED": "變更", "UNCLEAR": "無法判斷"}, "head": ("變化", "項目", "位置", "之前", "之後"),
        "compared": "比較了：{fields}。", "nothing": "在上述欄位中沒有差異。", "more": "還有 {n} 列，請見 `changes.csv`。",
        "parts": {"file": "檔案", "layers": "圖層", "texts": "文字", "dimensions": "尺寸標註", "blocks": "圖塊", "parts": "零件與屬性", "leaders": "多重引線顯示的圖塊", "types": "物件類型",
                  "hidden": "設為隱藏的物件", "not_read": "沒有讀取的內容（只比較數量）", "notices": "注意事項"},
        "fields": {
            "file": "DXF 版本與格式、字碼頁、讀取方式、單位、制式、檔案寫明的範圍、計算的範圍", "layers": "模型空間、圖紙空間與圖塊定義內的物件數，以及圖層狀態",
            "texts": "類型、屬性標籤、文字、圖層、位置、是否為隱藏的屬性", "dimensions": "類型、量測值與來源（* 為計算值）、覆寫文字、圖面上的文字、樣式、長度比例、公差等樣式設定、圖層、位置",
            "blocks": "參考數、模型空間與圖紙空間的實際數量、其中在關閉或凍結圖層上的數量、顯示它的多重引線數、外部參考路徑與其他備註", "parts": "屬性、數量、其中在關閉或凍結圖層上的數量、參考數、各位置與各圖層的數量，以及物件（以處理碼辨識）是否移到另一列",
            "leaders": "屬性、引線數、其中在關閉或凍結圖層上的數量、各位置與各圖層的數量，以及引線（以處理碼辨識）是否移到另一列",
            "types": "模型空間、圖紙空間與圖塊定義內的數量", "hidden": "數量、圖層、位置，以及物件（以處理碼辨識）是否移到另一列", "not_read": "數量與圖層", "notices": "兩份報告的注意事項"},
        "line_parts": "數值依序為：模型空間 / 圖紙空間 / 參考數 / 位置 / 圖層。",
        "handle": "處理碼 {handle}",
        "unclear": "無法判斷數值是否互換了位置：有 {n} 項在兩個版本中內容相同，但處理碼不同，或檔案沒有處理碼且順序改變。這不表示沒有差異。",
        "swapped": "其中 {n} 項變更後的內容，之前屬於另一個處理碼：可能是數值互換，也可能是 CAD 軟體重新編排了處理碼。",
        "not_compared_title": "沒有比較的內容",
        "not_compared": {
            "SHAPES": "圖形的形狀、位置、旋轉與比例，包含圖塊定義內的圖形。",
            "HANDLES": "處理碼（handle）本身。它只用來判斷哪兩項是同一個物件；CAD 軟體存檔時若更換處理碼，變更可能顯示為一項移除加一項新增，或列為「無法判斷」。CAD 軟體也可能把已刪除物件的處理碼給另一個新物件，這時兩個物件會顯示為一項變更。",
            "PREVIEW": "預覽圖。", "DIGITS": "第十位有效數字之後的差異。", "LETTERS": "圖層與圖塊名稱的英文大小寫。", "LOOK": "顏色、線型與線寬。",
            "COPIES": "同一圖塊的哪一個插入在哪個位置，以及單一插入在哪個圖層。兩個沒有屬性的相同圖塊若互換位置或圖層，不會列為差異。",
            "CONTENT": "未讀取物件的內容、外部參考圖檔的內容，以及報告列為從不讀取或沒有判斷的設定。"},
        "blind": "兩個版本的注意事項與未讀取的內容"},
    "en": {
        "title": "Comparison of two versions of a drawing", "before": "Before", "after": "After",
        "source": "{side}: {title} ({file}), version {version}, SHA-256 `{sha}`",
        "method": "Each section first names the fields that were compared, and \"no difference\" is only said about those. **The shapes and their positions are "
                  "not compared**, so no difference does not mean that the two drawings are the same.",
        "same_file": "The two files have exactly the same content (the same SHA-256).", "summary": "Summary", "summary_head": ("Compared", "Added", "Removed", "Changed", "Cannot tell"),
        "changes": {"ADDED": "added", "REMOVED": "removed", "CHANGED": "changed", "UNCLEAR": "cannot tell"}, "head": ("Change", "Item", "Place", "Before", "After"),
        "compared": "Compared: {fields}.", "nothing": "No difference in these fields.", "more": "{n} more rows are in `changes.csv`.",
        "parts": {"file": "File", "layers": "Layers", "texts": "Texts", "dimensions": "Dimensions", "blocks": "Blocks", "parts": "Parts and attributes", "leaders": "Blocks shown by leaders",
                  "types": "Types of objects", "hidden": "Objects that are switched off", "not_read": "What was not read (only the counts)", "notices": "Notices"},
        "fields": {
            "file": "DXF version and form, code page, how texts were read, unit, system, stated extents, calculated extents",
            "layers": "number of objects in model space, in paper space and in block definitions, and the state of the layer",
            "texts": "type, attribute tag, text, layer, place, and whether it is a hidden attribute",
            "dimensions": "type, measured value and its origin (* is calculated), overridden text, text in the drawing, style, length factor, tolerance and other "
                          "settings of the style, layer, place",
            "blocks": "references, quantity in model space and in paper space, how many of them stand on layers that are off or frozen, leaders that show it, path of an "
                      "external reference, and other remarks",
            "parts": "attributes, quantities, how many of them stand on layers that are off or frozen, references, the number in each place and on each layer, and "
                     "whether an object (known by its handle) stands in another line now",
            "leaders": "attributes, number of leaders, how many of them stand on layers that are off or frozen, the number in each place and on each layer, and "
                       "whether a leader (known by its handle) stands in another line now",
            "types": "number in model space, in paper space and in block definitions", "hidden": "count, layers and places, and whether an object (known by its handle) "
                                                                                                "stands in another line now", "not_read": "count and layers",
            "notices": "the notices of the two reports"},
        "line_parts": "The values are, in this order: model space / paper space / references / places / layers.",
        "handle": "handle {handle}",
        "unclear": "Cannot tell whether values changed places: {n} items say the same in both versions, but under another handle, or the file has no handles and "
                   "their order is another one. This does not mean that there is no difference.",
        "swapped": "{n} of the changed items now say what another handle said before. Either the values changed places, or the CAD program gave the handles anew.",
        "not_compared_title": "What was not compared",
        "not_compared": {
            "SHAPES": "Shapes, positions, rotations and scales, also those inside block definitions.",
            "HANDLES": "The handles themselves. They only tell which two items are the same object. When a CAD program gives new handles while it saves, a change can "
                       "show as one item removed and one added, or as \"cannot tell\". A program may also give "
                       "the handle of a deleted object to a new one; the two then show as one changed item.",
            "PREVIEW": "The preview.", "DIGITS": "Differences after the tenth digit of a number.",
            "LETTERS": "Capital and small letters in the names of layers and blocks.", "LOOK": "Colours, line types and line weights.",
            "COPIES": "Which copy of a block stands where, and on which layer a single copy is. Two copies without attributes that exchanged their places or "
                      "layers show no difference.",
            "CONTENT": "The content of objects that are not read and of external references, and the settings that the report names as never read or not evaluated."},
        "blind": "Notices and what was not read in the two versions"}}
