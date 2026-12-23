"""Verify the public sample fragments against official HTML and PDF originals.

Run separately from the app. No model configuration, user data or cookies are read.
"""
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
import argparse
import json
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

CATALOG = Path(__file__).with_name("public_cases.json")
ALLOWED_HOSTS = frozenset({
    "sdb.nea.gov.cn", "fjb.nea.gov.cn", "nyj.xlgl.gov.cn", "yjglj.luan.gov.cn",
    "www.guanganqu.gov.cn", "nyj.jining.gov.cn", "fgj.zhuhai.gov.cn", "www.beijing.gov.cn",
    "www.linshu.gov.cn", "hqc.hnie.edu.cn", "www.ybs.gov.cn", "swj.yueyang.gov.cn",
    "henb.nea.gov.cn", "www.zjg.gov.cn", "yjglj.beijing.gov.cn", "zfxxgk.nea.gov.cn",
    "www.sepc.edu.cn", "www.baoshan.gov.cn", "yjglj.yueyang.gov.cn",
    "www.huining.gov.cn", "www.shanghai.gov.cn", "www.yandu.gov.cn",
    "zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn",
})
MAX_BYTES = 12 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "template"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "template"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def normalize(text):
    return re.sub(r"\s+", "", text)


def html_text(raw):
    match = re.search(br"""charset\s*=\s*["']?([\w-]+)""", raw[:4096], re.I)
    charset = match[1].decode("ascii").lower() if match else "utf-8"
    if charset not in {"utf-8", "utf8", "gbk", "gb2312", "gb18030"}:
        raise ValueError("unsupported encoding")
    parser = VisibleText()
    parser.feed(raw.decode(charset, errors="replace"))
    parser.close()
    return normalize("".join(parser.parts))


def validate_url(url):
    loc = urlsplit(url)
    if loc.scheme != "https" or loc.netloc not in ALLOWED_HOSTS or loc.fragment:
        raise ValueError("source out of scope")


def fetch(url):
    validate_url(url)
    req = Request(url, headers={"User-Agent": "SmartGridGuardian QA/1.0 (public notice verification)"})
    with build_opener(NoRedirect()).open(req, timeout=15) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("response too large")
    return data


def extract_pages(data, pages):
    if pages == {0}:
        return {0: html_text(data)}
    if not data.startswith(b"%PDF-"):
        raise ValueError("PDF expected")
    from pypdf import PdfReader
    document = PdfReader(BytesIO(data))
    if not all(1 <= p <= len(document.pages) for p in pages):
        raise ValueError("unknown page")
    return {p: normalize(document.pages[p-1].extract_text()) for p in pages}


def page_numbers(item):
    return item.get("pages") or [item.get("page", 0)]


def verify(catalog, *, download=fetch, delay=0.65):
    results = []
    if any(case["source"] not in catalog["sources"] for case in catalog["cases"]):
        raise ValueError("未知样本来源")
    for index, (key, source) in enumerate(catalog["sources"].items()):
        if index:
            time.sleep(delay)
        cases = [item for item in catalog["cases"] if item["source"] == key]
        entry = {"source": key, "verified": [], "failed": []}
        try:
            data = download(source["url"])
            pages = extract_pages(data, {p for item in cases for p in page_numbers(item)})
            for item in cases:
                fragment = normalize(item["excerpt"])
                if item.get("format") == "table":
                    fragment = normalize(catalog["table"]["key"]) + fragment
                found = bool(fragment) and all(fragment in pages[p] for p in page_numbers(item))
                entry["verified" if found else "failed"].append(item["id"])
            entry["sha256"] = sha256(data).hexdigest()
        except Exception as exc:
            entry["failed"] = [item["id"] for item in cases]
            entry["error"] = type(exc).__name__
        print(key, "verified", ",".join(entry["verified"]) or "-",
              "failed", ",".join(entry["failed"]) or "-", entry.get("error", ""), flush=True)
        results.append(entry)
    return results


def main():
    parser = argparse.ArgumentParser(description="重新下载清单所列公开资料并比对短片段，不写入业务库")
    parser.add_argument("--report", type=Path, help="另存校验记录（不含全文）")
    args = parser.parse_args()
    if args.report and args.report.exists():
        parser.error("输出文件已存在，请选择新的文件名")
    raw = CATALOG.read_bytes().replace(b"\r\n", b"\n")
    catalog = json.loads(raw.decode("utf-8-sig"))
    results = verify(catalog)
    count = sum(len(row["verified"]) for row in results)
    print(f"Verified {count}/{len(catalog['cases'])} samples across {len(results)} sources.")
    if args.report:
        output = {"verified_at": datetime.now(timezone.utc).isoformat(),
                  "catalog_sha256": sha256(raw).hexdigest(), "results": results}
        args.report.parent.mkdir(parents=True, exist_ok=True)
        with args.report.open("x", encoding="utf-8", newline="\n") as handle:
            json.dump(output, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
    if count != len(catalog["cases"]) or any(row["failed"] for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
