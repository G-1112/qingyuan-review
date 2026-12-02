"""文档解析：docx / txt / md → 段落列表。

设计要点：
- 保留位置信息（段落内字符偏移），供批注与 span 匹配；
- 空段、纯空白段丢弃；标题段（md 的 # 行 / docx Heading 样式 / 单行短句）单独标记；
- docx 按正文段落顺序读取；txt/md 按行聚合（连续非空行合并为一段）。
"""

from __future__ import annotations

import io
import re
import zipfile

from api.schemas import Paragraph

# docx 解压炸弹护栏：上传体积已在 API 层限制 10MB，这里再限制解压后总量与条目数。
MAX_DOCX_UNCOMPRESSED = 50 * 1024 * 1024
MAX_DOCX_ENTRIES = 2000

SUPPORTED_SUFFIXES = {".txt", ".md", ".markdown", ".docx", ".pdf"}

_HEADING_MD = re.compile(r"^\s{0,3}#{1,6}\s+")


def _strip_md_heading(text: str) -> tuple[str, bool]:
    """去掉 md 标记，返回（正文, 是否标题）。"""
    m = _HEADING_MD.match(text)
    if m:
        return text[m.end() :].strip(), True
    return text.strip(), False


def _is_title_like(text: str) -> bool:
    return bool(text) and len(text) <= 40 and not text.endswith(("。", "！", "？", "；", "，"))


def parse_txt_or_md(raw: bytes, suffix: str) -> list[Paragraph]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("gb18030", errors="replace")

    paragraphs: list[Paragraph] = []
    buffer: list[str] = []
    buffer_is_title = False

    def flush() -> None:
        nonlocal buffer, buffer_is_title
        joined = "".join(buffer).strip()
        if joined:
            paragraphs.append(
                Paragraph(para_idx=len(paragraphs), text=joined, is_title=buffer_is_title)
            )
        buffer = []
        buffer_is_title = False

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        body, is_title = _strip_md_heading(line)
        if is_title or _is_title_like(stripped):
            flush()
            body_clean = body.strip() or stripped
            if body_clean:
                paragraphs.append(
                    Paragraph(para_idx=len(paragraphs), text=body_clean, is_title=True)
                )
            continue
        buffer.append(stripped)
    flush()
    return paragraphs


def parse_docx(raw: bytes) -> list[Paragraph]:
    from docx import Document  # 延迟导入：离线路径不强制依赖

    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise ValueError("docx 结构异常（压缩包条目过多）")
            total = sum(i.file_size for i in infos)
            if total > MAX_DOCX_UNCOMPRESSED:
                raise ValueError("docx 解压后体积超过 50MB 上限")
    except zipfile.BadZipFile as e:
        raise ValueError("docx 文件损坏或不是有效的 Word 文档") from e

    from docx.table import Table
    from docx.text.paragraph import Paragraph as DocxParagraph

    doc = Document(io.BytesIO(raw))
    paragraphs: list[Paragraph] = []

    def add_text(text: str, *, is_title: bool = False) -> None:
        text = (text or "").strip()
        if text:
            paragraphs.append(
                Paragraph(para_idx=len(paragraphs), text=text, is_title=is_title)
            )

    def add_para(p) -> None:  # noqa: ANN001
        text = (p.text or "").strip()
        if not text:
            return
        style = ""
        try:
            style = (p.style.name or "").lower() if p.style is not None else ""
        except Exception:  # noqa: BLE001 — 样式名读取失败不影响解析
            style = ""
        add_text(text, is_title=("heading" in style) or ("标题" in style) or _is_title_like(text))

    # 页眉/页脚也常含标题、日期、栏目名，属于稿件内容的一部分
    for section in doc.sections:
        for p in section.header.paragraphs:
            add_text(p.text)
        for p in section.footer.paragraphs:
            add_text(p.text)

    # 按 body 顺序同时读取段落与表格（表格按行合并为一段，保留数字/人名上下文）
    body = doc.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            add_para(DocxParagraph(child, doc))
        elif tag == "tbl":
            table = Table(child, doc)
            for row in table.rows:
                cells = [(c.text or "").strip() for c in row.cells if (c.text or "").strip()]
                if cells:
                    add_text(" ｜ ".join(cells))
    return paragraphs


def parse_pdf(raw: bytes) -> list[Paragraph]:
    """PDF 文本层解析；扫描件无文本层时明确报错，不做 OCR 假装成功。"""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(raw))
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as e:  # noqa: BLE001 — pypdf 的异常类型较多
        raise ValueError("PDF 文件损坏或无法解析") from e
    text = "\n\n".join(p.strip() for p in pages if p.strip())
    if not text.strip():
        raise ValueError("PDF 未提取到文本（可能是扫描件/图片版），请转为 docx 或可复制文本的 PDF")
    return parse_txt_or_md(text.encode("utf-8"), ".pdf")


def parse_document(filename: str, raw: bytes) -> list[Paragraph]:
    """按扩展名分发解析。不支持的类型抛 ValueError。"""
    suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(f"不支持的文件类型：{suffix or '未知'}（支持 {sorted(SUPPORTED_SUFFIXES)}）")
    if suffix == ".docx":
        return parse_docx(raw)
    if suffix == ".pdf":
        return parse_pdf(raw)
    return parse_txt_or_md(raw, suffix)
