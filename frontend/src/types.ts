export type Kind = "pdf" | "docx" | "doc" | "image" | "tiff";

export interface DocInfo {
  id: string;
  filename: string;
  kind: Kind;
  format: string;
  size: number;
  sha256: string;
  pages: number | null;
  doc_type: string;
  text_layer: string;
  recommended_method: string;
  has_digital_signature: boolean;
  warnings: string[];
  previewable: boolean;
}

export interface UploadResult {
  ok: boolean;
  file?: DocInfo;
  filename?: string;
  error?: string;
}

export type ItemStatus =
  | "queued" | "analyzing" | "converting" | "ocr" | "validating"
  | "completed" | "needs_review" | "failed";

export interface Check { name: string; status: "ok" | "warn" | "fail" | "info" | "skip"; detail: string }
export interface LowConf { mean: number; words: number; low_words: number; boxes: number[][] }
export interface Report {
  needs_review: boolean;
  failed: boolean;
  page_count: number;
  checks: Check[];
  pages: Record<string, unknown>[];
  low_confidence: Record<string, LowConf>;
}
export interface ItemResult {
  status: ItemStatus;
  method: string;
  mode_used: string;
  engine_used?: string;
  ocr_applied: boolean;
  ocr_pages: number[];
  pages: number;
  doc_type: string;
  warnings: string[];
  report: Report | null;
  integrity: { filename: string; sha256: string; unchanged: boolean }[];
  preview_pdf: string | null;
}
export interface JobItem {
  id: string;
  name: string;
  file_ids: string[];
  filenames: string[];
  kind: string;
  status: ItemStatus;
  message: string;
  result: ItemResult | null;
  error: string | null;
  has_source_preview: boolean;
}
export interface Job { id: string; items: JobItem[]; done: boolean }

export type Lang = "vie" | "eng" | "vie+eng";
export type Mode = "auto" | "fast" | "balanced" | "high";
export type Engine = "auto" | "vietocr" | "tesseract";
export interface Settings {
  lang: Lang;
  mode: Mode;
  engine: Engine;
  preserve: boolean;
  validate_quality: boolean;
  merge_images: boolean;
}

export interface Health {
  tesseract: { available: boolean; version: string | null; languages: string[] };
  tessdata_best: boolean;
  tessdata_fast: boolean;
  vietocr?: { available: boolean; models: string[] };
  libreoffice: boolean;
  max_upload_mb: number;
  formats: string[];
}
