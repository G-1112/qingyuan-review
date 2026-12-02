export type Tab = "review" | "corpus" | "about";

export interface RecentInfo {
  report_id: string;
  filename: string;
  title: string;
  time: string;
}

export interface BatchItem {
  name: string;
  state: "pending" | "running" | "done" | "error";
  findings?: number;
  sevA?: number;
  report_id?: string;
  detail?: string;
}
