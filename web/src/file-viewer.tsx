// SPDX-License-Identifier: AGPL-3.0-only
// The file viewer: a dialog that shows one file (text, Markdown, JSON, a table, an image or a PDF) with its name, size and
// SHA-256, and offers the download. Every other type is only offered as a download. No file content becomes HTML.
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactElement } from "react";
import { useDialog } from "./dialog";
import { ErrorGuard } from "./error-guard";
import { fileKind, parseCsv, prettyJson, SHOWN_CHARACTERS, SHOWN_ROWS, chartAddress, type FileKind, type ViewerFile } from "./files";
import { useT } from "./i18n";
import { Failed, Loading, MarkdownPreview } from "./product-ui";
import { findQuote, markedPieces, type Place } from "./quote-place";
import { formatBytes } from "./resources";

const PdfView = lazy(() => import("./pdf-view"));

type FileViewerProps = { title: string; load: () => Promise<ViewerFile>; onClose: () => void; note?: string; chart?: boolean;
  /** The quotation to open the file at. */
  place?: Place };
type Loaded = { file: ViewerFile | null; error: unknown };

function useFile(load: () => Promise<ViewerFile>): Loaded & { retry: () => void } {
  const [state, setState] = useState<Loaded>({ file: null, error: null });
  const [attempt, setAttempt] = useState(0);
  const [read] = useState(() => load);  // the file of this dialog; a new render of the page behind it does not read again
  useEffect(() => {
    let live = true;
    read().then((file) => { if (live) setState({ file, error: null }); }, (error: unknown) => { if (live) setState({ file: null, error }); });
    return () => { live = false; };
  }, [read, attempt]);
  return { ...state, retry: () => { setState({ file: null, error: null }); setAttempt(attempt + 1); } };
}

/** An address for the bytes that only this page can open; it is given back when the viewer closes. */
function useObjectUrl(file: ViewerFile, type: string): string {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const made = URL.createObjectURL(new Blob([file.data], { type }));
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [file, type]);
  return url;
}

export function FileViewer({ title, load, onClose, note, chart = false, place }: FileViewerProps): ReactElement {
  const t = useT();
  const box = useDialog<HTMLDivElement>(onClose);
  const { file, error, retry } = useFile(load);
  return <div className="viewer-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <div ref={box} className="viewer" role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} data-testid="file-viewer">
      <header className="viewer-head"><h2>{title}</h2><button className="control-button" type="button" onClick={onClose}>{t("viewer.close")}</button></header>
      {!file && !error && <Loading />}
      {Boolean(error) && <Failed error={error} onRetry={retry} />}
      {file && <FileFacts file={file} />}
      {note && <p className="control-muted">{note}</p>}
      {file && chart && file.mediaType === "image/svg+xml" && <Picture url={chartAddress(file.data)} name={title} />}
      {file && !chart && <FileBody file={file} kind={fileKind(file.mediaType)} place={place} />}
    </div>
  </div>;
}

function FileFacts({ file }: { file: ViewerFile }): ReactElement {
  const t = useT();
  const url = useObjectUrl(file, "application/octet-stream");
  return <div className="viewer-facts">
    <span><strong>{file.name}</strong> · {formatBytes(file.data.byteLength)}</span>
    <small>SHA-256 <code>{file.sha256}</code></small>
    <a className="control-button" href={url || undefined} download={file.name}>{t("viewer.download")}</a>
  </div>;
}

function FileBody({ file, kind, place }: { file: ViewerFile; kind: FileKind; place?: Place }): ReactElement {
  const t = useT();
  if (kind === "image") return <ImageBody file={file} />;
  // The PDF part is a separate download from this server: when it does not arrive, the file can still be downloaded.
  if (kind === "pdf") return <ErrorGuard fallback={<p role="alert">{t("viewer.pdf.failed")}</p>}><Suspense fallback={<Loading />}><PdfView data={file.data} place={place} /></Suspense></ErrorGuard>;
  if (kind === "other") return <p>{t("viewer.other")}{place && <> {t("library.place.look", { place: place.label })}</>}</p>;
  if (place) return <PlaceBody file={file} place={place} />;
  return <TextBody file={file} kind={kind} />;
}

function ImageBody({ file }: { file: ViewerFile }): ReactElement {
  return <Picture url={useObjectUrl(file, file.mediaType)} name={file.name} />;
}

function Picture({ url, name }: { url: string; name: string }): ReactElement {
  const t = useT();
  const [failed, setFailed] = useState(false);
  if (failed) return <p role="alert">{t("viewer.image.failed")}</p>;
  return url ? <img className="viewer-image" src={url} alt={name} onError={() => setFailed(true)} /> : <Loading />;
}

function TextBody({ file, kind }: { file: ViewerFile; kind: FileKind }): ReactElement {
  const t = useT();
  const text = useMemo(() => new TextDecoder().decode(file.data), [file]);
  const cut = text.length > SHOWN_CHARACTERS;
  const shown = text.slice(0, SHOWN_CHARACTERS);
  const table = useMemo(() => (kind === "csv" ? parseCsv(shown) : null), [kind, shown]);
  return <div className="viewer-text" tabIndex={0} role="group" aria-label={t("viewer.content")}>
    {(cut || table?.cut) && <p className="control-muted">{t(table?.cut ? "viewer.cut.rows" : "viewer.cut.text", { count: table?.cut ? SHOWN_ROWS : SHOWN_CHARACTERS })}</p>}
    {text === "" ? <p className="product-empty">{t("viewer.empty")}</p>
      : table ? <CsvBody rows={table.rows} />
        : kind === "markdown" ? <MarkdownPreview source={shown} />
          : <pre className="product-pre">{kind === "json" && !cut ? prettyJson(shown) : shown}</pre>}
  </div>;
}

/** The file as plain text, opened at the quotation: only then is what is marked exactly what is in the file. */
function PlaceBody({ file, place }: { file: ViewerFile; place: Place }): ReactElement {
  const t = useT();
  const mark = useRef<HTMLElement>(null);
  const text = useMemo(() => new TextDecoder().decode(file.data), [file]);
  const ranges = useMemo(() => findQuote(text, place.quote), [text, place.quote]);
  const pieces = markedPieces(text, ranges, SHOWN_CHARACTERS);
  const first = pieces.findIndex((piece) => piece.marked);
  useEffect(() => { mark.current?.scrollIntoView({ block: "center" }); }, []);
  return <><p className="control-muted">{t(ranges.length ? "library.place.found" : "library.place.look", { place: place.label })}{text.length > SHOWN_CHARACTERS && <> {t("viewer.cut.text", { count: SHOWN_CHARACTERS })}</>}</p>
    <div className="viewer-text" tabIndex={0} role="group" aria-label={t("viewer.content")}><pre className="product-pre">{pieces.map((piece, index) => piece.marked
      ? <mark key={index} ref={index === first ? mark : undefined}>{piece.text}</mark> : piece.text)}</pre></div></>;
}

function CsvBody({ rows }: { rows: readonly string[][] }): ReactElement {
  const [head = [], ...body] = rows;
  return <table className="viewer-table"><thead><tr>{head.map((cell, index) => <th key={index} scope="col">{cell}</th>)}</tr></thead>
    <tbody>{body.map((row, at) => <tr key={at}>{row.map((cell, index) => <td key={index}>{cell}</td>)}</tr>)}</tbody></table>;
}
