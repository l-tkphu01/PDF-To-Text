import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { ChevronLeft, ChevronRight, Loader2, Search, ZoomIn, ZoomOut, ChevronUp, ChevronDown } from "lucide-react";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

interface Props {
  title: string;
  url: string;
  page: number;
  onPageChange: (p: number) => void;
  zoom: number;
  onZoomChange: (z: number) => void;
  /** Hộp nhận dạng độ tin cậy thấp: trang(1-based) -> [x0,y0,x1,y1,conf] tỷ lệ 0..1 */
  lowConf?: Record<string, { boxes: number[][] }>;
  showLowConf?: boolean;
  onPageCount?: (n: number) => void;
}

const norm = (s: string) => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d");

export default function PdfViewer({ title, url, page, onPageChange, zoom, onZoomChange, lowConf, showLowConf, onPageCount }: Props) {
  const [doc, setDoc] = useState<pdfjs.PDFDocumentProxy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<{ page: number; idx: number }[]>([]);
  const [cur, setCur] = useState(0);
  const textsRef = useRef<Map<number, string[]>>(new Map());
  const pageCount = doc?.numPages ?? 0;

  useEffect(() => {
    let cancelled = false;
    setDoc(null); setError(null); setLoading(true); textsRef.current = new Map();
    const task = pdfjs.getDocument({ url });
    task.promise.then(
      (d) => { if (!cancelled) { setDoc(d); setLoading(false); onPageCount?.(d.numPages); } },
      (e) => { if (!cancelled) { setError(String(e?.message ?? e)); setLoading(false); } },
    );
    return () => { cancelled = true; task.destroy(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url]);

  const clamp = useCallback((p: number) => Math.min(Math.max(1, p), Math.max(1, pageCount)), [pageCount]);

  // Vẽ trang + lớp chữ
  useEffect(() => {
    if (!doc) return;
    let cancelled = false;
    let renderTask: pdfjs.RenderTask | null = null;
    (async () => {
      const p = await doc.getPage(clamp(page));
      const viewport = p.getViewport({ scale: zoom });
      const canvas = canvasRef.current!;
      const ratio = window.devicePixelRatio || 1;
      canvas.width = Math.floor(viewport.width * ratio);
      canvas.height = Math.floor(viewport.height * ratio);
      canvas.style.width = `${viewport.width}px`;
      canvas.style.height = `${viewport.height}px`;
      setSize({ w: viewport.width, h: viewport.height });
      renderTask = p.render({ canvasContext: canvas.getContext("2d")!, viewport, transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : undefined });
      try { await renderTask.promise; } catch { return; }
      if (cancelled) return;
      const container = textRef.current!;
      container.innerHTML = "";
      container.style.setProperty("--scale-factor", String(viewport.scale));
      container.style.setProperty("--total-scale-factor", String(viewport.scale));
      const tl = new pdfjs.TextLayer({ textContentSource: p.streamTextContent(), container, viewport });
      await tl.render();
      if (cancelled) return;
      applyHighlights(tl.textDivs, tl.textContentItemsStr);
    })().catch(() => { /* hủy trang */ });
    return () => { cancelled = true; renderTask?.cancel(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc, page, zoom, hits, cur]);

  function applyHighlights(divs: HTMLElement[], strs: string[]) {
    const here = hits.filter((h) => h.page === clamp(page));
    const set = new Map(here.map((h) => [h.idx, h]));
    divs.forEach((d, i) => {
      if (set.has(i)) {
        d.classList.add("hit");
        const g = hits[cur];
        if (g && g.page === clamp(page) && g.idx === i) d.classList.add("hit-current");
      }
    });
    void strs;
  }

  async function runSearch(q: string) {
    setQuery(q);
    if (!doc || !q.trim()) { setHits([]); setCur(0); return; }
    const nq = norm(q.trim()).replace(/\s+/g, " ");
    const found: { page: number; idx: number }[] = [];
    for (let i = 1; i <= doc.numPages; i++) {
      let items = textsRef.current.get(i);
      if (!items) {
        const tc = await (await doc.getPage(i)).getTextContent();
        items = tc.items.map((it) => ("str" in it ? it.str : ""));
        textsRef.current.set(i, items);
      }
      // Ghép văn bản trang kèm ánh xạ ký tự -> chỉ số item để tìm được cả cụm nhiều từ
      let full = "";
      const map: number[] = [];
      items.forEach((s, idx) => {
        const t = norm(s);
        if (!t) return;
        if (full && !full.endsWith(" ") && !t.startsWith(" ")) { full += " "; map.push(idx); }
        for (let k = 0; k < t.length; k++) { full += t[k]; map.push(idx); }
      });
      let pos = 0;
      const seenIdx = new Set<number>();
      while ((pos = full.indexOf(nq, pos)) !== -1) {
        const idx = map[pos];
        if (idx !== undefined && !seenIdx.has(idx)) {
          seenIdx.add(idx);
          found.push({ page: i, idx });
        }
        pos += nq.length;
      }
    }
    setHits(found);
    setCur(0);
    if (found[0]) onPageChange(found[0].page);
  }

  function step(d: number) {
    if (!hits.length) return;
    const n = (cur + d + hits.length) % hits.length;
    setCur(n);
    onPageChange(hits[n].page);
  }

  const boxes = useMemo(() => (showLowConf ? lowConf?.[String(clamp(page))]?.boxes ?? [] : []), [showLowConf, lowConf, page, clamp]);

  return (
    <div className="flex min-w-0 flex-col rounded-xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900">
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 px-3 py-2 text-sm dark:border-slate-700">
        <span className="mr-auto truncate font-semibold">{title}</span>
        <button className="btn-ghost !px-2 !py-1" aria-label="Trang trước" onClick={() => onPageChange(clamp(page - 1))} disabled={page <= 1}><ChevronLeft size={16} /></button>
        <span className="tabular-nums">{clamp(page)} / {pageCount || "–"}</span>
        <button className="btn-ghost !px-2 !py-1" aria-label="Trang sau" onClick={() => onPageChange(clamp(page + 1))} disabled={page >= pageCount}><ChevronRight size={16} /></button>
        <button className="btn-ghost !px-2 !py-1" aria-label="Thu nhỏ" onClick={() => onZoomChange(Math.max(0.4, +(zoom - 0.2).toFixed(2)))}><ZoomOut size={16} /></button>
        <span className="w-12 text-center tabular-nums">{Math.round(zoom * 100)}%</span>
        <button className="btn-ghost !px-2 !py-1" aria-label="Phóng to" onClick={() => onZoomChange(Math.min(4, +(zoom + 0.2).toFixed(2)))}><ZoomIn size={16} /></button>
      </div>
      <div className="flex items-center gap-1 border-b border-slate-200 px-3 py-1.5 dark:border-slate-700">
        <Search size={14} className="text-slate-400" />
        <input
          value={query}
          onChange={(e) => runSearch(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && step(e.shiftKey ? -1 : 1)}
          placeholder="Tìm trong tài liệu (không phân biệt dấu)…"
          className="min-w-0 flex-1 bg-transparent text-sm outline-none"
        />
        {query && <span className="text-xs tabular-nums text-slate-500">{hits.length ? `${cur + 1}/${hits.length}` : "0"}</span>}
        <button className="p-1 text-slate-500 hover:text-brand" onClick={() => step(-1)} aria-label="Kết quả trước"><ChevronUp size={14} /></button>
        <button className="p-1 text-slate-500 hover:text-brand" onClick={() => step(1)} aria-label="Kết quả sau"><ChevronDown size={14} /></button>
      </div>
      <div className="relative h-[70vh] overflow-auto bg-slate-100 p-3 dark:bg-slate-950">
        {loading && <div className="absolute inset-0 grid place-items-center"><Loader2 className="animate-spin text-brand" /></div>}
        {error && <p className="p-4 text-sm text-red-600">Không hiển thị được PDF: {error}</p>}
        <div className="relative mx-auto bg-white shadow" style={{ width: size.w, height: size.h }}>
          <canvas ref={canvasRef} />
          <div ref={textRef} className="pdf-text-layer" />
          {boxes.map((b, i) => (
            <div
              key={i}
              title={`Độ tin cậy OCR thấp (${b[4]}%) – cần đối chiếu`}
              className="pointer-events-none absolute border border-amber-500 bg-amber-400/25"
              style={{ left: `${b[0] * 100}%`, top: `${b[1] * 100}%`, width: `${(b[2] - b[0]) * 100}%`, height: `${(b[3] - b[1]) * 100}%` }}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
