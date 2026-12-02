/**
 * 标注工具（data/evalset/annotation_tool.html）端到端冒烟测试。
 * 复用 web/node_modules 的 jsdom，验证：载入模板 → 选词标记 → 校验拦截 →
 * kind 映射 → 导出 JSONL → 导出文件可被 scripts/inter_annotator_agreement.py 计算。
 * 运行：node scripts/test_annotation_tool.mjs（需先在 web/ 下 npm install）
 */
import { createRequire } from "node:module";
import { readFileSync, mkdtempSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(join(ROOT, "web", "package.json"));
const { JSDOM } = require("jsdom");

const html = readFileSync(join(ROOT, "data", "evalset", "annotation_tool.html"), "utf8");
const tpl = readFileSync(join(ROOT, "data", "evalset", "second_annotations_template.jsonl"), "utf8");

const dom = new JSDOM(html, { runScripts: "dangerously", url: "file:///annotation_tool.html" });
const w = dom.window;
w.confirm = () => true;
let blobText = null;
w.URL.createObjectURL = (b) => {
  b.text().then((t) => (blobText = t));
  return "blob:fake";
};
w.URL.revokeObjectURL = () => {};

const ev = (code) => w.eval(code);
let failed = 0;
const check = (name, ok, extra = "") => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${extra ? "  " + extra : ""}`);
  if (!ok) failed += 1;
};

// 1) 载入模板
ev(`load(${JSON.stringify(tpl)}, "t.jsonl")`);
check("载入 26 篇稿件", ev("docs.length") === 26, `docs=${ev("docs.length")}`);
check("稿件列表渲染", ev(`document.querySelectorAll("#list .item").length`) === 26);

// 2) 选中文字 → 打开面板
const firstPara = ev("docs[0].paragraphs[0]");
const span = firstPara.slice(0, 2);
ev(`pending = { paraIdx: 1, span: ${JSON.stringify(span)} }`);
ev(`document.getElementById("popBtn").click()`);
check("标记面板打开", ev(`document.getElementById("panel").classList.contains("show")`));

// 3) 选类别/严重度 → 写入标签
ev(`pick("cat", "易错词", document.querySelectorAll("#catOpts button")[2])`);
ev(`pick("sev", "C", document.querySelectorAll("#sevOpts button")[2])`);
ev(`document.getElementById("okBtn").click()`);
const lab = ev(`JSON.stringify(docs[0].labels[0])`);
check("标签写入", ev("docs[0].labels.length") === 1, lab);
check("span 高亮渲染", ev(`document.querySelectorAll("#paras mark").length`) === 1);

// 4) 非法 span（不在段内）被拦截
let alerted = false;
w.alert = () => (alerted = true);
ev(`pending = { paraIdx: 1, span: "这段文字不存在XX" }`);
ev(`document.getElementById("popBtn").click()`);
check(
  "非法 span 拦截",
  alerted && !ev(`document.getElementById("panel").classList.contains("show")`),
);

// 5) kind 自动映射
ev(`pending = { paraIdx: 1, span: ${JSON.stringify(span)} }`);
ev(`document.getElementById("popBtn").click()`);
ev(`pick("cat", "一致性问题", document.querySelector('#catOpts button[data-c="一致性问题"]'))`);
ev(`pick("sev", "B", document.querySelector('#sevOpts button[data-s="B"]'))`);
ev(`document.getElementById("okBtn").click()`);
check("kind 自动映射", ev(`docs[0].labels[1].kind`) === "consistency");

// 6) 导出 JSONL
ev(`document.getElementById("exportBtn").click()`);
setTimeout(() => {
  try {
    const rows = blobText.trim().split("\n").map(JSON.parse);
    check(
      "导出 JSONL 结构",
      rows.length === 26 &&
        rows[0].labels.length === 2 &&
        rows.every((r) => r.id && Array.isArray(r.paragraphs) && Array.isArray(r.labels)),
      `rows=${rows.length}`,
    );
    // 7) 导出文件可被 IAA 脚本计算（无 Python 环境时跳过，如 CI frontend job）
    const tmp = mkdtempSync(join(tmpdir(), "iaa-"));
    const outFile = join(tmp, "out.jsonl");
    writeFileSync(outFile, blobText, "utf8");
    let r = null;
    try {
      const out = execFileSync(
        process.env.PYTHON || join(ROOT, ".venv", "Scripts", "python.exe"),
        [
          join(ROOT, "scripts", "inter_annotator_agreement.py"),
          "--a",
          join(ROOT, "data", "evalset", "holdout.jsonl"),
          "--b",
          outFile,
        ],
        { encoding: "utf8" },
      );
      r = JSON.parse(out);
    } catch (e) {
      if (e.code === "ENOENT") console.log("SKIP  IAA 联动（未找到 Python，仅本地验证）");
      else throw e;
    }
    if (r) {
      check(
        "IAA 脚本可计算导出文件",
        r.iaa.n_units === 26 && typeof r.span.exact_rate === "number",
        `alpha=${r.iaa.alpha} span_exact=${r.span.exact_rate}`,
      );
    }
    rmSync(tmp, { recursive: true, force: true });
  } catch (e) {
    check("导出/IAA 流程", false, e.message);
  }
  console.log(failed === 0 ? "ALL PASS" : `${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
}, 50);
