// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { useReviewJobs } from "../useReviewJobs";
import { BatchPanel } from "./BatchPanel";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("上传→轮询→打开报告 主链路", () => {
  it("startAsync 返回 job_id，轮询到 done 后以 report_id 打开报告", async () => {
    // SSE 不可用时回退轮询
    vi.spyOn(api, "watchJob").mockRejectedValue(new Error("SSE 不可用"));
    const jobSpy = vi.spyOn(api, "job").mockResolvedValue({
      job_id: "j1",
      status: "done",
      progress: 100,
      stage: "完成",
      filename: "a.txt",
      report_id: "r1",
      error: "",
    });
    const onOpenReport = vi.fn(async () => undefined);
    const { result } = renderHook(() =>
      useReviewJobs({ asyncJobs: true, onOpenReport, onAuthError: vi.fn() })
    );

    await act(async () => {
      await result.current.run(
        async () => ({ report_id: "sync" }),
        async () => ({ job_id: "j1" })
      );
    });

    expect(jobSpy).toHaveBeenCalledWith("j1", expect.any(AbortSignal));
    expect(onOpenReport).toHaveBeenCalledWith("r1", expect.any(AbortSignal));
    expect(result.current.error).toBe("");
    expect(result.current.busy).toBe(false);
  });

  it("批量任务轮询到 partial：不报错，逐项错误呈现在列表中", async () => {
    vi.spyOn(api, "watchJob").mockRejectedValue(new Error("SSE 不可用"));
    vi.spyOn(api, "analyzeBatchAsync").mockResolvedValue({ job_id: "jb", items: [] });
    vi.spyOn(api, "job").mockResolvedValue({
      job_id: "jb",
      status: "partial",
      progress: 100,
      stage: "完成（1 篇失败）",
      filename: "",
      report_id: "",
      error: "",
      items: [
        {
          filename: "a.docx",
          status: "done",
          progress: 100,
          stage: "完成",
          report_id: "r1",
          error: "",
          findings: 3,
          sevA: 1,
        },
        {
          filename: "b.pdf",
          status: "error",
          progress: 100,
          stage: "失败",
          report_id: "",
          error: "PDF 未提取到文本",
          findings: 0,
          sevA: 0,
        },
      ],
    });

    // 最小组件：驱动 hook 并把 batchItems 交给 BatchPanel 呈现
    function Probe() {
      const jobs = useReviewJobs({
        asyncJobs: true,
        onOpenReport: async () => undefined,
        onAuthError: vi.fn(),
      });
      return (
        <div>
          <button
            onClick={() =>
              void jobs.runBatch([
                new File(["a"], "a.docx"),
                new File(["b"], "b.pdf"),
              ])
            }
          >
            开始批量
          </button>
          {jobs.error && <p role="alert">{jobs.error}</p>}
          <BatchPanel
            busy={jobs.busy}
            items={jobs.batchItems}
            onFiles={vi.fn()}
            onOpen={vi.fn()}
          />
        </div>
      );
    }
    render(<Probe />);
    fireEvent.click(screen.getByText("开始批量"));

    await waitFor(() =>
      expect(screen.getByText("PDF 未提取到文本")).toBeInTheDocument()
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("a.docx")).toBeInTheDocument();
    expect(screen.getByText(/批量结束：1 篇完成、1 篇失败/)).toBeInTheDocument();
  });
});
