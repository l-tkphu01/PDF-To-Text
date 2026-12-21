import { ArrowDown, ArrowUp, FileText, Image as ImageIcon, ShieldAlert, Trash2 } from "lucide-react";
import { fmtSize } from "../api";
import type { DocInfo } from "../types";

interface Props {
  files: DocInfo[];
  onRemove: (id: string) => void;
  onMove: (id: string, dir: -1 | 1) => void;
  showOrder: boolean;
}

const Row = ({ k, v }: { k: string; v: string }) => (
  <div className="min-w-0"><dt className="text-[11px] uppercase tracking-wide text-slate-500 dark:text-slate-400">{k}</dt><dd className="truncate text-sm" title={v}>{v}</dd></div>
);

export default function FileList({ files, onRemove, onMove, showOrder }: Props) {
  if (!files.length) return null;
  return (
    <section className="card">
      <h2 className="mb-3 text-base font-semibold">Tài liệu đã chọn ({files.length})</h2>
      <ul className="space-y-3">
        {files.map((f, i) => (
          <li key={f.id} className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
            <div className="flex items-start gap-3">
              <div className="mt-0.5 text-brand">{f.kind === "image" || f.kind === "tiff" ? <ImageIcon size={22} /> : <FileText size={22} />}</div>
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium" title={f.filename}>{f.filename}</p>
                <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3 lg:grid-cols-6">
                  <Row k="Định dạng" v={f.format} />
                  <Row k="Dung lượng" v={fmtSize(f.size)} />
                  <Row k={f.kind === "image" || f.kind === "tiff" ? "Số ảnh/trang" : "Số trang"} v={f.pages?.toString() ?? "Xác định sau khi chuyển"} />
                  <Row k="Loại tài liệu" v={f.doc_type} />
                  <Row k="Lớp văn bản" v={f.text_layer} />
                  <Row k="SHA-256" v={f.sha256.slice(0, 12) + "…"} />
                </dl>
                <p className="mt-2 text-sm"><span className="font-medium text-brand">Đề xuất:</span> {f.recommended_method}</p>
                {f.warnings.map((w, k) => (
                  <p key={k} className="mt-1 flex items-start gap-1.5 text-xs text-amber-700 dark:text-amber-300"><ShieldAlert size={14} className="mt-0.5 shrink-0" />{w}</p>
                ))}
              </div>
              <div className="flex flex-col gap-1">
                {showOrder && (f.kind === "image" || f.kind === "tiff") && (
                  <>
                    <button className="btn-ghost !p-1.5" aria-label="Lên" disabled={i === 0} onClick={() => onMove(f.id, -1)}><ArrowUp size={14} /></button>
                    <button className="btn-ghost !p-1.5" aria-label="Xuống" disabled={i === files.length - 1} onClick={() => onMove(f.id, 1)}><ArrowDown size={14} /></button>
                  </>
                )}
                <button className="btn-ghost !p-1.5 text-red-600" aria-label="Xóa" onClick={() => onRemove(f.id)}><Trash2 size={14} /></button>
              </div>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
