import { Moon, ScanText, Sun } from "lucide-react";
import type { Health } from "../types";

export default function Header({ dark, onToggle, health }: { dark: boolean; onToggle: () => void; health: Health | null }) {
  const badge = (ok: boolean, label: string) => (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${ok ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300" : "bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300"}`}>
      {label}
    </span>
  );
  return (
    <header className="border-b border-slate-200 bg-white/90 backdrop-blur dark:border-slate-800 dark:bg-navy/90">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-3 px-4 py-3">
        <div className="grid h-10 w-10 place-items-center rounded-xl bg-brand text-white"><ScanText size={22} /></div>
        <div className="mr-auto">
          <h1 className="text-lg font-bold leading-tight">DocExtract</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">Chuyển đổi tài liệu – Bảo toàn nguyên bản</p>
        </div>
        {health && (
          <div className="hidden items-center gap-1.5 sm:flex" title="Trạng thái các thành phần xử lý cục bộ">
            {badge(!!health.vietocr?.available, "VietOCR")}
            {badge(health.tesseract.available, "Tesseract")}
            {badge(health.tessdata_best, "tessdata_best")}
            {badge(health.libreoffice, "LibreOffice")}
          </div>
        )}
        <button className="btn-ghost !px-2.5" onClick={onToggle} aria-label="Chuyển giao diện sáng/tối">
          {dark ? <Sun size={16} /> : <Moon size={16} />}
        </button>
      </div>
    </header>
  );
}
