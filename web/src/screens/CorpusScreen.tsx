import { useState } from "react";
import { api } from "../api";

export function CorpusScreen() {
  const [q, setQ] = useState("");
  const [results, setResults] = useState<
    { entry: { id: string; title: string; text: string; source: string; tags: string[] }; score: number }[]
  >([]);
  const [busy, setBusy] = useState(false);
  const runSearch = async (query: string) => {
    if (!query.trim()) return;
    setBusy(true);
    setQ(query);
    try {
      const r = await api.corpusSearch(query.trim());
      setResults(r.results);
    } finally {
      setBusy(false);
    }
  };
  const quickChips = ["概数 顿号", "涉台表述", "倍数 增减", "引号 用法", "机构 名称", "句式杂糅"];
  return (
    <div className="space-y-4">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void runSearch(q);
        }}
        className="flex gap-2"
      >
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="检索审校规范语料，如：概数 顿号 / 涉台表述 / 倍数"
          className="w-full rounded-xl border border-slate-300 px-4 py-2.5 text-sm focus:border-sky-500 focus:outline-none"
        />
        <button
          disabled={busy}
          className="rounded-xl bg-sky-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
        >
          检索
        </button>
      </form>
      <div className="flex flex-wrap gap-1.5">
        <span className="text-xs text-slate-400">示例：</span>
        {quickChips.map((chip) => (
          <button
            key={chip}
            onClick={() => void runSearch(chip)}
            className="rounded-full border border-slate-300 px-2.5 py-1 text-xs text-slate-600 hover:border-sky-400 hover:text-sky-600"
          >
            {chip}
          </button>
        ))}
      </div>
      {results.length === 0 && !busy && (
        <p className="rounded-xl bg-white p-6 text-center text-sm text-slate-500 shadow-sm">
          输入关键词，检索内置的审校依据语料库（TF-IDF 检索）
        </p>
      )}
      <div className="space-y-3">
        {results.map(({ entry, score }) => (
          <div
            key={entry.id}
            className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
          >
            <div className="flex items-center gap-2">
              <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-bold text-slate-600">
                {entry.id}
              </span>
              <h3 className="text-sm font-bold text-slate-800">{entry.title}</h3>
              <span className="ml-auto text-[11px] text-slate-400">
                相关度 {score.toFixed(3)}
              </span>
            </div>
            <p className="mt-2 text-sm leading-6 text-slate-700">{entry.text}</p>
            <p className="mt-2 text-[11px] text-slate-400">来源：{entry.source}</p>
          </div>
        ))}
      </div>
    </div>
  );
}
