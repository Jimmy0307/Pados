// SPDX-License-Identifier: AGPL-3.0-only
// Pictures: the ones of a conversation, the files of a project, models that make one, and what works on this computer.
// The server reads the real type from the content, removes metadata and checks every limit again.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import { fetchFile, sha256Of, type ViewerFile } from "./files";
import { HttpError } from "./http";

type Fetcher = typeof fetch | undefined;
const id = (value: string) => encodeURIComponent(value);
const post = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

/** The same limits as pados.pictures.contract. */
export const MAX_PICTURES = 4;
export const MAX_BYTES = 8 * 1024 * 1024;
const SHRINK_TO = 2048;
const AS_THEY_ARE: ReadonlySet<string> = new Set(["image/png", "image/jpeg"]);

/** Whether a model sees pictures: ``supported`` is null when neither the runtime nor a check has said so. */
export type Sight = { supported: boolean | null; basis: "RUNTIME" | "CHECK" | "UNKNOWN"; checked_at: string | null; code: string | null };
export type MadeBy = { provider_id: string; model: string; prompt: string; size: string };
export type ChatPicture = {
  id: string; name: string; origin: "UPLOAD" | "PROJECT_FILE" | "MODEL"; made_by: MadeBy | null; media_type: string;
  width: number; height: number; size_bytes: number; sha256: string;
};
export type PictureFile = { path: string; size: number; too_large: boolean };
export type Maker = { provider_id: string; model: string; name: string };
export type Feature = { state: "WORKS" | "NOT_HERE"; code: string | null; with: string[]; folder?: string };
export const FEATURES = ["CHAT_PICTURES", "PICTURE_DRAFTS", "OLLAMA_DOWNLOADS", "FILE_DOWNLOADS", "MAKE_PICTURES"] as const;
export type Features = Record<(typeof FEATURES)[number], Feature>;

const chat = (conversationId: string) => `/control/chat/conversations/${id(conversationId)}`;
export const listPictures = (auth: ControlAuth, conversationId: string, f?: Fetcher) =>
  controlRequest<{ pictures: ChatPicture[] }>(`${chat(conversationId)}/pictures`, auth, {}, f);
export const attachPicture = (auth: ControlAuth, conversationId: string, picture: Blob, name: string, original = "", f?: Fetcher) =>
  controlRequest<{ picture: ChatPicture }>(`${chat(conversationId)}/pictures?file_name=${id(name)}${original && `&original_sha256=${original}`}`, auth,
    { method: "POST", body: picture, headers: { "Content-Type": "application/octet-stream" } }, f);
export const attachProjectPicture = (auth: ControlAuth, conversationId: string, path: string, f?: Fetcher) =>
  controlRequest<{ picture: ChatPicture }>(`${chat(conversationId)}/picture-files`, auth, post({ path }), f);
export const discardPicture = (auth: ControlAuth, pictureId: string, f?: Fetcher) =>
  controlRequest<{ discarded: string }>(`/control/chat/pictures/${id(pictureId)}/discard`, auth, { method: "POST" }, f);
export const pictureFiles = (auth: ControlAuth, projectId: string, f?: Fetcher) =>
  controlRequest<{ files: PictureFile[] }>(`/control/chat/picture-files?project_id=${id(projectId)}`, auth, {}, f);
export const checkSight = (auth: ControlAuth, projectId: string, providerId: string, modelRef: string, f?: Fetcher) =>
  controlRequest<{ pictures: Sight }>("/control/chat/picture-check", auth, post({ project_id: projectId, provider_id: providerId, model_ref: modelRef }), f);
export const pictureMakers = (auth: ControlAuth, projectId: string, f?: Fetcher) =>
  controlRequest<{ code: string | null; makers: Maker[] }>(`/control/chat/picture-makers?project_id=${id(projectId)}`, auth, {}, f);
export const makePicture = (auth: ControlAuth, conversationId: string, wish: { provider_id: string; prompt: string; size: string }, f?: Fetcher) =>
  controlRequest<{ picture: ChatPicture }>(`${chat(conversationId)}/made-pictures`, auth, post(wish), f);
export const pictureFeatures = (auth: ControlAuth, f?: Fetcher) => controlRequest<{ features: Features }>("/control/picture-features", auth, {}, f);
/** Read with the page's own authorization, because an <img> address can not carry it. */
export const pictureData = (auth: ControlAuth, pictureId: string): Promise<ViewerFile> => fetchFile(auth, `/control/chat/pictures/${id(pictureId)}`);

/** About how many tokens a picture takes; the same rule as pados.pictures.cost. */
export const pictureTokens = (width: number, height: number): number => Math.max(768, Math.ceil(width / 28) * Math.ceil(height / 28));

export const shrunkSize = (width: number, height: number): { width: number; height: number } => {
  const scale = Math.min(1, SHRINK_TO / Math.max(width, height));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
};

/** Drawn as JPEG the way the browser shows it: upright, with a longest side of 2048 pixels at most. */
async function drawn(source: Blob): Promise<Blob | null> {
  const bitmap = await createImageBitmap(source, { imageOrientation: "from-image" }).catch(() => null);
  if (!bitmap) return null;
  const canvas = document.createElement("canvas");
  Object.assign(canvas, shrunkSize(bitmap.width, bitmap.height));
  const paper = canvas.getContext("2d");
  if (paper) {
    paper.fillStyle = "white";  // JPEG has no transparency
    paper.fillRect(0, 0, canvas.width, canvas.height);
    paper.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  }
  bitmap.close();
  return paper ? new Promise((done) => { canvas.toBlob(done, "image/jpeg", 0.9); }) : null;
}

async function fits(file: File): Promise<boolean> {
  if (!AS_THEY_ARE.has(file.type) || file.size > MAX_BYTES) return false;
  const bitmap = await createImageBitmap(file).catch(() => null);
  if (!bitmap) return true;  // the server says why it can not be used
  const small = Math.max(bitmap.width, bitmap.height) <= SHRINK_TO;
  bitmap.close();
  return small;
}

type Added = { picture: ChatPicture; redrawn: boolean };
const onItsSide = (failure: unknown): boolean => failure instanceof HttpError && failure.code === "PICTURE_LIES_ON_ITS_SIDE";
const asJpeg = (name: string): string => `${name.replace(/\.[^.]*$/, "")}.jpg`;
/** The digest of the file a picture was drawn from, so that the server still finds its level. Only a safe page has it. */
const digestOf = async (file: Blob): Promise<string> => globalThis.crypto?.subtle ? sha256Of(new Uint8Array(await file.arrayBuffer())) : "";

/** PNG and JPEG within the limits go as they are. Another format the browser can open, a larger picture, and one that the
 * server would have to turn are redrawn; the page says so. */
export async function addFile(auth: ControlAuth, conversationId: string, file: File): Promise<Added> {
  let refused: unknown = null;
  if (await fits(file)) {
    try {
      return { ...await attachPicture(auth, conversationId, file, file.name), redrawn: false };
    } catch (failure) {
      if (!onItsSide(failure)) throw failure;
      refused = failure;
    }
  }
  const upright = await drawn(file);
  if (!upright && refused) throw refused;
  if (!upright) return { ...await attachPicture(auth, conversationId, file, file.name), redrawn: false };
  return { ...await attachPicture(auth, conversationId, upright, asJpeg(file.name), await digestOf(file)), redrawn: true };
}

export async function addProjectFile(auth: ControlAuth, projectId: string, conversationId: string, path: string): Promise<Added> {
  try {
    return { ...await attachProjectPicture(auth, conversationId, path), redrawn: false };
  } catch (failure) {
    if (!onItsSide(failure)) throw failure;
    const file = await fetchFile(auth, `/control/chat/picture-files/content?project_id=${id(projectId)}&path=${id(path)}`);
    const upright = await drawn(new Blob([file.data], { type: file.mediaType }));
    if (!upright) throw failure;
    return { ...await attachPicture(auth, conversationId, upright, asJpeg(file.name), file.sourceSha256), redrawn: true };
  }
}
