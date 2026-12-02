import type { Meta } from "../types";

export function AboutScreen({ meta }: { meta: Meta | null }) {
  return (
    <div className="space-y-4 text-sm leading-7 text-slate-700">
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-bold text-slate-900">关于清源审校</h2>
        <p className="mt-2">
          面向媒体稿件的可溯源智能审校 Agent：规则引擎（词库 + 格式规则 + 误报护栏）→
          语料检索接地 LLM 逐段审校 → 复审 Agent 工具调用核验 → 融合分级（A 重大 / B 一般 / C
          提示）。每条差错均附规范依据引文，杜绝“凭空报错”。
        </p>
        <p className="mt-2 text-xs text-slate-500">
          评测口径：自建 24 篇原创标注稿（分层 dev/holdout），全管线 holdout 盲测 F1 1.0
          （精度/召回/严重度一致率均 1.0）；裸 LLM 对照 F1 0.43（精确率仅 0.31）；注入攻击对照 3/3
          防护通过。详见《测试与评估报告》。
        </p>
      </div>
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h3 className="text-base font-bold text-slate-900">严重度分级</h3>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          <li><b className="text-red-600">A 重大差错</b>：政治性、导向性、事实性硬伤（禁用词、称谓严重不规范等），必须改；</li>
          <li><b className="text-amber-600">B 一般差错</b>：错别字、语法搭配、标点、数字用法，应当改；</li>
          <li><b className="text-sky-600">C 提示建议</b>：存疑提示与优化建议，供参考。</li>
        </ul>
      </div>
      <div className="rounded-2xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-400">
        <p>
          运行状态：{meta
            ? `v${meta.version} · ${meta.llm_mode === "llm" ? `LLM（${meta.llm_model}）` : "离线（仅规则）"} · 语料 ${meta.corpus_size} 条 · 词库 ${meta.lexicon_size} 条`
            : "加载中…"}
        </p>
        <p className="mt-1">词库与语料库为团队依据公开国家标准与公开行业资料整理的演示用知识资产，逐条标注来源性质。</p>
      </div>
    </div>
  );
}
