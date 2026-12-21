import type { Health, Job, Settings, UploadResult } from "./types";

async function json<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let msg = `Lỗi ${r.status}`;
    try {
      const b = await r.json();
      msg = typeof b.detail === "string" ? b.detail : JSON.stringify(b.detail ?? b);
    } catch { /* bỏ qua */ }
    throw new Error(msg);
  }
  return r.json();
}

export const api = {
  health: () => fetch("/api/health").then((r) => json<Health>(r)),

  /** Tải lên bằng XHR để có tiến trình tải lên thực tế (số byte đã gửi). */
  upload(files: File[], onProgress: (loaded: number, total: number) => void): Promise<UploadResult[]> {
    return new Promise((resolve, reject) => {
      const fd = new FormData();
      files.forEach((f) => fd.append("files", f, f.name));
      const x = new XMLHttpRequest();
      x.open("POST", "/api/files");
      x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded, e.total);
      x.onload = () => {
        try {
          if (x.status >= 400) throw new Error(JSON.parse(x.responseText).detail ?? `Lỗi ${x.status}`);
          resolve(JSON.parse(x.responseText).results);
        } catch (e) { reject(e); }
      };
      x.onerror = () => reject(new Error("Không kết nối được máy chủ."));
      x.send(fd);
    });
  },

  fromUrl: (url: string) =>
    fetch("/api/files/url", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }) })
      .then((r) => json<UploadResult>(r)),

  removeFile: (id: string) => fetch(`/api/files/${id}`, { method: "DELETE" }),

  createJob: (fileIds: string[], s: Settings, acknowledge: boolean) =>
    fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file_ids: fileIds, ...s, acknowledge_signature: acknowledge }),
    }).then((r) => json<Job>(r)),

  job: (id: string) => fetch(`/api/jobs/${id}`).then((r) => json<Job>(r)),

  originalUrl: (id: string, download = false) => `/api/files/${id}/original${download ? "?download=true" : ""}`,
  resultUrl: (jobId: string, itemId: string, download = false) =>
    `/api/jobs/${jobId}/items/${itemId}/result${download ? "?download=true" : ""}`,
  sourceUrl: (jobId: string, itemId: string) => `/api/jobs/${jobId}/items/${itemId}/source`,
  zipUrl: (jobId: string) => `/api/jobs/${jobId}/zip`,
};

export function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
