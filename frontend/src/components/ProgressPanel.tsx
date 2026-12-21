import { AlertTriangle, CheckCircle2, Clock, Loader2, XCircle } from "lucide-react";
import type { Job, ItemStatus } from "../types";

export const STATUS_LABEL: Record<ItemStatus, string> = {
  queued: "Đang chờ",
  analyzing: "Đang phân tích",
  converting: "Đang chuyển sang PDF",
  ocr: "Đang nhận dạng OCR",
  validating: "Đang kiểm tra chất lượng",
  completed: "Hoàn thành",
  needs_review: "Cần kiểm tra lại",
  failed: "Thất bại",
};
const ORDER: ItemStatus[] = ["analyzing", "converting", "ocr", "validating"];

function Icon({ s }: { s: ItemStatus }) {
  if (s === "completed") return <CheckCircle2 className="text-emerald-600" size={18} />;
  if (s === "needs_review") return <AlertTriangle className="text-amber-500" size={18} />;
  if (s === "failed") return <XCircle className="text-red-600" size={18} />;
  if (s === "queued") return <Clock className="text-slate-400" size={18} />;
  return <Loader2 className="animate-spin text-brand" size={18} />;
}

/** Hiển thị trạng thái thật do máy chủ báo cáo; không có phần trăm giả lập. */
export default function ProgressPanel({ job, seen }: { job: Job; seen: Record<string, Set<string>> }) {
  return (
    <section className="card">
      <h2 className="mb-3 text-base font-semibold">Tiến trình xử lý</h2>
      <ul className="space-y-3">
        {job.items.map((it) => (
          <li key={it.id} className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
            <div className="flex items-center gap-2">
              <Icon s={it.status} />
              <span className="min-w-0 flex-1 truncate font-medium" title={it.name}>{it.name}</span>
              <span className="text-sm font-medium">{STATUS_LABEL[it.status]}</span>
            </div>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{it.error ?? it.message}</p>
            <ol className="mt-2 flex flex-wrap gap-1.5 text-[11px]">
              {ORDER.map((st) => {
                const done = seen[it.id]?.has(st);
                const active = it.status === st;
                return (
                  <li key={st} className={`rounded-full px-2 py-0.5 ${active ? "bg-brand text-white" : done ? "bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-200" : "bg-slate-100 text-slate-400 dark:bg-slate-800"}`}>
                    {STATUS_LABEL[st]}
                  </li>
                );
              })}
            </ol>
          </li>
        ))}
      </ul>
    </section>
  );
}
