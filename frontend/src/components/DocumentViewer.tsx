import { ChevronLeft, ChevronRight, Download, Maximize2, X, ZoomIn, ZoomOut } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { documentFileUrl, pageImageUrl } from "../api/client";
import type { BBox } from "../api/types";
import { formatBytes, formatPercent } from "../lib/format";
import { DOCUMENT_KIND, METHOD, ORIGIN } from "../lib/labels";
import { sameBox, sheetFiles, sheetPages, type Mark, type SourceEntry } from "../lib/report";
import { useReport } from "../report/ReportContext";
import { DocStatusBadge } from "./common";

const ZOOMS = [1, 1.5, 2, 3, 4];

const MARK_HINT: Record<Mark, string> = {
  review: "проверить по листу",
  conflict: "источники дали разные значения",
};

function boxMark(list: SourceEntry[]): Mark | undefined {
  if (list.some((e) => e.mark === "conflict")) return "conflict";
  if (list.some((e) => e.mark === "review")) return "review";
}

/** A zoom at which the highlighted region is plain to see with some of the sheet around it. */
function autoZoom(box: BBox | null): number {
  if (!box) return 1;
  const w = box[2] - box[0];
  const target = Math.min(3, 0.3 / Math.max(w, 0.02));
  return ZOOMS.reduce((best, z) => (Math.abs(z - target) < Math.abs(best - target) ? z : best), 1);
}

/** A page of a document with the regions its values were read from highlighted. */
export function DocumentViewer() {
  const { viewer, index, report, jobId, closeViewer, openSource, openDocument } = useReport();
  const doc = viewer ? index.docs.get(viewer.docId) : undefined;
  const pageCount = doc?.pages.length ?? 0;
  const pageNo = Math.min(Math.max(1, viewer?.page ?? 1), Math.max(1, pageCount));
  const page = doc?.pages[pageNo - 1];
  // a document kept one sheet per file pages as one: the pages of all its files in order
  const files = useMemo(() => (doc ? sheetFiles(report.documents, doc.id) : []), [doc, report.documents]);
  const pages = useMemo(() => sheetPages(files), [files]);
  const at = pages.findIndex((p) => p.docId === doc?.id && p.page === pageNo);
  const go = (i: number) => pages[i] && openDocument(pages[i].docId, pages[i].page);
  const [zoom, setZoom] = useState(() => autoZoom(viewer?.box ?? null));
  const [imgState, setImgState] = useState<"loading" | "ok" | "error">("loading");
  const [hoverKey, setHoverKey] = useState<string | null>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const activeRef = useRef<HTMLDivElement>(null);

  const entries = useMemo(
    () => (doc ? (index.sourcesByDoc.get(doc.id) ?? []).filter((e) => (e.source.page || 1) === pageNo) : []),
    [doc, index, pageNo],
  );
  const boxes = useMemo(() => {
    const seen: { box: BBox; entries: SourceEntry[] }[] = [];
    for (const e of entries) {
      const b = e.source.bbox;
      if (!b) continue;
      const found = seen.find((s) => sameBox(s.box, b));
      if (found) found.entries.push(e);
      else seen.push({ box: b, entries: [e] });
    }
    return seen;
  }, [entries]);
  const groups = useMemo(() => {
    const map = new Map<string, SourceEntry[]>();
    for (const e of entries) map.set(e.group, [...(map.get(e.group) ?? []), e]);
    return [...map.entries()];
  }, [entries]);

  const imageUrl = doc && page ? pageImageUrl(jobId, doc.id, pageNo) : null;
  const fileUrl = doc ? documentFileUrl(jobId, doc.id) : null;
  const activeBox = viewer?.box ?? null;

  // the box is an array: the effect follows its value, written as a key
  const boxKey = activeBox?.join(",");
  useEffect(() => {
    setZoom(autoZoom(boxKey ? (boxKey.split(",").map(Number) as BBox) : null));
  }, [viewer?.docId, boxKey]);

  useEffect(() => setImgState(imageUrl ? "loading" : "error"), [imageUrl]);

  useEffect(() => {
    if (!viewer) return;
    const step = (i: number) => openDocument(pages[i].docId, pages[i].page);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeViewer();
      if (e.key === "ArrowRight" && at >= 0 && at < pages.length - 1) step(at + 1);
      if (e.key === "ArrowLeft" && at > 0) step(at - 1);
    };
    window.addEventListener("keydown", onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
    };
  }, [viewer, at, pages, closeViewer, openDocument]);

  // scroll to the highlighted region
  useLayoutEffect(() => {
    const canvas = canvasRef.current;
    const target = activeRef.current;
    if (!canvas || !target) {
      canvas?.scrollTo({ top: 0, left: 0 });
      return;
    }
    const c = canvas.getBoundingClientRect();
    const t = target.getBoundingClientRect();
    canvas.scrollTo({
      left: canvas.scrollLeft + t.left - c.left - c.width / 2 + t.width / 2,
      top: canvas.scrollTop + t.top - c.top - c.height / 2 + t.height / 2,
      behavior: "smooth",
    });
  }, [zoom, activeBox, pageNo, imgState]);

  if (!viewer || !doc) return null;
  const aspect = page && page.width > 0 && page.height > 0 ? page.height / page.width : 1.414;

  return (
    <div className="viewer-backdrop" onMouseDown={(e) => e.target === e.currentTarget && closeViewer()}>
      <div className="viewer" role="dialog" aria-modal="true" aria-label={`Документ ${doc.file_name}`}>
        <div className="viewer-head">
          <div className="title">
            <b title={doc.path}>{doc.file_name}</b>
            <span>
              {DOCUMENT_KIND[doc.kind]} · {ORIGIN[doc.origin]}
              {doc.designation && <> · <span className="mono">{doc.designation}</span></>}
            </span>
          </div>
          {pages.length > 1 && (
            <div className="row" style={{ gap: 4 }}>
              <button className="btn sm icon ghost" disabled={at <= 0} onClick={() => go(at - 1)} aria-label="Предыдущий лист">
                <ChevronLeft size={16} />
              </button>
              <span className="num" style={{ fontSize: 13 }} title={files.length > 1 ? `Листы документа в ${files.length} файлах` : undefined}>
                {files.length > 1 ? "Лист" : "Стр."} {at + 1} / {pages.length}
              </span>
              <button className="btn sm icon ghost" disabled={at >= pages.length - 1} onClick={() => go(at + 1)} aria-label="Следующий лист">
                <ChevronRight size={16} />
              </button>
            </div>
          )}
          <div className="row" style={{ gap: 4 }}>
            <button className="btn sm icon ghost" onClick={() => setZoom((z) => ZOOMS[Math.max(0, ZOOMS.indexOf(z) - 1)] ?? 1)} aria-label="Уменьшить" disabled={zoom <= ZOOMS[0]}>
              <ZoomOut size={16} />
            </button>
            <span className="num" style={{ fontSize: 13, minWidth: 40, textAlign: "center" }}>
              {Math.round(zoom * 100)}%
            </span>
            <button className="btn sm icon ghost" onClick={() => setZoom((z) => ZOOMS[Math.min(ZOOMS.length - 1, ZOOMS.indexOf(z) + 1)] ?? z)} aria-label="Увеличить" disabled={zoom >= ZOOMS[ZOOMS.length - 1]}>
              <ZoomIn size={16} />
            </button>
            <button className="btn sm icon ghost" onClick={() => setZoom(1)} aria-label="По ширине" title="По ширине">
              <Maximize2 size={15} />
            </button>
          </div>
          {fileUrl && (
            <a className="btn sm" href={fileUrl} download title="Скачать исходный файл">
              <Download size={14} /> Файл
            </a>
          )}
          <button className="btn sm icon ghost" onClick={closeViewer} aria-label="Закрыть (Esc)">
            <X size={18} />
          </button>
        </div>

        <div className="viewer-canvas" ref={canvasRef}>
          {page ? (
            <div className="page-sheet" style={{ width: `${zoom * 100}%`, aspectRatio: `${1 / aspect}` }}>
              {imageUrl && imgState !== "error" && (
                <img src={imageUrl} alt={`Страница ${pageNo}`} onLoad={() => setImgState("ok")} onError={() => setImgState("error")} draggable={false} />
              )}
              {imgState === "error" && (
                <div className="no-image">
                  <div>
                    Изображение страницы недоступно
                    <br />
                    <small>{imageUrl ? "Не удалось загрузить страницу" : "Отчёт открыт из файла — показаны только области значений"}</small>
                  </div>
                </div>
              )}
              {boxes.map(({ box, entries: list }) => {
                const isActive = sameBox(box, activeBox);
                const isHover = list.some((e) => e.key === hoverKey);
                const mark = boxMark(list);
                return (
                  <div
                    key={box.join(",")}
                    ref={isActive ? activeRef : undefined}
                    className={`box ${mark ?? ""} ${isActive ? "active" : ""} ${isHover ? "hover" : ""}`}
                    style={{
                      left: `${box[0] * 100}%`,
                      top: `${box[1] * 100}%`,
                      width: `${Math.max(0.002, box[2] - box[0]) * 100}%`,
                      height: `${Math.max(0.002, box[3] - box[1]) * 100}%`,
                    }}
                    title={list.map((e) => `${e.label}: ${e.value}${e.mark ? ` — ${MARK_HINT[e.mark]}` : ""}`).join("\n")}
                    onClick={() => openSource(list[0].source)}
                  />
                );
              })}
            </div>
          ) : (
            <div className="empty">
              <h3>Страницы недоступны</h3>
              {doc.problem}
            </div>
          )}
        </div>

        <aside className="viewer-side">
          <div className="viewer-meta">
            <div className="row">
              <DocStatusBadge status={doc.status} />
              <span className="subtle">{formatBytes(doc.size_bytes)}</span>
            </div>
            {doc.problem && <div className="muted">{doc.problem}</div>}
            {doc.notes.map((n) => (
              <div key={n} className="muted">
                {n}
              </div>
            ))}
            {page && (page.format || page.problem) && (
              <div className="muted">
                Страница {pageNo}
                {page.format && <> · формат {page.format}</>}
                {page.problem && <> · {page.problem}</>}
              </div>
            )}
            <div className="subtle" style={{ overflowWrap: "anywhere" }}>
              {doc.path}
            </div>
            {boxes.length > 0 && (
              <div className="box-legend subtle">
                <span><i className="box-key" /> принято</span>
                <span><i className="box-key review" /> проверить</span>
                <span><i className="box-key conflict" /> разные значения</span>
              </div>
            )}
            {files.length > 1 && (
              <div className="muted">
                Документ лежит по листу в файле, файлов: {files.length}
                <div className="sheet-files">
                  {files.map((f) => (
                    <button key={f.id} type="button" className="doc-link" disabled={f.id === doc.id} onClick={() => openDocument(f.id)} title={f.path}>
                      <span>
                        {f.sheet ? `Лист ${f.sheet}: ` : ""}
                        {f.file_name}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
          {groups.length === 0 && <p className="muted" style={{ padding: 14 }}>На этой странице нет привязанных значений.</p>}
          {groups.map(([group, list]) => (
            <div key={group}>
              <h4>{group}</h4>
              {list.map((e) => {
                const active = sameBox(e.source.bbox, activeBox);
                return (
                  <button
                    key={e.key}
                    type="button"
                    className={`src-item ${e.mark ?? ""} ${active ? "active" : ""}`}
                    onMouseEnter={() => setHoverKey(e.key)}
                    onMouseLeave={() => setHoverKey(null)}
                    onClick={() => openSource(e.source)}
                    disabled={!e.source.bbox}
                  >
                    <div className="l">
                      {e.label}
                      {e.source.method && <> · {METHOD[e.source.method]}</>}
                      {e.source.confidence !== null && e.source.confidence !== undefined && <> · {formatPercent(e.source.confidence)}</>}
                      {e.mark && <> · <b className="mark-word">{MARK_HINT[e.mark]}</b></>}
                    </div>
                    <div className="v">{e.value || <span className="subtle">—</span>}</div>
                  </button>
                );
              })}
            </div>
          ))}
        </aside>
      </div>
    </div>
  );
}
