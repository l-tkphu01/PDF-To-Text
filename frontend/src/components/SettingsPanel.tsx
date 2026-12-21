import type { Health, Settings } from "../types";

interface Props {
  s: Settings;
  onChange: (s: Settings) => void;
  health: Health | null;
  hasImages: boolean;
}

const Toggle = ({ checked, onChange, title, hint }: { checked: boolean; onChange: (v: boolean) => void; title: string; hint: string }) => (
  <label className="flex cursor-pointer items-start gap-3">
    <input type="checkbox" className="mt-1 h-4 w-4 accent-brand" checked={checked} onChange={(e) => onChange(e.target.checked)} />
    <span><span className="block text-sm font-medium">{title}</span><span className="block text-xs text-slate-500 dark:text-slate-400">{hint}</span></span>
  </label>
);

export default function SettingsPanel({ s, onChange, health, hasImages }: Props) {
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => onChange({ ...s, [k]: v });
  return (
    <section className="card">
      <h2 className="mb-3 text-base font-semibold">Cài đặt chuyển đổi</h2>
      <div className="grid gap-4 md:grid-cols-3">
        <div>
          <label className="label" htmlFor="lang">Ngôn ngữ OCR</label>
          <select id="lang" className="select" value={s.lang} onChange={(e) => set("lang", e.target.value as Settings["lang"])}>
            <option value="vie+eng">Tiếng Việt + Tiếng Anh (vie+eng)</option>
            <option value="vie">Tiếng Việt (vie)</option>
            <option value="eng">Tiếng Anh (eng)</option>
          </select>
        </div>
        <div>
          <label className="label" htmlFor="mode">Chế độ chuyển đổi</label>
          <select id="mode" className="select" value={s.mode} onChange={(e) => set("mode", e.target.value as Settings["mode"])}>
            <option value="auto">Tự động nhận diện (Auto Detect)</option>
            <option value="fast">Nhanh (Fast) – tài liệu rõ nét</option>
            <option value="balanced">Cân bằng (Balanced)</option>
            <option value="high">Chính xác cao (High Accuracy) – tối đa độ chính xác</option>
          </select>
        </div>
        <div>
          <label className="label" htmlFor="engine">Công cụ OCR</label>
          <select id="engine" className="select" value={s.engine} onChange={(e) => set("engine", e.target.value as Settings["engine"])}>
            <option value="auto">Tự động (khuyên dùng – ưu tiên VietOCR tiếng Việt)</option>
            <option value="vietocr">PaddleOCR + VietOCR{health && !health.vietocr?.available ? " – chưa cài" : " (chuẩn dấu tiếng Việt)"}</option>
            <option value="tesseract">OCRmyPDF + Tesseract (truyền thống)</option>
          </select>
        </div>
      </div>
      <div className="mt-4 grid gap-3 md:grid-cols-2">
        <Toggle checked={s.preserve} onChange={(v) => set("preserve", v)} title="Chế độ bảo toàn nguyên bản"
          hint="Mặc định bật: giữ nguyên ảnh, khổ trang, không xoay/cắt/lọc/nén; chỉ thêm lớp chữ trong suốt." />
        <Toggle checked={s.validate_quality} onChange={(v) => set("validate_quality", v)} title="Kiểm tra chất lượng sau chuyển đổi"
          hint="Số trang, kích thước, trích xuất/tìm kiếm văn bản, Unicode, trùng lặp, so sánh hình ảnh, độ tin cậy OCR." />
        {hasImages && (
          <Toggle checked={s.merge_images} onChange={(v) => set("merge_images", v)} title="Gộp nhiều hình ảnh thành một PDF"
            hint="Theo thứ tự trong danh sách bên dưới (dùng nút ↑ ↓ để sắp xếp)." />
        )}
      </div>
      {!s.preserve && <p className="mt-3 rounded-lg bg-amber-50 p-2 text-xs text-amber-800 dark:bg-amber-900/30 dark:text-amber-200">Đã tắt bảo toàn nguyên bản: OCRmyPDF có thể tự xoay/chỉnh nghiêng trang, làm thay đổi hình thức.</p>}
    </section>
  );
}
