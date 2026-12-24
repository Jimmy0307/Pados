// SPDX-License-Identifier: AGPL-3.0-only
// Kept plans, what PADOS can do, the checks of a project, and where the keys of cloud models are kept.
export const engineEn = {
  "plan.fullText": "Read the complete plan",
  "error.PROVIDER_ENDPOINT_ON_ANOTHER_COMPUTER": "A direct connection works only with a model server on this computer. To use a model on another computer, install PADOS there and run it as a compute node (pados node serve).",
  "providers.code.PROVIDER_ENDPOINT_ON_ANOTHER_COMPUTER": "A direct connection works only with a model server on this computer. To use a model on another computer, install PADOS there and run it as a compute node (pados node serve).",
  "error.PROVIDER_ENDPOINT_NOT_A_LOCAL_BASE": "Write only the address and port, for example http://127.0.0.1:1234, with http and without a path such as /v1.",
  "providers.code.PROVIDER_ENDPOINT_NOT_A_LOCAL_BASE": "Write only the address and port, for example http://127.0.0.1:1234, with http and without a path such as /v1.",
  "error.PLAN_CONTENT_CHANGED": "The stored plan is not the one that was approved, so nothing was run. Make a new plan.",
} as const;

export const engineZhTW: Record<keyof typeof engineEn, string> = {
  "plan.fullText": "閱讀完整計畫",
  "error.PROVIDER_ENDPOINT_ON_ANOTHER_COMPUTER": "直接連線只能用於本機上的模型伺服器。要使用另一台電腦的模型，請在該電腦安裝 PADOS，並以計算節點方式執行（pados node serve）。",
  "providers.code.PROVIDER_ENDPOINT_ON_ANOTHER_COMPUTER": "直接連線只能用於本機上的模型伺服器。要使用另一台電腦的模型，請在該電腦安裝 PADOS，並以計算節點方式執行（pados node serve）。",
  "error.PROVIDER_ENDPOINT_NOT_A_LOCAL_BASE": "請只填寫位址與連接埠，例如 http://127.0.0.1:1234，使用 http，且不含 /v1 之類的路徑。",
  "providers.code.PROVIDER_ENDPOINT_NOT_A_LOCAL_BASE": "請只填寫位址與連接埠，例如 http://127.0.0.1:1234，使用 http，且不含 /v1 之類的路徑。",
  "error.PLAN_CONTENT_CHANGED": "儲存的計畫與核准的內容不同，因此沒有執行。請重新產生計畫。",
};
