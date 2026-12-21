import { useRef, useState } from "react";
import { Link2, Loader2, UploadCloud } from "lucide-react";

const EXTS = [".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png", ".tif", ".tiff"];

interface Props {
  maxMb: number;
  busy: boolean;
  uploadProgress: { loaded: number; total: number } | null;
  onFiles: (files: File[]) => void;
  onUrl: (url: string) => Promise<void>;
  errors: string[];
}

export default function UploadZone({ maxMb, busy, uploadProgress, onFiles, onUrl, errors }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [url, setUrl] = useState("");
  const [urlBusy, setUrlBusy] = useState(false);
  const [localErr, setLocalErr] = useState<string[]>([]);

  function accept(list: File[]) {
    const ok: File[] = [];
    const errs: string[] = [];
    for (const f of list) {
      const ext = "." + (f.name.split(".").pop() ?? "").toLowerCase();
      if (!EXTS.includes(ext)) errs.push(`${f.name}: định dạng không được hỗ trợ.`);
      else if (f.size > maxMb * 1024 * 1024) errs.push(`${f.name}: vượt giới hạn ${maxMb} MB.`);
      else ok.push(f);
    }
    setLocalErr(errs);
    if (ok.length) onFiles(ok);
  }

  async function submitUrl() {
    if (!url.trim()) return;
    setUrlBusy(true);
    try { await onUrl(url.trim()); setUrl(""); } finally { setUrlBusy(false); }
  }

  const pct = uploadProgress ? Math.round((uploadProgress.loaded / uploadProgress.total) * 100) : null;

  return (
    <section className="card">
      <div
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); accept([...e.dataTransfer.files]); }}
        onClick={() => input.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
        className={`flex cursor-pointer flex-col items-center gap-2 rounded-xl border-2 border-dashed px-4 py-10 text-center transition ${drag ? "border-brand bg-blue-50 dark:bg-blue-950/40" : "border-slate-300 hover:border-brand dark:border-slate-600"}`}
      >
        {busy ? <Loader2 className="animate-spin text-brand" size={36} /> : <UploadCloud className="text-brand" size={36} />}
        <p className="font-semibold">{busy ? `Đang tải lên${pct !== null ? ` – ${pct}%` : ""}` : "Kéo thả tài liệu vào đây hoặc bấm để chọn nhiều tệp"}</p>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          Hỗ trợ: PDF, DOC, DOCX, JPG, JPEG, PNG, TIF, TIFF · Tối đa {maxMb} MB mỗi tệp
        </p>
        <input ref={input} type="file" multiple hidden accept={EXTS.join(",")} onChange={(e) => { accept([...(e.target.files ?? [])]); e.target.value = ""; }} />
      </div>

      <div className="mt-4 flex gap-2">
        <div className="relative flex-1">
          <Link2 size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
          <input
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && submitUrl()}
            placeholder="Hoặc nhập URL tài liệu trực tiếp (https://…/tai-lieu.pdf)"
            className="select !pl-9"
          />
        </div>
        <button className="btn-primary" onClick={submitUrl} disabled={urlBusy || !url.trim()}>
          {urlBusy && <Loader2 size={14} className="animate-spin" />} Tải từ URL
        </button>
      </div>

      {[...localErr, ...errors].length > 0 && (
        <ul className="mt-3 space-y-1 text-sm text-red-600 dark:text-red-400">
          {[...localErr, ...errors].map((e, i) => <li key={i}>• {e}</li>)}
        </ul>
      )}
    </section>
  );
}
