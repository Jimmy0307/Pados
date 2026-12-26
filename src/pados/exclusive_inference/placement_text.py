# SPDX-License-Identifier: AGPL-3.0-only
"""What the place of the model means for a person at the terminal: where it runs, why, and what to do. Two languages."""
from __future__ import annotations

from pados.exclusive_inference.placement import (
    NO_DEVICE,
    NOT_ALL_FITS,
    NOT_USED,
    NOT_WANTED,
    ON_CARD,
    PARTLY,
    PROCESSOR_ONLY,
    Placement,
)

READY, READY_ON_PROCESSOR = "READY", "READY_ON_PROCESSOR"
MEANING_OF_REFUSAL = (
    "The model was planned for the graphics card, but the server program does not use the card, and without it the model does "
    "not fit into the free main memory. Everything was put back. Use a llama-server that can use your card, for example one "
    "with its CUDA files, or choose a smaller model. 'pados exclusive plan --ask-server' shows which devices the server sees.",
    "這個模型原定使用顯示卡，但伺服器程式沒有使用顯示卡，而沒有顯示卡時可用的主記憶體放不下這個模型。所有變更都已還原。"
    "請改用支援您顯示卡的 llama-server（例如附有 CUDA 檔案的版本），或選擇較小的模型。「pados exclusive plan --ask-server」會顯示伺服器看得到的裝置。")
NOT_ASKED = (
    "Whether the server program can use the graphics card is not known: nobody asked it, so the part on the GPU is an "
    "assumption. If you trust the program in your configuration, 'pados exclusive plan --ask-server' starts it for a moment and "
    "asks. 'pados exclusive run' asks in any case.",
    "還不知道伺服器程式能否使用顯示卡：尚未詢問，因此 GPU 可容納的部分只是假設。若您信任設定中的程式，可執行"
    "「pados exclusive plan --ask-server」，它會短暫啟動該程式並詢問。「pados exclusive run」一定會詢問。")
_PLACES = {ON_CARD: ("The model runs on the graphics card.", "模型在顯示卡上執行。"),
           PARTLY: ("The model runs partly on the graphics card and partly on the processor.", "模型一部分在顯示卡上執行，一部分在處理器上執行。"),
           PROCESSOR_ONLY: ("The model runs on the processor only, not on the graphics card.", "模型只在處理器上執行，沒有使用顯示卡。")}
_UNKNOWN = ("It is not known where the model runs: the server did not say.", "無法得知模型在哪裡執行：伺服器沒有回報。")
_REASONS = {
    NO_DEVICE: ("Reason: the server program sees no graphics card. To change that, use a llama-server with the files for your "
                "card (for NVIDIA: its CUDA files), then start again. It works like this too, but slower.",
                "原因：伺服器程式看不到顯示卡。若要使用顯示卡，請改用附有顯示卡所需檔案的 llama-server（NVIDIA 需要 CUDA 檔案），再重新啟動。目前仍可使用，但較慢。"),
    NOT_USED: ("Reason: the server did not put any layer on the card. Free memory on the card or lower 'context_tokens', then "
               "start again. It works like this too, but slower.",
               "原因：伺服器沒有把任何一層放到顯示卡上。請釋放顯示卡記憶體或降低 context_tokens，再重新啟動。目前仍可使用，但較慢。"),
    NOT_WANTED: ("Reason: your configuration asks for this ('gpu_layers' is 0).", "原因：您的設定要求如此（gpu_layers 為 0）。"),
    NOT_ALL_FITS: ("Reason: not all of it fits on the card, or your configuration keeps a part outside. Closing programs that "
                   "use the card can make room for more.",
                   "原因：顯示卡放不下整個模型，或您的設定把一部分留在顯示卡以外。關閉使用顯示卡的程式可以騰出更多空間。")}


def status_word(found: Placement, *, planned_for_card: bool) -> str:
    return READY_ON_PROCESSOR if found.place == PROCESSOR_ONLY and planned_for_card else READY


def explain(found: Placement) -> tuple[str, str]:
    """One line in English and one in Chinese."""
    first, second = _PLACES.get(found.place, _UNKNOWN), _REASONS.get(found.reason, ("", ""))
    sizes = ("", "")
    if found.card_mib is not None and found.host_mib is not None:
        layers = f", {found.layers_on_card}/{found.layers} layers" if found.layers else ""
        sizes = (f"The server reports {found.card_mib} MiB on the card{layers} and {found.host_mib} MiB outside it.",
                 f"伺服器回報：顯示卡上 {found.card_mib} MiB，顯示卡以外 {found.host_mib} MiB。")
    return " ".join(item for item in (first[0], sizes[0], second[0]) if item), "".join((first[1], sizes[1], second[1]))
