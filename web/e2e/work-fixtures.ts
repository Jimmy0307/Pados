// SPDX-License-Identifier: AGPL-3.0-only
// Synthetic answers of the work request routes, shared by the mocked specs. No real request, approval or run is touched.
import type { Page, Request, Route } from "@playwright/test";

export const requestId = "77777777-0000-4000-8000-000000000007";
const label = (zh: string, en: string) => ({ zh, en });
const field = (name: string, kind: string, zh: string, en: string, more: object = {}) => ({ name, kind, label: label(zh, en), maximum: 1, help: null, required: true, formats: [], choices: [], columns: [], ...more });
const kind = (id: string, zh: string, en: string, runs: string, inputs: object[] = [], refusal: string | null = null) =>
  ({ id, version: "1", label: label(zh, en), help: label(`${zh}說明。`, `${en} help.`), runs, acceptable: runs !== "LOCAL_MODEL", inputs, outputs: [], refusal });

export const kinds = [
  kind("CHECK_LINKS", "檢查 Markdown 連結", "Check Markdown links", "LINK_CHECK"),
  kind("SUMMARIZE", "摘要文字或文件", "Summarize text or documents", "LOCAL_MODEL", [], "LOCAL_MODEL_NOT_READY"),
  kind("SPREADSHEET_TO_CSV", "試算表轉 CSV", "Spreadsheet to CSV", "TOOL", [field("document", "DOCUMENTS", "文件", "Document", { formats: ["XLSX", "CSV"] })]),
  kind("DRAWING_COMPARE", "比較 DXF 圖面的兩個版本", "Compare two versions of a DXF drawing", "TOOL", [field("before", "DOCUMENTS", "之前的版本", "Version before", { formats: ["DXF"] }), field("after", "DOCUMENTS", "之後的版本", "Version after", { formats: ["DXF"] })]),
  kind("FCM_SIMULATION", "模糊認知圖", "Fuzzy cognitive map", "TOOL", [field("table", "TEXT", "表格", "Table", { maximum: 12_000, required: false }), field("rounds", "NUMBER", "次數", "Rounds", { minimum: 1, maximum: 1000 })]),
  kind("CODE_NAME_PLACES", "找出名稱在哪裡定義、在哪裡使用", "Find where a name is defined and used", "TOOL", [
    field("server", "CHOICE", "語言伺服器", "Language server", { choices: [{ value: "pyright", label: label("Pyright 1.1.414", "Pyright 1.1.414") }] }),
    field("file", "TEXT", "檔案", "File", { maximum: 190 }), field("line", "NUMBER", "行號", "Line", { minimum: 1, maximum: 1_000_000 }),
    field("name", "TEXT", "這一行中的名稱", "Name on that line", { maximum: 190 }),
    field("column", "NUMBER", "第幾個字元", "Character in the line", { minimum: 1, maximum: 1_000_000, required: false })]),
  kind("CODE_PROBLEMS", "列出語言伺服器回報的程式問題", "List the problems a language server reports", "TOOL", [field("server", "CHOICE", "語言伺服器", "Language server", { choices: [] })], "LANGUAGE_SERVERS_NONE"),
  kind("EIGHT_D_REPORT", "8D 報告", "8D report", "TOOL", [
    field("facts", "TABLE", "事實", "Facts", { maximum: 60, columns: [
      { name: "section", label: label("段落", "Section"), required: true, maximum: 50, choices: [{ value: "D1", label: label("D1 團隊", "D1 Team") }, { value: "D2", label: label("D2 問題", "D2 Problem") }] },
      { name: "fact", label: label("內容", "Fact"), required: true, maximum: 500, choices: [] }] }),
    field("language", "CHOICE", "報告語言", "Report language", { choices: [{ value: "zh", label: label("中文", "Chinese") }, { value: "en", label: label("英文", "English") }] })]),
];

export const requestRun = (change: object = {}) => ({
  id: requestId, project_id: "p", project_name: "Synthetic", title: "Check the docs links", text: "Run the check.", state: "WAITING_APPROVAL", loop_id: null, loop_status: null,
  step: { work_kind: "CHECK_LINKS", command_id: "markdown_reference_check", inputs: {}, input_lines: [], draft: false },
  approval: { id: "a-work", status: "PENDING", version: 1, expires_at: null, proposal_summary: "markdown_reference_check (LOW)" }, ...change });

/** Answers the kinds, the project list and one asked request; every write is kept in ``writes``. */
export async function answerWork(page: Page, projectId: string, writes: Request[], reply?: (route: Route) => Promise<void> | undefined): Promise<void> {
  await page.route("**/control/projects", (route) => route.fulfill({ json: { projects: [{ id: projectId, name: "Synthetic" }] } }));
  await page.route("**/control/work-kinds*", (route) => route.fulfill({ json: { kinds, problems: [] } }));
  await page.route(`**/control/work-requests/${requestId}/run`, (route) => route.fulfill({ json: { run: requestRun({ project_id: projectId }) } }));
  await page.route("**/control/projects/*/work-requests", (route) => {
    writes.push(route.request());
    return reply?.(route) ?? route.fulfill({ json: { run: requestRun({ project_id: projectId }) } });
  });
}
