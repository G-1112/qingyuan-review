// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "./api";
import { useReviewJobs } from "./useReviewJobs";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("useReviewJobs", () => {
  it("polls an async job and opens the report", async () => {
    vi.spyOn(api, "job").mockResolvedValue({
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

    expect(onOpenReport).toHaveBeenCalledWith("r1", expect.any(AbortSignal));
    expect(result.current.busy).toBe(false);
    expect(result.current.jobProgress).toBe(100);
  });

  it("falls back to sync when async endpoint is missing", async () => {
    const onOpenReport = vi.fn(async () => undefined);
    const { result } = renderHook(() =>
      useReviewJobs({ asyncJobs: true, onOpenReport, onAuthError: vi.fn() })
    );

    await act(async () => {
      await result.current.run(
        async () => ({ report_id: "sync-r" }),
        async () => {
          throw new ApiError(404, "not found");
        }
      );
    });

    expect(onOpenReport).toHaveBeenCalledWith("sync-r", expect.any(AbortSignal));
  });

  it("clears token through onAuthError on 401", async () => {
    const onAuthError = vi.fn();
    const { result } = renderHook(() =>
      useReviewJobs({ asyncJobs: true, onOpenReport: vi.fn(), onAuthError })
    );

    await act(async () => {
      await result.current.run(
        async () => {
          throw new ApiError(401, "需要凭证");
        },
        undefined
      );
    });

    expect(onAuthError).toHaveBeenCalledOnce();
  });
});
