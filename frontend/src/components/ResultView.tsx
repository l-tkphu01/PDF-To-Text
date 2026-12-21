import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Download, FileArchive, Link2, RotateCcw, XCircle } from "lucide-react";
import { api } from "../api";
import PdfViewer from "./PdfViewer";
import { STATUS_LABEL } from "./ProgressPanel";
import type { DocInfo, Job, JobItem } from "../types";

interface Props { job: Job; files: DocInfo[]; onReset: () => void }

export default function ResultView({ job, files, onReset }: Props) {
  const usable = job.items.filter((i) => i.result);
  const [selId, setSelId] = useState<string>(usable[0]?.id ?? job.items[0]?.id);
  const item: JobItem | undefined = job.items.find((i) => i.id === selId) ?? job.items[0];
  const [pageL, setPageL] = useState(1);
  const [pageR, setPageR] = useState(1);
  const [zoomL, setZoomL] = useState(1);
  const [zoomR, setZoomR] = useState(1);
  const [sync, setSync] = useState(true);
  const [showLow, setShowLow] = useState(true);

  useEffect(() => { setPageL(1); setPageR(1); }, [selId]);
  if (!item) return null;

  const doc = files.find((f) => f.id === item.file_ids[0]);
  const ok = item.result && (item.status === "completed" || item.status === "needs_review");
  const leftUrl = item.has_source_preview
    ? api.sourceUrl(job.id, item.id)
    : doc && doc.kind === "pdf" ? api.originalUrl(doc.id) : null;
  const left = item.file_ids.length > 1 ? "Ảnh gốc đã gộp (PDF trước OCR)" : "Tài liệu gốc";
  const setP = (side: "L" | "R") => (p: number) => { if (sync) { setPageL(p); setPageR(p); } else (side === "L" ? setPageL : setPageR)(p); };
  const setZ = (side: "L" | "R") => (z: number) => { if (sync) { setZoomL(z); setZoomR(z); } else (side === "L" ? setZoomL : setZoomR)(z); };
  const res = item.result;
  const hasLow = !!res?.report && Object.keys(res.report.low_confidence).length > 0;
  const anyOk = job.items.some((i) => i.status === "completed" || i.status === "needs_review");

  return (
    <section className="space-y-4">
      <div className="card">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="mr-auto text-base font-semibold">Kết quả chuyển đổi</h2>
          {anyOk && <a className="btn-primary" href={api.zipUrl(job.id)}><FileArchive size={16} /> Tải toàn bộ kết quả (ZIP)</a>}
          <button className="btn-ghost" onClick={onReset}><RotateCcw size={16} /> Chuyển đổi tài liệu khác</button>
        </div>
        {job.items.length > 1 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {job.items.map((i) => (
              <button key={i.id} onClick={() => setSelId(i.id)}
                className={`flex max-w-xs items-center gap-1.5 rounded-lg border px-3 py-1.5 text-sm ${i.id === item.id ? "border-brand bg-blue-50 dark:bg-blue-950/40" : "border-slate-300 dark:border-slate-600"}`}>
                {i.status === "completed" ? <CheckCircle2 size={14} className="text-emerald-600" /> : i.status === "failed" ? <XCircle size={14} className="text-red-600" /> : <AlertTriangle size={14} className="text-amber-500" />}
                <span className="truncate">{i.name}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="card">
        <div className="flex flex-wrap items-center gap-2">
          <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${item.status === "completed" ? "bg-emerald-100 text-emerald-700" : item.status === "failed" ? "bg-red-100 text-red-700" : "bg-amber-100 text-amber-800"}`}>
            {STATUS_LABEL[item.status]}
          </span>
          <span className="min-w-0 flex-1 truncate font-medium" title={item.name}>{item.name}</span>
          {ok && (
            <>
              <a className="btn-primary" href={api.resultUrl(job.id, item.id, true)}><Download size={16} /> Tải PDF đã chuyển đổi</a>
              {doc && item.file_ids.length === 1 && <a className="btn-ghost" href={api.originalUrl(doc.id, true)}><Download size={16} /> Tải tài liệu gốc</a>}
            </>
          )}
        </div>
        {item.error && <p className="mt-3 rounded-lg bg-red-50 p-3 text-sm text-red-700 dark:bg-red-900/30 dark:text-red-200">{item.error}</p>}
        {res && (
          <p className="mt-3 text-sm text-slate-600 dark:text-slate-300">
            <b>Phương pháp:</b> {res.method} · <b>Chế độ:</b> {res.mode_used}
            {res.engine_used && res.engine_used !== "none" && <> · <b>Engine:</b> {res.engine_used}</>} · <b>Số trang:</b> {res.pages}
            {res.ocr_applied ? <> · <b>OCR trang:</b> {res.ocr_pages.join(", ")}</> : <> · <b>Không OCR lại</b> (đã hỗ trợ sao chép văn bản)</>}
          </p>
        )}
      </div>

      {ok && (
        <>
          <div className="flex flex-wrap items-center gap-4 text-sm">
            <label className="flex items-center gap-2"><input type="checkbox" className="accent-brand" checked={sync} onChange={(e) => setSync(e.target.checked)} /> Đồng bộ trang & thu phóng</label>
            {hasLow && <label className="flex items-center gap-2"><input type="checkbox" className="accent-brand" checked={showLow} onChange={(e) => setShowLow(e.target.checked)} /> Đánh dấu vùng OCR độ tin cậy thấp</label>}
            <span className="text-xs text-slate-500">Mẹo: bôi đen văn bản để sao chép; Ctrl + F của trình duyệt cũng tìm được chữ trong PDF.</span>
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            {leftUrl ? (
              <PdfViewer title={left} url={leftUrl} page={pageL} onPageChange={setP("L")} zoom={zoomL} onZoomChange={setZ("L")} />
            ) : doc && doc.kind === "image" ? (
              <div className="rounded-xl border border-slate-200 bg-white p-3 dark:border-slate-700 dark:bg-slate-900">
                <p className="mb-2 font-semibold">Tài liệu gốc</p>
                <img src={api.originalUrl(doc.id)} alt="Tài liệu gốc" className="max-h-[70vh] w-full object-contain" />
              </div>
            ) : (
              <div className="grid place-items-center rounded-xl border border-dashed border-slate-300 p-8 text-center text-sm text-slate-500 dark:border-slate-600">
                Tệp Word không xem trước trực tiếp được trong trình duyệt.<br />Cột bên phải là PDF do LibreOffice tạo; hãy đối chiếu với tệp Word gốc đã tải xuống.
              </div>
            )}
            <PdfViewer title="PDF sau chuyển đổi (Searchable)" url={api.resultUrl(job.id, item.id)} page={pageR} onPageChange={setP("R")} zoom={zoomR} onZoomChange={setZ("R")}
              lowConf={res?.report?.low_confidence} showLowConf={showLow} />
          </div>
        </>
      )}

      {res && (
        <div className="card">
          <h3 className="mb-3 text-base font-semibold">Báo cáo kiểm tra chất lượng</h3>
          {res.warnings.length > 0 && (
            <ul className="mb-3 space-y-1 rounded-lg bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-900/20 dark:text-amber-200">
              {res.warnings.map((w, i) => <li key={i} className="flex gap-2"><AlertTriangle size={14} className="mt-0.5 shrink-0" />{w}</li>)}
            </ul>
          )}
          {res.report ? (
            <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
              {res.report.checks.map((c) => (
                <li key={c.name} className="flex gap-3 py-2">
                  <span className={`mt-0.5 h-2.5 w-2.5 shrink-0 rounded-full ${c.status === "ok" ? "bg-emerald-500" : c.status === "warn" ? "bg-amber-500" : c.status === "fail" ? "bg-red-600" : "bg-slate-300"}`} />
                  <span className="w-56 shrink-0 font-medium">{c.name}</span>
                  <span className="text-slate-600 dark:text-slate-300">{c.detail}</span>
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-slate-500">Đã tắt kiểm tra chất lượng.</p>}
          <p className="mt-3 flex items-start gap-2 text-xs text-slate-500">
            <Link2 size={12} className="mt-0.5" />
            Toàn vẹn tệp gốc (SHA-256): {res.integrity.every((x) => x.unchanged) ? "tệp gốc không bị thay đổi" : "CẢNH BÁO: tệp gốc đã thay đổi"}.
            Độ tin cậy OCR không phải bằng chứng nội dung chính xác tuyệt đối; hãy đối chiếu với tài liệu gốc khi cần độ chính xác pháp lý.
          </p>
        </div>
      )}
    </section>
  );
}
