"""解析器测试。"""

from __future__ import annotations

import io

import pytest

from api.parsers.document import parse_document


def test_txt_basic():
    raw = "标题在这里\n\n第一段内容。第二行继续。\n\n第二段内容。".encode()
    paras = parse_document("a.txt", raw)
    assert len(paras) == 3
    assert paras[0].is_title
    assert paras[1].text == "第一段内容。第二行继续。"
    assert paras[2].is_title is False


def test_md_heading():
    raw = "## 小标题\n正文内容，继续一段。".encode()
    paras = parse_document("a.md", raw)
    assert paras[0].text == "小标题"
    assert paras[0].is_title
    assert paras[1].is_title is False


def test_docx():
    from docx import Document

    buf = io.BytesIO()
    doc = Document()
    doc.add_heading("测试标题", level=1)
    doc.add_paragraph("这是正文第一段。")
    doc.add_paragraph("")
    doc.add_paragraph("这是正文第二段。")
    doc.save(buf)
    paras = parse_document("a.docx", buf.getvalue())
    texts = [p.text for p in paras]
    assert "测试标题" in texts
    assert "这是正文第一段。" in texts


def test_unsupported_type():
    with pytest.raises(ValueError):
        parse_document("a.exe", b"x")


def test_gb18030_fallback():
    raw = "中文编码回退测试。".encode("gb18030")
    paras = parse_document("a.txt", raw)
    assert paras[0].text == "中文编码回退测试。"
