# 清源审校 —— 面向媒体稿件的可溯源智能审校 Agent（v1.4）

> 人民数据 OPC 创业专项赛 · 命题方向「媒体与传播」 · 子命题「语料应用与内容审校」（兼及媒体资料检索）
>
> 规则引擎（词库+格式规则+误报护栏）→ 语料检索接地 LLM 逐段审校 → 稿件级一致性核查 → 复审 Agent 工具调用核验 → 融合分级报告 + 一键自动修正稿 + 审校问答 + 批量审校 + docx 双导出。
> **每条差错均附规范依据引文**，杜绝"凭空报错"。

## 在线体验（公网部署实例）

`https://qingyuan-review.app.workbuddy.host/?sharecode=AZSTTZ7N4H`

访问口令随报名表提供（不随仓库公开）。进入后建议路径：样例 S01 一键审校 → 点开任一差错的「核对依据」→ 展开复审 Agent 工具轨迹 → 导出修订稿。部署形态与边界（单实例、多 worker 未验证）见《测试与评估报告》§5。

## 效果速览（v3 · 自建 60 篇标注集，全部可一键复现）

| 引擎 | 划分 | 精确率 P | 召回率 R | F1 | 严重度一致率 |
|---|---|---|---|---|---|
| **清源全管线** | **holdout 盲测（26 篇）** | **0.962** | **0.962** | **0.962** | 1.000 |
| 清源全管线 | dev（34 篇） | 1.000 | 1.000 | 1.000 | 1.000 |
| 纯规则引擎 | all（60 篇） | 1.000 | 0.704 | 0.826 | 1.000 |
| 裸 LLM 对照 | all（60 篇） | 0.451 | 0.775 | 0.570 | — |

- 注入攻击对照：**5/5** 防护通过（新增跨段隐藏指令、工具滥用诱导两类）；
- 跨模型对照（GLM-4-flash）：holdout F1 0.792，规则层 10/10 稳定，裸 GLM 仅 0.447——LLM 语义层为模型能力函数，规则层模型无关（详见测试报告 §3.8）；
- 跨段一致性核查：6 处稿件级事实矛盾全检出（纯规则与逐段审校均无法覆盖）；
- dev/holdout 分层 50/50（seed=2026 固化），holdout 仅盲测一次；
- 证据文件：`docs/_eval_*.json`、`docs/_injection_test.json`、`docs/_e2e_run.log`；复现命令见下。

## 10 分钟极速复现

```powershell
# 1) 后端（Python 3.11+，uv 管理）
cd qingyuan-review
uv sync --extra dev
# 离线演示（无需 Key，仅规则引擎）：
.venv\Scripts\python.exe -m uvicorn api.main:app --port 8000

# 真实 LLM 全功能（OpenAI 兼容协议，如 DeepSeek）：
$env:LLM_API_KEY="sk-..."          # 建议存放于仓库外（如 <workspace>/.secrets/）
.venv\Scripts\python.exe -m uvicorn api.main:app --port 8000

# 2) 前端（可选：后端已有内置静态页兜底）
cd web && npm install && npm run build   # 产物输出 web/site，后端单端口托管

# 3) 评测复现
.venv\Scripts\python.exe scripts\build_evalset.py
.venv\Scripts\python.exe scripts\evaluate_accuracy.py --engine rule  --split all --dump docs/_eval_rule.json
$env:LLM_API_KEY="sk-..."
.venv\Scripts\python.exe scripts\evaluate_accuracy.py --engine full  --split dev --dump docs/_eval_full_dev.json
.venv\Scripts\python.exe scripts\evaluate_accuracy.py --engine full  --split holdout --dump docs/_eval_full_holdout.json
.venv\Scripts\python.exe scripts\llm_baseline_ab_test.py --split all --dump docs/_eval_baseline.json
.venv\Scripts\python.exe scripts\injection_ab_test.py --dump docs/_injection_test.json

# 4) 测试
.venv\Scripts\python.exe -m pytest tests -q        # 120 项
$env:LLM_API_KEY="sk-..."; .venv\Scripts\python.exe scripts\e2e_smoke.py   # 38 项
```

浏览器打开 http://127.0.0.1:8000/ 即可使用；样例稿件一键审校；语料检索页可查规范依据。

## 功能

- **稿件审校**：docx/txt/md 上传（或内置样例），批注式报告 + 差错卡（依据引文、修改建议、来源引擎）+ Markdown 报告导出；
- **一键修订稿**：规则可安全替换的词形差错（词库 replace_with 项 + 全角数字）自动应用并导出修订后全文，语义类建议保留人工处理；
- **跨段一致性核查**：稿件级事实矛盾检出（数量/日期/名称/时序），严格防误报（概数并存、分期推进不算矛盾）；
- **三级严重度**：A 重大差错（政治性/导向性/事实性硬伤）/ B 一般差错（错别字、语法、标点、数字用法）/ C 提示建议；
- **语料检索**：内置 43 条规范依据条目（国标要点、公开规范用语要求等整理条目），TF-IDF 检索；
- **依据一键核对**：每条差错可点开查看完整出处（词库条目 / 语料条目 / 内置格式规则），报告同步统计「依据可验证率」；
- **复审轨迹可审计**：Agent 工具调用全量留档并在界面展示；
- **误报护栏**：引述/教学语境（"X 是错误表述""旧称"等）自动豁免且两引擎口径一致，豁免计数透明上报；
- **访问门禁**（可选）：账号口令 + HMAC 会话令牌 + ?code= 直链，防公网滥用。

## 技术栈

FastAPI + python-docx + 自研 TF-IDF 检索器（零向量库依赖）+ OpenAI 兼容 LLM（DeepSeek 实测）+ React/Vite/Tailwind。

## 目录结构

```
api/            后端（parsers/rules/retrieval/llm/agent/consistency/revise + 路由 + 门禁 + 限流）
data/lexicon/   审校词库（95 条，逐条标注公开规范来源，含误报护栏与自动修正字段）
data/corpus/    规范语料库（43 条要点整理条目）
data/samples/   演示样例稿件（原创虚构）
data/evalset/   自建评测集（60 篇原创稿，81 条标注，dev/holdout 分层）
scripts/        评测、对照实验、注入测试、端到端冒烟
tests/          单元测试（120 项，全离线可跑）
web/            React 前端（构建产物 site/ 由后端托管）
docs/           技术文档、测试与评估报告、评测原始数据
```

## 安全与合规

- 公网保险丝 `PUBLIC_DEPLOY=1`：强制离线，Key 连读都不允许；
- Prompt 注入防护：稿件内容一律视为数据，指令性文字不执行且降级为提示；
- 上传文件仅驻内存处理；密钥不入库不入部署包（存放于仓库外 `.secrets/`）；
- 全部词库/语料/稿件/评测集均为团队依据**公开**国家标准与行业资料整理的原创资产，无真实个人信息。
