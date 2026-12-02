"""规则引擎测试：命中、护栏、去重、格式规则。"""

from __future__ import annotations

from api.parsers.document import parse_document
from api.rules.engine import RuleEngine


def _run(text: str) -> tuple[RuleEngine, list]:
    engine = RuleEngine()
    paras = parse_document("t.txt", text.encode("utf-8"))
    findings, suppressed = engine.check(paras)
    return engine, findings


def rule_ids(findings):
    return [f.rule_id for f in findings]


def test_lexicon_hit():
    _, findings = _run("他迫不急待地跑出门。")
    assert "CW-001" in rule_ids(findings)


def test_guard_suppression():
    engine, findings = _run("“南朝鲜”是错误表述，应称韩国。")
    assert "BT-001" not in rule_ids(findings)
    assert engine.suppressed_count == 1


def test_guard_not_blocking_plain_use():
    _, findings = _run("代表团访问了南朝鲜的邻国。")
    assert "BT-001" in rule_ids(findings)


def test_dedup_substring():
    """「迫不急待」命中后，其内嵌「急待」不应重复报告。"""
    _, findings = _run("他迫不急待地跑出门。")
    assert "CW-001" in rule_ids(findings)
    assert "CW-037" not in rule_ids(findings)


def test_jiezhi_rule():
    _, findings = _run("截止12月31日，共有300人报名。")
    assert "CW-039" in rule_ids(findings)


def test_jiezhi_guard():
    _, findings = _run("报名工作已于昨日截止。截止日期为12月1日。")
    assert "CW-039" not in rule_ids(findings)


def test_repeated_punctuation():
    _, findings = _run("太好了！！真的吗？？")
    assert "FMT-001" in rule_ids(findings)


def test_english_period_after_chinese():
    _, findings = _run("测试结束了. 下一段开始。")
    assert "FMT-003" in rule_ids(findings)


def test_english_comma_after_chinese():
    _, findings = _run("第一项任务，第二项任务, 第三项任务。")
    assert "FMT-004" in rule_ids(findings)


def test_ellipsis_english():
    _, findings = _run("他欲言又止...最终没有说话。")
    assert "FMT-002" in rule_ids(findings)


def test_bracket_unpaired():
    _, findings = _run("会议（详见附件在北京召开。")
    assert "FMT-005" in rule_ids(findings)


def test_reduce_beishu():
    _, findings = _run("今年成本减少了2倍。")
    assert "NUM-05" in rule_ids(findings)


def test_gaishu_dunhao():
    _, findings = _run("大会为期三、四天。")
    assert "FMT-008" in rule_ids(findings)


def test_gaishu_dunhao_guard_registers_span():
    """教学语境豁免须登记 suppressed_spans（供 LLM 联动豁免），否则弱模型会在该位置误报。"""
    engine = RuleEngine()
    from api.parsers.document import parse_document

    paras = parse_document("t.txt", "语文课上老师举例：“三、四天”应写作“三四天”。".encode())
    findings, suppressed = engine.check(paras)
    fids = [f.rule_id for f in findings]
    assert "FMT-008" not in fids
    assert suppressed == 1
    assert engine.suppressed_spans, "FMT-008 护栏豁免必须登记 span"


def test_org_rename():
    _, findings = _run("环保部今天发布新规。")
    assert "GN-001" in rule_ids(findings)


def test_jianyuce_banned():
    _, findings = _run("该公司被指为杀人犯后引发争议。")
    assert "BT-008" in rule_ids(findings)


def test_jianyuce_guard():
    _, findings = _run("法院依法判决后，他成为杀人犯。")
    assert "BT-008" not in rule_ids(findings)


def test_no_false_positive_on_clean_text():
    text = (
        "2026年11月25日，市生态环境局发布空气质量报告，全市优良天数比例达到92%。"
        "报告显示，与去年同期相比，PM2.5平均浓度下降了12%。市民纷纷表示，秋冬季的蓝天越来越多。"
        "相关负责人介绍，下一步将聚焦机动车尾气治理，截至年底完成5000辆老旧车辆淘汰。"
    )
    _, findings = _run(text)
    assert findings == [], [f"{f.rule_id}:{f.text}" for f in findings]
