// SPDX-License-Identifier: AGPL-3.0-only
// Kept plans, what PADOS can do, the checks of a project, and where the keys of cloud models are kept.
export const engineEn = {
  "plan.fullText": "Read the complete plan",
  "error.PLAN_CONTENT_CHANGED": "The stored plan is not the one that was approved, so nothing was run. Make a new plan.",
} as const;

export const engineZhTW: Record<keyof typeof engineEn, string> = {
  "plan.fullText": "閱讀完整計畫",
  "error.PLAN_CONTENT_CHANGED": "儲存的計畫與核准的內容不同，因此沒有執行。請重新產生計畫。",
};
