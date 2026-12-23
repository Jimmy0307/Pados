import { expect, test, type Page, type Request } from "@playwright/test";
import { createHash } from "node:crypto";
import { mockShell, projectId } from "./shell-fixture";

// Mocked API: pictures in the chat, model downloads and the state of both. The answers are fixtures; the server's own
// decisions are covered by tests/integration/test_chat_pictures_postgres.py and tests/model_downloads.
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64");
const picture = { id: "i1", name: "pump.png", origin: "UPLOAD", made_by: null, media_type: "image/png", width: 64, height: 64, size_bytes: PNG.length, sha256: "a".repeat(64) };
const model = { provider_id: "ollama-local", provider_kind: "ollama", provider_name: "Ollama", model: "sees:1b", model_ref: "ollama/sees:1b@sha256:aa", usable: true, code: null, reasons: [], measured: true, streaming: true, context_window: 8192 };
const unknown = { supported: null, basis: "UNKNOWN", checked_at: null, code: "MODEL_SIGHT_UNKNOWN" };
const offer = { offer_id: "f".repeat(64), kind: "OLLAMA", name: "small-vision:1b", source: "https://registry.example/v2", digest: "b".repeat(64), digest_basis: "REGISTRY_MANIFEST", size_bytes: 1_900_000_000, licence: "Apache License",
  licence_text: "Apache License 2.0", has_projector: true, files: 5, disk: { needed_bytes: 1_900_000_000, free_bytes: 9e10, spare_bytes: 1e9, enough: true } };

const path = (request: Request) => new URL(request.url()).pathname;
const noSideScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

async function chat(page: Page, writes: Request[]): Promise<void> {
  let checked = false;
  await mockShell(page);
  await page.route("**/control/chat/**", (route) => {
    const request = route.request();
    const at = path(request);
    if (request.method() !== "GET") writes.push(request);
    if (at === "/control/chat/models") return route.fulfill({ json: { classification: "INTERNAL", models: [{ ...model, pictures: checked ? { supported: true, basis: "CHECK", checked_at: "2026-12-24T00:00:00Z", code: null } : unknown }] } });
    if (at === "/control/chat/picture-check") { checked = true; return route.fulfill({ json: { pictures: { supported: true, basis: "CHECK", checked_at: null, code: null } } }); }
    if (at === "/control/chat/picture-files") return route.fulfill({ json: { files: [{ path: "photos/a.png", size: 9, too_large: false }, { path: "photos/huge.png", size: 9e9, too_large: true }] } });
    if (at === "/control/chat/picture-makers") return route.fulfill({ json: { code: "NO_IMAGE_PROVIDER", makers: [] } });
    if (at === "/control/chat/pictures/i1") return route.fulfill({ body: PNG, contentType: "image/png", headers: { "Content-Disposition": 'attachment; filename="pump.png"', "X-PADOS-SHA256": picture.sha256 } });
    if (at.endsWith("/discard")) return route.fulfill({ json: { discarded: "i1" } });
    if (at.endsWith("/pictures") || at.endsWith("/picture-files")) return route.fulfill({ json: request.method() === "GET" ? { pictures: [] } : { picture } });
    if (at === "/control/chat/conversations") return route.fulfill({ json: request.method() === "GET" ? { conversations: [] } : { conversation: { id: "c1", project_id: projectId, title: "x" } } });
    return route.fulfill({ status: 409, json: { detail: "MODEL_NOT_AUTHORIZED", error: { code: "MODEL_NOT_AUTHORIZED" } } });
  });
  await page.goto("/operator.html#/chat");
}

test("a picture from disk is shown, and goes only to a model that passed a check", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const writes: Request[] = [];
  await chat(page, writes);
  await page.locator("textarea[name=question]").fill("What is on it?");
  await page.locator("input[name=pictures]").setInputFiles({ name: "pump.png", mimeType: "image/png", buffer: PNG });
  const shown = page.getByTestId("picture-i1");
  await expect(shown.locator("img")).toBeVisible();
  await expect(shown).toContainText("768");
  expect(writes[1].postDataBuffer()?.equals(PNG)).toBe(true);
  const send = page.getByRole("button", { name: "送出", exact: true });
  await expect(send).toBeDisabled();
  await expect(page.getByTestId("picture-blocked")).toContainText("不確定此模型能否看圖片");
  await page.getByRole("button", { name: "檢查它能否看圖" }).click();
  await expect(page.getByTestId("picture-blocked")).toHaveCount(0);
  await send.click();
  await expect.poll(() => writes.map(path)).toEqual(["/control/chat/conversations", "/control/chat/conversations/c1/pictures", "/control/chat/picture-check", "/control/chat/conversations/c1/messages"]);
  expect(writes[3].postDataJSON()).toMatchObject({ pictures: ["i1"], question: "What is on it?" });
  await expect(shown).toBeVisible();  // the question was refused, so the picture is still chosen
  expect(await noSideScroll(page)).toBe(true);
});

// A photograph as a telephone stores it: 60 x 40 pixels, red at the top left, and a tag that says "turn me to the right".
// Upright it is 40 x 60 with the red at the top right. Everything else is blue.
const TAG_BYTES = 36;
const sidewaysPhoto = (page: Page, turn: number) => page.evaluate(async (orientation) => {
  const canvas = Object.assign(document.createElement("canvas"), { width: 60, height: 40 });
  const paper = canvas.getContext("2d")!;
  paper.fillStyle = "blue"; paper.fillRect(0, 0, 60, 40);
  paper.fillStyle = "red"; paper.fillRect(0, 0, 24, 16);
  const plain = new Uint8Array(await (await new Promise<Blob>((done) => { canvas.toBlob((blob) => done(blob!), "image/jpeg", 1); })).arrayBuffer());
  const tag = [0xff, 0xe1, 0, 34, 0x45, 0x78, 0x69, 0x66, 0, 0, 0x4d, 0x4d, 0, 0x2a, 0, 0, 0, 8, 0, 1, 1, 0x12, 0, 3, 0, 0, 0, 1, 0, orientation, 0, 0, 0, 0, 0, 0];
  return [...plain.slice(0, 2), ...tag, ...plain.slice(2)];
}, turn);
/** The stored pixels. A browser follows the tag, so this is only for a file that has none. */
const rawPixels = (page: Page, data: Buffer) => page.evaluate(async (bytes) => {
  const bitmap = await createImageBitmap(new Blob([new Uint8Array(bytes)], { type: "image/jpeg" }));
  const canvas = Object.assign(document.createElement("canvas"), { width: bitmap.width, height: bitmap.height });
  const paper = canvas.getContext("2d")!;
  paper.drawImage(bitmap, 0, 0);
  const colour = (x: number, y: number) => { const [red, , blue] = paper.getImageData(x, y, 1, 1).data; return red > 180 && blue < 80 ? "red" : blue > 180 && red < 80 ? "blue" : "other"; };
  const right = bitmap.width - 4, low = bitmap.height - 4;
  return { width: bitmap.width, height: bitmap.height, corners: [colour(3, 3), colour(right, 3), colour(3, low), colour(right, low)] };
}, [...data]);
const UPRIGHT = { width: 40, height: 60, corners: ["blue", "red", "blue", "blue"] };

for (const [from, turn, seen] of [["disk", 6, UPRIGHT], ["the project", 6, UPRIGHT],
  ["disk, upside down", 3, { width: 60, height: 40, corners: ["blue", "blue", "blue", "red"] }]] as const) {
  test(`a photograph on its side from ${from} is handed over with upright pixels`, async ({ page }) => {
    const writes: Request[] = [];
    await chat(page, writes);
    const photo = Buffer.from(await sidewaysPhoto(page, turn));
    const stored = await rawPixels(page, Buffer.concat([photo.subarray(0, 2), photo.subarray(2 + TAG_BYTES)]));
    expect(stored).toEqual({ width: 60, height: 40, corners: ["red", "blue", "blue", "blue"] });  // what a model would see
    const onItsSide = { status: 422, json: { detail: "PICTURE_LIES_ON_ITS_SIDE", error: { code: "PICTURE_LIES_ON_ITS_SIDE" } } };
    await page.route("**/control/chat/conversations/c1/picture*", (route) => {
      const request = route.request();
      if (request.method() === "GET") return route.fallback();
      const lying = path(request).endsWith("/picture-files") || request.postDataBuffer()?.includes("Exif");
      if (!lying) return route.fallback();
      writes.push(request);
      return route.fulfill(onItsSide);
    });
    await page.route("**/control/chat/picture-files/content**", (route) => route.fulfill({ body: photo, contentType: "image/jpeg",
      headers: { "Content-Disposition": 'attachment; filename="side.jpg"', "X-PADOS-SHA256": "c".repeat(64), "X-PADOS-SOURCE-SHA256": "d".repeat(64) } }));
    if (from === "the project") {
      await page.getByRole("button", { name: "從專案資料夾選擇" }).click();
      await page.getByRole("button", { name: "photos/a.png" }).click();
    } else await page.locator("input[name=pictures]").setInputFiles({ name: "side.jpg", mimeType: "image/jpeg", buffer: photo });
    await expect(page.getByTestId("picture-i1")).toBeVisible();
    await expect(page.getByTestId("chat-pictures")).toContainText("側放");
    const sent = writes.at(-1)!;
    const handed = sent.postDataBuffer()!;
    expect(handed.includes("Exif")).toBe(false);
    expect(await rawPixels(page, handed)).toEqual(seen);
    const query = new URL(sent.url()).searchParams;
    expect(query.get("file_name")).toBe("side.jpg");
    expect(query.get("original_sha256")).toBe(from === "the project" ? "d".repeat(64) : createHash("sha256").update(photo).digest("hex"));
  });
}

test("a picture of the project is chosen and taken back, and making one says what is missing", async ({ page }) => {
  const writes: Request[] = [];
  await chat(page, writes);
  await page.getByRole("button", { name: "從專案資料夾選擇" }).click();
  await expect(page.getByRole("button", { name: "photos/huge.png" })).toBeDisabled();
  await page.getByRole("button", { name: "photos/a.png" }).click();
  await expect(page.getByTestId("picture-i1")).toBeVisible();
  expect(writes[1].postDataJSON()).toEqual({ path: "photos/a.png" });
  await page.getByRole("button", { name: "移除 pump.png" }).click();
  await expect(page.getByTestId("picture-i1")).toHaveCount(0);
  await page.getByRole("button", { name: "產生圖片", exact: true }).click();
  await expect(page.getByTestId("no-maker")).toContainText("沒有能產生圖片的連線");
});

test("a paired browser sees downloads and gets the command, not a button that would be refused", async ({ page }) => {
  await mockShell(page);
  await page.goto("/operator.html#/models");
  const downloads = page.getByTestId("model-downloads");
  await downloads.locator("input[name=download-source]").fill("small-vision:1b");
  await expect(downloads.getByTestId("model-command")).toHaveText("pados model pull small-vision:1b");
  await expect(downloads.getByRole("button", { name: /^(下載|取消|繼續|顯示大小與使用條款)$/ })).toHaveCount(0);
  await expect(downloads.getByTestId("download-d1")).toContainText("中途停止");
  await expect(page.getByTestId("feature-MAKE_PICTURES")).toHaveAttribute("data-state", "NOT_HERE");
});

test("with the control token, a download starts after its size and licence were confirmed", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const writes: Request[] = [];
  await mockShell(page, { paired: false });
  const row = { id: "d1", kind: "OLLAMA", name: offer.name, source: offer.source, digest: offer.digest, licence: offer.licence, size_bytes: offer.size_bytes, done_bytes: 1e9, code: null, updated_at: "2026-12-24T00:00:00Z" };
  let state = "";
  await page.route("**/control/model-downloads**", (route) => {
    const request = route.request();
    if (request.method() !== "GET") writes.push(request);
    if (path(request).endsWith("/offer")) return route.fulfill({ json: { offer } });
    if (path(request).endsWith("/cancel")) state = "CANCELLED";
    else if (request.method() === "POST") state = "RUNNING";
    return route.fulfill({ json: { downloads: state ? [{ ...row, state }] : [], download: { ...row, state } } });
  });
  await page.goto("/operator.html#/models");
  await page.locator(".control-token-fallback summary").click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
  const downloads = page.getByTestId("model-downloads");
  await downloads.locator("input[name=download-source]").fill(offer.name);
  await downloads.getByRole("button", { name: "顯示大小與使用條款" }).click();
  await expect(downloads.getByTestId("download-offer")).toContainText("Apache License");
  const start = downloads.getByRole("button", { name: "下載", exact: true });
  await expect(start).toBeDisabled();
  await downloads.getByRole("checkbox").check();
  await start.click();
  await downloads.getByRole("button", { name: "取消", exact: true }).click();
  await expect(downloads.getByTestId("download-d1")).toContainText("已由您取消");
  expect(writes.map(path)).toEqual(["/control/model-downloads/offer", "/control/model-downloads", "/control/model-downloads/d1/cancel"]);
  expect(writes[1].postDataJSON()).toEqual({ model: offer.name, offer_id: offer.offer_id });
  expect(await noSideScroll(page)).toBe(true);
});
