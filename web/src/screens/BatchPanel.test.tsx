// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach } from "vitest";
import { describe, expect, it, vi } from "vitest";
import { BatchPanel } from "./BatchPanel";
import type { BatchItem } from "./types";

afterEach(cleanup);

const items: BatchItem[] = [
  { name: "a.docx", state: "done", findings: 3, sevA: 1, report_id: "r1" },
  { name: "b.txt", state: "done", findings: 2, sevA: 0, report_id: "r2" },
  { name: "c.pdf", state: "error", detail: "PDF 未提取到文本" },
];

describe("BatchPanel", () => {
  it("renders per-item results and opens a report", () => {
    const onOpen = vi.fn();
    render(<BatchPanel busy={false} items={items} onFiles={vi.fn()} onOpen={onOpen} />);
    expect(screen.getByText("a.docx")).toBeInTheDocument();
    expect(screen.getByText("c.pdf")).toBeInTheDocument();
    expect(screen.getByText("PDF 未提取到文本")).toBeInTheDocument();
    expect(screen.getByText(/批量结束：2 篇完成、1 篇失败/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByText("查看报告")[0]);
    expect(onOpen).toHaveBeenCalledWith("r1");
  });

  it("disables file selection while busy", () => {
    render(<BatchPanel busy items={[]} onFiles={vi.fn()} onOpen={vi.fn()} />);
    expect(screen.getAllByText("选择多个文件")[0]).toBeDisabled();
  });
});
