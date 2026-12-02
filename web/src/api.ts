import type {
  CorpusSearchResponse,
  EvidenceDetail,
  JobItem,
  JobStatus,
  Meta,
  Report,
  SampleInfo,
} from "./types";

const SESSION_KEY = "qingyuan_session_token";

export function getSessionToken(): string {
  return localStorage.getItem(SESSION_KEY) ?? "";
}

export function setSessionToken(token: string) {
  localStorage.setItem(SESSION_KEY, token);
}

export function clearSessionToken() {
  localStorage.removeItem(SESSION_KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = 120_000
): Promise<T> {
  const headers = new Headers(init?.headers);
  const token = getSessionToken();
  if (token) headers.set("X-Review-Session", token);
  const controller = new AbortController();
  const source = init?.signal;
  const abort = () => controller.abort();
  if (source) {
    if (source.aborted) controller.abort();
    else source.addEventListener("abort", abort);
  }
  const timer = globalThis.setTimeout(() => controller.abort(), timeoutMs);
  let resp: Response;
  try {
    resp = await fetch(path, { ...init, headers, signal: controller.signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new ApiError(0, "请求超时或已取消");
    }
    throw err;
  } finally {
    globalThis.clearTimeout(timer);
    source?.removeEventListener("abort", abort);
  }
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const data = await resp.json();
      detail = data.detail ?? detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as T;
}

/** 二进制下载（docx 等）：解析 Content-Disposition 文件名并触发保存。 */
async function downloadBlob(path: string, fallbackName: string): Promise<string> {
  const headers = new Headers();
  const token = getSessionToken();
  if (token) headers.set("X-Review-Session", token);
  const controller = new AbortController();
  const timer = globalThis.setTimeout(() => controller.abort(), 120_000);
  let resp: Response;
  try {
    resp = await fetch(path, { headers, signal: controller.signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new ApiError(0, "下载超时或已取消");
    }
    throw err;
  } finally {
    globalThis.clearTimeout(timer);
  }
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const data = await resp.json();
      detail = data.detail ?? detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(resp.status, detail);
  }
  const cd = resp.headers.get("Content-Disposition") ?? "";
  const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
  const filename = m ? decodeURIComponent(m[1]) : fallbackName;
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
  return filename;
}

export const api = {
  meta: () => request<Meta>("/api/meta"),
  health: () => request<{ status: string }>("/api/health"),
  samples: () => request<{ samples: SampleInfo[] }>("/api/samples"),
  analyzeFile: (file: File, signal?: AbortSignal) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<{ report_id: string }>("/api/analyze", {
      method: "POST",
      body: fd,
      signal,
    });
  },
  analyzeSample: (sampleId: string, signal?: AbortSignal) =>
    request<{ report_id: string }>("/api/analyze_sample", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sample_id: sampleId }),
      signal,
    }),
  analyzeFileAsync: (file: File, signal?: AbortSignal) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<{ job_id: string }>("/api/analyze_async", {
      method: "POST",
      body: fd,
      signal,
    });
  },
  analyzeSampleAsync: (sampleId: string, signal?: AbortSignal) =>
    request<{ job_id: string }>("/api/analyze_sample_async", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sample_id: sampleId }),
      signal,
    }),
  analyzeBatchAsync: (files: File[], signal?: AbortSignal) => {
    const fd = new FormData();
    for (const file of files) fd.append("files", file);
    return request<{ job_id: string; items: JobItem[] }>("/api/analyze_batch_async", {
      method: "POST",
      body: fd,
      signal,
    });
  },
  /** SSE 订阅任务进度；失败时抛错，由调用方回退轮询。 */
  async watchJob(
    jobId: string,
    onJob: (job: JobStatus) => void,
    signal?: AbortSignal
  ): Promise<JobStatus> {
    const headers = new Headers();
    const token = getSessionToken();
    if (token) headers.set("X-Review-Session", token);
    const resp = await fetch(`/api/jobs/${jobId}/events`, { headers, signal });
    if (!resp.ok) throw new ApiError(resp.status, `HTTP ${resp.status}`);
    if (!resp.body) throw new ApiError(0, "浏览器不支持流式响应");
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() ?? "";
      for (const chunk of chunks) {
        const line = chunk
          .split("\n")
          .find((x) => x.startsWith("data:"));
        if (!line) continue;
        const job = JSON.parse(line.slice(5).trim()) as JobStatus;
        onJob(job);
        if (["done", "partial", "error", "cancelled"].includes(job.status)) return job;
      }
    }
    throw new ApiError(0, "SSE 连接结束但任务未完成");
  },
  job: (jobId: string, signal?: AbortSignal) =>
    request<JobStatus>(`/api/jobs/${jobId}`, { signal }, 30_000),
  cancelJob: (jobId: string) =>
    request<{ status: string }>(`/api/jobs/${jobId}/cancel`, { method: "POST" }),
  report: (id: string, signal?: AbortSignal) =>
    request<Report>(`/api/report/${id}`, { signal }),
  exportReport: (id: string) =>
    request<{ filename: string; content: string }>(`/api/report/${id}/export`),
  revisedReport: (id: string) =>
    request<{
      filename: string;
      applied: number;
      auto_fixable: number;
      paragraphs: string[];
      content: string;
    }>(`/api/report/${id}/revised`),
  downloadExport: (id: string, fmt: "md" | "docx") =>
    fmt === "docx"
      ? downloadBlob(`/api/report/${id}/export?fmt=docx`, `清源审校报告_${id}.docx`)
      : downloadBlob(`/api/report/${id}/export?fmt=md`, `清源审校报告_${id}.md`).then(
          () => ""
        ),
  downloadRevised: (id: string, fmt: "txt" | "docx") =>
    fmt === "docx"
      ? downloadBlob(
          `/api/report/${id}/revised?fmt=docx`,
          `清源审校自动修正稿_${id}.docx`
        )
      : downloadBlob(
          `/api/report/${id}/revised?fmt=json`,
          `清源审校自动修正稿_${id}.txt`
        ).then(() => ""),
  chatWithReport: (
    id: string,
    question: string,
    history: { role: "user" | "assistant"; content: string }[]
  ) =>
    request<{ answer: string; basis_ids: string[] }>(`/api/report/${id}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, history }),
    }),
  corpusSearch: (q: string) =>
    request<CorpusSearchResponse>(
      `/api/corpus/search?q=${encodeURIComponent(q)}`
    ),
  evidence: (kind: string, id: string) =>
    request<EvidenceDetail>(
      `/api/evidence/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`
    ),
  login: (username: string, password: string) =>
    request<{ token: string; expires_in: number; username: string }>(
      "/api/login",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      }
    ),
};
