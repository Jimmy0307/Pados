// SPDX-License-Identifier: AGPL-3.0-only
// Pictures of the next question: from this computer, from the project folder, or made by a local model. A picture goes
// only with the question it is chosen for. Whether the model may get it is decided by the server; the form shows why not.
import { useRef, useState, type ReactElement } from "react";
import { reasonKey } from "./chat-view";
import type { ChatModel } from "./chat-api";
import type { ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { PictureThumb } from "./picture-thumb";
import { addFile, addProjectFile, checkSight, discardPicture, listPictures, makePicture, MAX_PICTURES, pictureFiles, pictureMakers, type ChatPicture } from "./pictures-api";
import { useLoad } from "./product-load";
import { Empty, Failed, Loading } from "./product-ui";

const SIZES = ["256x256", "512x512", "768x768", "1024x1024"];
const WISH_MAX = 2000;

type Made = { picture: ChatPicture; redrawn?: boolean };
export type PictureDesk = {
  chosen: string[]; shown: ChatPicture[]; busy: boolean; error: unknown; redrawn: string;
  add: (make: (conversationId: string) => Promise<Made>) => Promise<void>;
  addFiles: (files: File[]) => Promise<void>; toggle: (pictureId: string) => void; remove: (pictureId: string) => Promise<void>; sent: (pictureIds: string[]) => void;
};

/** The pictures of one conversation. ``ensure`` gives the conversation, and makes it when this is its first content. */
export function usePictures(auth: ControlAuth, conversationId: string | null, used: string[], ensure: () => Promise<string>): PictureDesk {
  const [chosen, setChosen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [redrawn, setRedrawn] = useState("");
  const kept = useLoad(conversationId ? () => listPictures(auth, conversationId) : null, [auth, conversationId]);
  const [added, setAdded] = useState<ChatPicture[]>([]);
  const [gone, setGone] = useState<string[]>([]);
  const all = [...(kept.data?.pictures ?? []), ...added].filter((item, at, list) => !gone.includes(item.id) && list.findIndex((one) => one.id === item.id) === at);
  async function act(work: () => Promise<void>): Promise<void> {
    setBusy(true);
    setError(null);
    try { await work(); } catch (failure) { setError(failure); } finally { setBusy(false); }
  }
  async function keep(target: string, make: (conversationId: string) => Promise<Made>): Promise<void> {
    const { picture, redrawn: drawnHere } = await make(target);
    if (drawnHere) setRedrawn(picture.name);
    setGone((now) => now.filter((item) => item !== picture.id));
    setAdded((now) => [...now, picture]);
    setChosen((now) => now.includes(picture.id) || now.length >= MAX_PICTURES ? now : [...now, picture.id]);
  }
  return {
    chosen, busy, redrawn, error: error ?? kept.error, shown: all.filter((item) => chosen.includes(item.id) || !used.includes(item.id)),
    add: (make) => act(async () => { setRedrawn(""); await keep(await ensure(), make); }),
    addFiles: (files) => act(async () => {
      setRedrawn("");
      const target = await ensure();
      for (const file of files) await keep(target, (conversation) => addFile(auth, conversation, file));
    }),
    toggle: (pictureId) => setChosen((now) => now.includes(pictureId) ? now.filter((item) => item !== pictureId) : [...now, pictureId].slice(-MAX_PICTURES)),
    remove: (pictureId) => act(async () => {
      await discardPicture(auth, pictureId);
      setGone((now) => [...now, pictureId]);
      setChosen((now) => now.filter((item) => item !== pictureId));
    }),
    sent: (pictureIds) => { setChosen((now) => now.filter((item) => !pictureIds.includes(item))); setRedrawn(""); }, // one that was added meanwhile stays
  };
}

type TrayProps = { auth: ControlAuth; projectId: string; desk: PictureDesk; used: string[]; model: ChatModel | undefined; blocked: boolean; onChecked: () => void };

export function PictureTray({ auth, projectId, desk, used, model, blocked, onChecked }: TrayProps): ReactElement {
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState<"files" | "make" | "">("");
  const full = desk.chosen.length >= MAX_PICTURES;
  const off = blocked || desk.busy;
  return <section className="chat-pictures" aria-label={t("picture.title")} data-testid="chat-pictures">
    <div className="product-actions">
      <button className="control-button" type="button" disabled={off || full} onClick={() => input.current?.click()}>{t(desk.busy ? "picture.adding" : "picture.add")}</button>
      <input ref={input} hidden type="file" name="pictures" accept="image/*" multiple aria-label={t("picture.add")}
        onChange={(event) => { const files = Array.from(event.target.files ?? []); event.target.value = ""; if (files.length) void desk.addFiles(files.slice(0, MAX_PICTURES - desk.chosen.length)); }} />
      <button className="control-button" type="button" disabled={blocked} aria-expanded={open === "files"} onClick={() => setOpen(open === "files" ? "" : "files")}>{t("picture.fromProject")}</button>
      <button className="control-button" type="button" disabled={blocked} aria-expanded={open === "make"} onClick={() => setOpen(open === "make" ? "" : "make")}>{t("picture.make")}</button>
    </div>
    {open === "files" && <ProjectPictures auth={auth} projectId={projectId} disabled={off || full} onPick={(path) => void desk.add((conversation) => addProjectFile(auth, projectId, conversation, path))} />}
    {open === "make" && <MakePicture auth={auth} projectId={projectId} busy={off} onMake={(wish) => void desk.add((conversation) => makePicture(auth, conversation, wish))} />}
    {desk.redrawn && <p className="control-muted" role="status">{t("picture.redrawn", { name: desk.redrawn })}</p>}
    {Boolean(desk.error) && <Failed error={desk.error} />}
    {desk.shown.length > 0 && <div className="chat-picture-list">{desk.shown.map((picture) => <PictureThumb key={picture.id} auth={auth} picture={picture}>
      <label className="chat-check"><input type="checkbox" checked={desk.chosen.includes(picture.id)} disabled={full && !desk.chosen.includes(picture.id)} onChange={() => desk.toggle(picture.id)} /> {t("picture.send")}</label>
      {!used.includes(picture.id) && <button className="control-button" type="button" disabled={off} aria-label={t("picture.removeNamed", { name: picture.name })} onClick={() => void desk.remove(picture.id)}>{t("picture.remove")}</button>}
    </PictureThumb>)}</div>}
    {desk.chosen.length > 0 && <small className="control-muted">{t("picture.once", { count: desk.chosen.length, max: MAX_PICTURES })}</small>}
    {desk.chosen.length > 0 && model && <SightNote auth={auth} projectId={projectId} model={model} onChecked={onChecked} />}
  </section>;
}

/** Why the chosen model gets no picture. An unknown ability can be checked with a made picture. */
function SightNote({ auth, projectId, model, onChecked }: { auth: ControlAuth; projectId: string; model: ChatModel; onChecked: () => void }): ReactElement | null {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const sight = model.pictures;
  if (sight?.supported) return null;
  async function check(): Promise<void> {
    setBusy(true);
    setError(null);
    try { await checkSight(auth, projectId, model.provider_id, model.model_ref); onChecked(); } catch (failure) { setError(failure); } finally { setBusy(false); }
  }
  const code = sight?.code ?? "MODEL_SIGHT_UNKNOWN";
  return <div className="product-state product-state-blocked" role="status" data-testid="picture-blocked"><span>{t(reasonKey(code))}</span>
    {sight?.basis !== "RUNTIME" && <><button className="control-button" type="button" disabled={busy} onClick={() => void check()}>{t(busy ? "picture.checking" : "picture.check")}</button>
      <small className="control-muted">{t(model.measured ? "picture.check.help" : "picture.check.paid")}</small></>}
    {Boolean(error) && <Failed error={error} />}</div>;
}

function ProjectPictures({ auth, projectId, disabled, onPick }: { auth: ControlAuth; projectId: string; disabled: boolean; onPick: (path: string) => void }): ReactElement {
  const t = useT();
  const found = useLoad(() => pictureFiles(auth, projectId), [auth, projectId]);
  if (found.error) return <Failed error={found.error} onRetry={found.reload} />;
  if (!found.data) return <Loading />;
  if (!found.data.files.length) return <Empty messageKey="picture.noFiles" />;
  return <ul className="chat-list chat-documents" data-testid="project-pictures">{found.data.files.map((file) => <li key={file.path}>
    <button className="control-button" type="button" disabled={disabled || file.too_large} onClick={() => onPick(file.path)}>{file.path}</button>
    {file.too_large && <small className="control-muted"> {t("error.PICTURE_TOO_LARGE")}</small>}</li>)}</ul>;
}

function MakePicture({ auth, projectId, busy, onMake }: { auth: ControlAuth; projectId: string; busy: boolean; onMake: (wish: { provider_id: string; prompt: string; size: string }) => void }): ReactElement {
  const t = useT();
  const found = useLoad(() => pictureMakers(auth, projectId), [auth, projectId]);
  const [prompt, setPrompt] = useState("");
  const [size, setSize] = useState("512x512");
  const [provider, setProvider] = useState("");
  if (found.error) return <Failed error={found.error} onRetry={found.reload} />;
  if (!found.data) return <Loading />;
  const { makers, code } = found.data;
  if (!makers.length) return <p className="control-muted" data-testid="no-maker">{t(reasonKey(code ?? "NO_IMAGE_PROVIDER"))}</p>;
  const maker = provider || makers[0].provider_id;
  return <fieldset className="chat-documents work-fields" data-testid="make-picture"><legend>{t("picture.make")}</legend>
    <label className="chat-field">{t("picture.make.what")}<textarea className="control-input" name="picture-prompt" rows={2} maxLength={WISH_MAX} value={prompt} onChange={(event) => setPrompt(event.target.value)} /></label>
    <label className="chat-field">{t("picture.make.with")}<select className="control-input" name="picture-maker" value={maker} onChange={(event) => setProvider(event.target.value)}>
      {makers.map((item) => <option key={item.provider_id} value={item.provider_id}>{item.model} · {item.name}</option>)}</select></label>
    <label className="chat-field">{t("picture.make.size")}<select className="control-input" name="picture-size" value={size} onChange={(event) => setSize(event.target.value)}>
      {SIZES.map((item) => <option key={item} value={item}>{item.replace("x", " × ")}</option>)}</select></label>
    <button className="control-button" type="button" disabled={busy || !prompt.trim()} onClick={() => onMake({ provider_id: maker, prompt: prompt.trim(), size })}>{t(busy ? "picture.making" : "picture.make.go")}</button>
    <small className="control-muted">{t("picture.make.help")}</small></fieldset>;
}
