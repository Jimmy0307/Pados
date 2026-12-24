// SPDX-License-Identifier: AGPL-3.0-only
// One page of a PDF drawn as a picture by PDF.js, which this page brings along (nothing is loaded from the internet). The
// file is read in a worker; its scripts, links, forms and attachments are never used: only the drawing reaches the page.
// Loaded only when a PDF is opened (file-viewer.tsx).
import { useEffect, useRef, useState, type ReactElement } from "react";
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy } from "pdfjs-dist/legacy/build/pdf.mjs";
import { useT } from "./i18n";
import { Loading } from "./product-ui";
import { quoteBoxes, type Box, type Place } from "./quote-place";

const WORKER = import.meta.glob("../node_modules/pdfjs-dist/legacy/build/pdf.worker.min.mjs", { query: "?url", import: "default", eager: true }) as Record<string, string>;
// The character tables of Chinese, Japanese and Korean PDFs that do not carry their own.
const CMAPS = import.meta.glob("../node_modules/pdfjs-dist/cmaps/*.bcmap", { query: "?url&no-inline", import: "default", eager: true }) as Record<string, string>;
GlobalWorkerOptions.workerSrc = Object.values(WORKER)[0];
const MAX_SCALE = 3;

/** Gives PDF.js the character tables that ship with this page and nothing else. */
class LocalData {
  async fetch({ kind, filename }: { kind: string; filename: string }): Promise<Uint8Array> {
    const url = kind === "cMapUrl" ? CMAPS[`../node_modules/pdfjs-dist/cmaps/${filename}`] : undefined;
    if (!url) throw new Error("PDF_DATA_NOT_INCLUDED");
    return new Uint8Array(await (await fetch(url)).arrayBuffer());
  }
}

function useDocument(data: Uint8Array): { pdf: PDFDocumentProxy | null; failed: boolean } {
  const [state, setState] = useState<{ pdf: PDFDocumentProxy | null; failed: boolean }>({ pdf: null, failed: false });
  useEffect(() => {
    let live = true;
    // A copy: PDF.js hands the bytes over to its worker.
    const task = getDocument({ data: data.slice(), enableXfa: false, useWorkerFetch: false, BinaryDataFactory: LocalData, stopAtErrors: false });
    task.promise.then((pdf) => { if (live) setState({ pdf, failed: false }); }, () => { if (live) setState({ pdf: null, failed: true }); });
    return () => { live = false; void task.destroy(); };
  }, [data]);
  return state;
}

/** The quotation's areas on this page, in percent of it, so that they stay right at every zoom. */
function useMarks(pdf: PDFDocumentProxy, number: number, place: Place | undefined): readonly Box[] | null {
  const [marks, setMarks] = useState<readonly Box[] | null>(null);
  const quote = place && place.page === number ? place.quote : null;
  useEffect(() => {
    let live = true;
    setMarks(null);
    if (quote === null) return undefined;
    void (async () => {
      const page = await pdf.getPage(number);
      const items = (await page.getTextContent()).items.filter((item) => "str" in item);
      const view = page.getViewport({ scale: 1 });
      const found = quoteBoxes(items, quote).map((box) => {
        const [x1, y1] = view.convertToViewportPoint(box.left, box.bottom);
        const [x2, y2] = view.convertToViewportPoint(box.left + box.width, box.bottom + box.height);
        return { left: (Math.min(x1, x2) / view.width) * 100, bottom: 100 - (Math.max(y1, y2) / view.height) * 100, width: (Math.abs(x2 - x1) / view.width) * 100, height: (Math.abs(y2 - y1) / view.height) * 100 };
      });
      if (live) setMarks(found);
    })().catch(() => { if (live) setMarks([]); });
    return () => { live = false; };
  }, [pdf, number, quote]);
  return marks;
}

function PdfPage({ pdf, number, zoom, place, onFailed }: { pdf: PDFDocumentProxy; number: number; zoom: number; place?: Place; onFailed: () => void }): ReactElement {
  const t = useT();
  const canvas = useRef<HTMLCanvasElement>(null);
  const failed = useRef(onFailed);
  const marks = useMarks(pdf, number, place);
  const first = useRef<HTMLSpanElement>(null);
  const [drawn, setDrawn] = useState(0);
  useEffect(() => { if (drawn) first.current?.scrollIntoView({ block: "center" }); }, [marks, drawn]);
  useEffect(() => { failed.current = onFailed; });
  useEffect(() => {
    let live = true;
    let stop = (): void => undefined;
    void pdf.getPage(number).then((page) => {
      const target = canvas.current;
      if (!live || !target) return undefined;
      const width = target.closest(".pdf-page")?.clientWidth || 600;
      const scale = Math.min(MAX_SCALE, width / page.getViewport({ scale: 1 }).width) * zoom;
      const viewport = page.getViewport({ scale: scale * window.devicePixelRatio });
      target.width = Math.floor(viewport.width);
      target.height = Math.floor(viewport.height);
      target.style.width = `${Math.floor(viewport.width / window.devicePixelRatio)}px`;
      const task = page.render({ canvas: target, viewport });
      stop = () => task.cancel();
      return task.promise.then(() => { target.dataset.drawn = String(number); if (live) setDrawn(number); });
    }).catch(() => { if (live) failed.current(); });
    return () => { live = false; stop(); };
  }, [pdf, number, zoom]);
  return <>
    {place && marks && <p className="control-muted">{t(marks.length ? "library.place.found" : "library.place.look", { place: place.label })}</p>}
    <div className="pdf-page" tabIndex={0} role="group" aria-label={t("viewer.pdf.page", { page: number, count: pdf.numPages })}>
    <div className="pdf-sheet"><canvas ref={canvas} role="img" aria-label={t("viewer.pdf.page", { page: number, count: pdf.numPages })} data-testid="pdf-canvas" />
      {marks?.map((box, index) => <span key={index} ref={index === 0 ? first : undefined} className="pdf-mark" data-testid="pdf-mark"
        style={{ left: `${box.left}%`, bottom: `${box.bottom}%`, width: `${box.width}%`, height: `${box.height}%` }} />)}</div></div></>;
}

export default function PdfView({ data, place }: { data: Uint8Array; place?: Place }): ReactElement {
  const t = useT();
  const { pdf, failed } = useDocument(data);
  const [asked, setNumber] = useState(place?.page ?? 1);
  const [zoom, setZoom] = useState(1);
  const [broken, setBroken] = useState(false);
  if (failed || broken) return <p role="alert">{t("viewer.pdf.failed")}</p>;
  if (!pdf) return <Loading />;
  const number = Math.min(Math.max(asked, 1), pdf.numPages);
  return <>
    <div className="product-actions">
      <button className="control-button" type="button" disabled={number <= 1} onClick={() => setNumber(number - 1)}>{t("viewer.pdf.previous")}</button>
      <span aria-live="polite">{t("viewer.pdf.page", { page: number, count: pdf.numPages })}</span>
      <button className="control-button" type="button" disabled={number >= pdf.numPages} onClick={() => setNumber(number + 1)}>{t("viewer.pdf.next")}</button>
      <button className="control-button" type="button" aria-label={t("viewer.pdf.smaller")} disabled={zoom <= 0.5} onClick={() => setZoom(zoom - 0.25)}>−</button>
      <button className="control-button" type="button" aria-label={t("viewer.pdf.larger")} disabled={zoom >= 3} onClick={() => setZoom(zoom + 0.25)}>+</button>
    </div>
    <PdfPage pdf={pdf} number={number} zoom={zoom} place={place} onFailed={() => setBroken(true)} />
    <p className="control-muted">{t("viewer.pdf.help")}</p>
  </>;
}
