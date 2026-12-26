"""Local-only import preview. Files are not sent to a model or stored as originals."""
from io import BytesIO
from pathlib import Path
import json
import re

MAX_FILE = 10 * 1024 * 1024
MAX_PIECES = 500
PIECE_LEN = 640  # Smaller than the agent's bounded 700-character read window.


def split_passages(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    while len(text) > PIECE_LEN:
        part = text[:PIECE_LEN]
        end = max(part.rfind(mark) + 1 for mark in ("\n", "。", "！", "？", "；"))
        end = end if end >= PIECE_LEN // 2 else PIECE_LEN
        yield text[:end].strip()
        text = text[end:].lstrip()
    if text:
        yield text


def parse_file(name, data, category, origin=""):
    """Return searchable pieces and page numbers where no text was extracted."""
    if not data or len(data) > MAX_FILE:
        raise ValueError("请选择非空且不超过 10 MB 的文件。")
    if not category.strip() or len(category) > 100 or len(origin) > 120:
        raise ValueError("请检查分类及来源信息。")
    path = Path(name)
    suffix = path.suffix.casefold()
    if suffix == ".pdf":
        from pypdf import PdfReader
        try:
            pdf = PdfReader(BytesIO(data))
            if pdf.is_encrypted or len(pdf.pages) > MAX_PIECES:
                raise ValueError()
        except Exception:
            raise ValueError("请选择能正常打开、未加密且不超过 500 页的 PDF。") from None
        pages = ((i, page.extract_text() or "") for i, page in enumerate(pdf.pages, 1))
    elif suffix in {".md", ".txt", ".json"}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError("请先把文本另存为 UTF-8 编码。") from None
        if suffix == ".json":
            try:
                items = json.loads(text)
            except (ValueError, RecursionError):
                raise ValueError("JSON 解析失败，请使用模板格式。") from None
            if not isinstance(items, list) or not 1 <= len(items) <= MAX_PIECES:
                raise ValueError("JSON 顶层需要包含 1–500 个资料对象。")
            output = []
            for i, item in enumerate(items, 1):
                if not isinstance(item, dict):
                    raise ValueError(f"第 {i} 项需要是对象。")
                output.append({**item, "category": item.get("category", category),
                               "origin": item.get("origin") or origin or path.name[:200]})
            return output, []
        pages = [(None, text)]
    else:
        raise ValueError("支持 PDF、TXT、Markdown 和 JSON。")

    result, skipped = [], []
    try:
        for page, raw in pages:
            clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw).strip()
            if not clean:
                if page is not None:
                    skipped.append(page)
                continue
            for number, passage in enumerate(split_passages(clean), 1):
                if len(result) >= MAX_PIECES:
                    raise ValueError("文件拆分后超过 500 段，请分册导入。")
                position = (f"第 {page} 页 · " if page is not None else "") + f"第 {number} 段"
                result.append({"category": category, "title": f"{path.stem[:120]} · {position}",
                               "content": passage,
                               "origin": f"{origin or path.name[:160]} · {position}"})
    except ValueError:
        raise
    except Exception:
        raise ValueError("文件文本提取失败，请检查文件或先转为 UTF-8 文本。") from None
    if not result:
        raise ValueError("未提取到可检索文本。扫描件请先做 OCR，再导入可复制文字的版本。")
    return result, skipped
