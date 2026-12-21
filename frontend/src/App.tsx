import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, Play, ShieldAlert } from "lucide-react";
import { api } from "./api";
import Header from "./components/Header";
import UploadZone from "./components/UploadZone";
import FileList from "./components/FileList";
import SettingsPanel from "./components/SettingsPanel";
import ProgressPanel from "./components/ProgressPanel";
import ResultView from "./components/ResultView";
import type { DocInfo, Health, Job, Settings } from "./types";

const DEFAULTS: Settings = { lang: "vie+eng", mode: "auto", engine: "auto", preserve: true, validate_quality: true, merge_images: false };

export default function App() {
  const [dark, setDark] = useState(() => localStorage.getItem("dark") === "1" || (localStorage.getItem("dark") === null && window.matchMedia("(prefers-color-scheme: dark)").matches));
  const [health, setHealth] = useState<Health | null>(null);
  const [files, setFiles] = useState<DocInfo[]>([]);
  const [settings, setSettings] = useState<Settings>(DEFAULTS);
  const [upload, setUpload] = useState<{ loaded: number; total: number } | null>(null);
  const [uploading, setUploading] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [job, setJob] = useState<Job | null>(null);
  const [seen, setSeen] = useState<Record<string, Set<string>>>({});
  const [confirmSig, setConfirmSig] = useState(false);
  const [starting, setStarting] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(() => { document.documentElement.classList.toggle("dark", dark); localStorage.setItem("dark", dark ? "1" : "0"); }, [dark]);
  useEffect(() => { api.health().then(setHealth).catch(() => setErrors(["Không kết nối được máy chủ DocExtract (backend)."])); }, []);

  const poll = useCallback((id: string) => {
    api.job(id).then((j) => {
      setJob(j);
      setSeen((prev) => {
        const next = { ...prev };
        for (const it of j.items) { const s = new Set(next[it.id] ?? []); s.add(it.status); next[it.id] = s; }
        return next;
      });
      if (!j.done) timer.current = window.setTimeout(() => poll(id), 800);
    }).catch((e) => { setErrors([String(e.message)]); });
  }, []);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  async function handleFiles(list: File[]) {
    setUploading(true); setErrors([]); setUpload({ loaded: 0, total: 1 });
    try {
      const res = await api.upload(list, (loaded, total) => setUpload({ loaded, total }));
      const errs: string[] = [];
      const added: DocInfo[] = [];
      res.forEach((r) => (r.ok && r.file ? added.push(r.file) : errs.push(`${r.filename}: ${r.error}`)));
      setFiles((f) => [...f, ...added]);
      setErrors(errs);
    } catch (e) { setErrors([(e as Error).message]); }
    finally { setUploading(false); setUpload(null); }
  }

  async function handleUrl(url: string) {
    setErrors([]);
    try { const r = await api.fromUrl(url); if (r.file) setFiles((f) => [...f, r.file!]); }
    catch (e) { setErrors([(e as Error).message]); }
  }

  function remove(id: string) { setFiles((f) => f.filter((x) => x.id !== id)); api.removeFile(id).catch(() => {}); }
  function move(id: string, dir: -1 | 1) {
    setFiles((f) => { const i = f.findIndex((x) => x.id === id); const j = i + dir; if (j < 0 || j >= f.length) return f; const n = [...f]; [n[i], n[j]] = [n[j], n[i]]; return n; });
  }

  async function start(ack: boolean) {
    setStarting(true); setErrors([]); setSeen({});
    try { const j = await api.createJob(files.map((f) => f.id), settings, ack); setJob(j); poll(j.id); }
    catch (e) { setErrors([(e as Error).message]); }
    finally { setStarting(false); }
  }
  const signed = files.some((f) => f.has_digital_signature || f.warnings.some((w) => w.includes("chữ ký số")));
  function onConvert() { if (signed) setConfirmSig(true); else start(false); }
  function reset() { if (timer.current) clearTimeout(timer.current); setJob(null); setFiles([]); setSeen({}); setErrors([]); }

  const hasImages = files.filter((f) => f.kind === "image" || f.kind === "tiff").length >= 2;
  const running = !!job && !job.done;

  return (
    <div className="min-h-screen">
      <Header dark={dark} onToggle={() => setDark(!dark)} health={health} />
      <main className="mx-auto max-w-7xl space-y-5 px-4 py-6">
        {health && !health.tesseract.available && (
          <p className="rounded-lg bg-red-50 p-3 text-sm text-red-700 dark:bg-red-900/30 dark:text-red-200">Máy chủ chưa có Tesseract OCR: tài liệu cần OCR sẽ thất bại. Hãy chạy bằng Docker (xem README).</p>
        )}

        {!job && (
          <>
            <UploadZone maxMb={health?.max_upload_mb ?? 200} busy={uploading} uploadProgress={upload} onFiles={handleFiles} onUrl={handleUrl} errors={errors} />
            <FileList files={files} onRemove={remove} onMove={move} showOrder={hasImages} />
            {files.length > 0 && (
              <>
                <SettingsPanel s={settings} onChange={setSettings} health={health} hasImages={hasImages} />
                <div className="flex justify-end">
                  <button className="btn-primary !px-6 !py-3 text-base" onClick={onConvert} disabled={starting || uploading}>
                    {starting ? <Loader2 size={18} className="animate-spin" /> : <Play size={18} />} Chuyển đổi {files.length} tài liệu
                  </button>
                </div>
              </>
            )}
          </>
        )}

        {job && (running || !job.done) && <ProgressPanel job={job} seen={seen} />}
        {job && job.done && (<><ProgressPanel job={job} seen={seen} /><ResultView job={job} files={files} onReset={reset} /></>)}
        {job && errors.length > 0 && <p className="text-sm text-red-600">{errors.join(" ")}</p>}
      </main>

      {confirmSig && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/50 p-4" role="dialog" aria-modal>
          <div className="card max-w-md">
            <h3 className="flex items-center gap-2 text-lg font-semibold text-amber-600"><ShieldAlert /> Tài liệu có chữ ký số</h3>
            <p className="mt-2 text-sm">Chuyển đổi (OCR hoặc chuyển Word sang PDF) sẽ tạo tệp mới và <b>làm mất hiệu lực xác thực chữ ký số</b>. Tệp gốc vẫn được giữ nguyên, không bị ghi đè. PDF đã có lớp văn bản tốt sẽ được giữ nguyên và không mất chữ ký.</p>
            <div className="mt-4 flex justify-end gap-2">
              <button className="btn-ghost" onClick={() => setConfirmSig(false)}>Hủy</button>
              <button className="btn-primary" onClick={() => { setConfirmSig(false); start(true); }}>Tôi hiểu, tiếp tục</button>
            </div>
          </div>
        </div>
      )}
      <footer className="py-6 text-center text-xs text-slate-500">DocExtract · Xử lý cục bộ, không gửi tài liệu đến bên thứ ba · Mã nguồn mở (PaddleOCR, VietOCR, Tesseract, OCRmyPDF, PyMuPDF, LibreOffice)</footer>
    </div>
  );
}
