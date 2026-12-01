"""Archive BJX policy lists and article bodies without publishing challenge pages."""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse
from xml.sax.saxutils import escape

from lxml import html

ROOT = Path(__file__).resolve().parent
PAGE = "https://news.bjx.com.cn/zc/1/"
FEED = "https://zhengboyuan.github.io/bjx-policy-rss/feed.xml"
CST = timezone(timedelta(hours=8))
CONTENT_NAMESPACE = "http://purl.org/rss/1.0/modules/content/"
MIN_CONTENT_CHARS = 40
ALLOWED_TAGS = {
    "p", "br", "strong", "b", "em", "i", "h2", "h3", "h4",
    "ul", "ol", "li", "blockquote", "table", "thead", "tbody",
    "tfoot", "tr", "td", "th", "a", "img", "span", "sup", "sub",
}
DROP_TAGS = {
    "script", "style", "iframe", "form", "input", "button", "textarea",
    "select", "option", "noscript", "object", "embed", "svg", "canvas",
}
ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
ET.register_namespace("content", CONTENT_NAMESPACE)


def is_verification_page(raw: str) -> bool:
    """Recognise common Aliyun/WAF challenge markers, not just HTTP errors."""
    lowered = raw.lower()
    markers = (
        "滑动验证", "请拖动滑块", "请完成安全验证", "验证后继续访问",
        "aliyunwaf", "aliyun_waf", "waf_captcha", "captcha.aliyun.com",
        "window._config_", "访问验证",
    )
    return any(marker in lowered for marker in markers)


def parse_page(raw: str, base_url: str = PAGE) -> tuple[list[dict], int]:
    if is_verification_page(raw):
        raise ValueError("Access verification page received; archive unchanged")
    tree = html.fromstring(raw)
    rows = tree.xpath(
        '//div[contains(concat(" ",normalize-space(@class)," ")," cc-list-content ")]/ul/li'
    )
    if not rows:
        raise ValueError("Public policy list missing; possible access verification. Archive unchanged.")
    items = []
    for row in rows:
        links = row.xpath("./a[@href]")
        dates = row.xpath("./span/text()")
        if len(links) != 1 or len(dates) != 1:
            raise ValueError("Unexpected policy row structure")
        title = " ".join(links[0].text_content().split())
        url = urljoin(base_url, links[0].get("href"))
        target = urlparse(url)
        if (
            not title
            or target.scheme not in {"https", "http"}
            or not (target.hostname or "").endswith(".bjx.com.cn")
        ):
            raise ValueError("Unexpected article link")
        published = datetime.strptime(dates[0].strip(), "%Y-%m-%d").replace(tzinfo=CST)
        items.append({"title": title, "url": url, "published_at": published.isoformat()})
    maximum = tree.xpath('//input[@name="pageNumber"]/@max')
    if len(maximum) != 1 or not maximum[0].isdigit() or not 1 <= int(maximum[0]) <= 1000:
        raise ValueError("Cannot determine archive pagination")
    return items, int(maximum[0])


def _safe_url(value: str | None, base_url: str) -> str | None:
    if not value:
        return None
    url = urljoin(base_url, value.strip())
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    return url


def clean_article(article, article_url: str) -> None:
    """Clean a selected .cc-article element in place."""
    for element in list(article.iter()):
        if element is article:
            continue
        if not isinstance(element.tag, str):
            element.drop_tree()
        elif element.tag in DROP_TAGS:
            element.drop_tree()
        elif element.tag not in ALLOWED_TAGS:
            element.drop_tag()

    for element in list(article.iter()):
        if element is article or not isinstance(element.tag, str):
            continue
        attributes = dict(element.attrib)
        element.attrib.clear()
        if element.tag == "a":
            href = _safe_url(attributes.get("href"), article_url)
            if href:
                element.set("href", href)
        elif element.tag == "img":
            src = _safe_url(attributes.get("src"), article_url)
            if not src:
                element.drop_tree()
                continue
            element.set("src", src)
            if attributes.get("alt"):
                element.set("alt", attributes["alt"])


def _inner_html(element) -> str:
    return escape(element.text or "") + "".join(
        html.tostring(child, encoding="unicode", method="html") for child in element
    )


def extract_article_content(raw: str, article_url: str) -> tuple[str, str]:
    """Return safe inner HTML and plain text from only #article_cont .cc-article."""
    if is_verification_page(raw):
        raise ValueError("Article access requires verification")
    tree = html.fromstring(raw)
    articles = tree.xpath(
        '//*[@id="article_cont"]//*[contains(concat(" ",normalize-space(@class)," ")," cc-article ")]'
    )
    if len(articles) != 1:
        raise ValueError("Expected exactly one #article_cont .cc-article")
    article = articles[0]
    clean_article(article, article_url)
    content_html = _inner_html(article).strip()
    content_text = " ".join(article.text_content().split())
    if len(content_text) < MIN_CONTENT_CHARS:
        raise ValueError(f"Article body too short ({len(content_text)} characters)")
    return content_html, content_text


def normalise_record(item: dict) -> dict:
    record = dict(item)
    has_content = bool(record.get("content_html") and record.get("content_text"))
    record.setdefault("content_html", None)
    record.setdefault("content_text", None)
    record.setdefault("content_fetched_at", None)
    record.setdefault("content_status", "ok" if has_content else "pending")
    record.setdefault("content_error", None)
    return record


def mark_content_success(item: dict, content_html: str, content_text: str, fetched_at: str) -> None:
    item.update({
        "content_html": content_html,
        "content_text": content_text,
        "content_fetched_at": fetched_at,
        "content_status": "ok",
        "content_error": None,
    })


def mark_content_failure(item: dict, error: Exception) -> None:
    """Record a retryable failure without discarding a previously saved body."""
    item["content_status"] = "failed"
    item["content_error"] = f"{type(error).__name__}: {error}"[:500]


class Fetcher:
    """HTTP-first fetcher with one reusable Playwright context as fallback."""

    def __init__(self, headed: bool = False, verify_timeout: int = 120, interval: float = 2.0):
        self.headed = headed
        self.verify_timeout = verify_timeout
        self.interval = interval
        self.last_request = 0.0

    def __enter__(self):
        self.driver = self.browser = self.context = self.page = None
        return self

    def __exit__(self, *args):
        if self.browser:
            self.browser.close()
        if self.driver:
            self.driver.stop()

    def _wait(self) -> None:
        remaining = self.interval - (time.monotonic() - self.last_request)
        if remaining > 0:
            time.sleep(remaining)
        self.last_request = time.monotonic()

    def _start_browser(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            raise RuntimeError("HTTP failed and Playwright is not installed") from error
        self.driver = sync_playwright().start()
        options = {"headless": not self.headed}
        if os.environ.get("BROWSER_EXECUTABLE"):
            options["executable_path"] = os.environ["BROWSER_EXECUTABLE"]
        self.browser = self.driver.chromium.launch(**options)
        self.context = self.browser.new_context()
        self.page = self.context.new_page()

    def _browser_read(self, url: str, parser, selector: str):
        self._wait()
        self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        try:
            self.page.locator(selector).first.wait_for(timeout=10000)
        except Exception as error:
            if not self.headed:
                raise RuntimeError(
                    f"Cannot access {url}; page title: {self.page.title()}. No archive changes."
                ) from error
            print(
                f"请在打开的浏览器中手动完成滑动验证；不会自动处理验证码。"
                f"最多等待 {self.verify_timeout} 秒：{url}",
                flush=True,
            )
            try:
                self.page.locator(selector).first.wait_for(timeout=self.verify_timeout * 1000)
            except Exception as verify_error:
                raise RuntimeError(f"Verification did not complete for {url}") from verify_error
        return parser(self.page.content())

    def _read(self, url: str, parser, selector: str):
        if self.page is None:
            try:
                self._wait()
                request = urllib.request.Request(
                    url, headers={"User-Agent": "Mozilla/5.0 (compatible; BJXPolicyRSS/1.0)"}
                )
                with urllib.request.urlopen(request, timeout=40) as response:
                    raw = response.read().decode("utf-8", errors="replace")
                return parser(raw)
            except Exception as error:
                print(
                    f"HTTP access unavailable ({type(error).__name__}: {error}); trying browser",
                    flush=True,
                )
                self._start_browser()
        return self._browser_read(url, parser, selector)

    def read_list(self, number: int):
        url = urljoin(PAGE, f"/zc/{number}/")
        return self._read(url, parse_page, ".cc-list-content > ul > li")

    def read_article(self, url: str):
        return self._read(
            url,
            lambda raw: extract_article_content(raw, url),
            "#article_cont .cc-article",
        )


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes(content)
    temp.replace(path)


def text_summary(item: dict, limit: int = 300) -> str:
    if item.get("content_text"):
        text = " ".join(item["content_text"].split())
        return text[: limit - 1] + "…" if len(text) > limit else text
    return "正文尚未采集。请访问原文查看全文；后续运行可补齐正文。"


def build_feed(items: list[dict], status: dict) -> bytes:
    # Declare the namespace even while every item is still pending content.
    rss = ET.Element("rss", version="2.0", attrib={"xmlns:content": CONTENT_NAMESPACE})
    channel = ET.SubElement(rss, "channel")
    for tag, value in {
        "title": (
            "北极星电力网｜政策（历史归档与本机更新）"
            if status.get("archive_complete")
            else "北极星电力网｜政策（归档尚未完整，自动更新未启用）"
        ),
        "link": PAGE,
        "description": "非官方 RSS。本机采集公开列表与经安全清洗的正文；版权归原作者。",
        "language": "zh-cn",
        "ttl": "360",
        "lastBuildDate": format_datetime(datetime.fromisoformat(status["updated_at"])),
    }.items():
        ET.SubElement(channel, tag).text = value
    ET.SubElement(
        channel,
        "{http://www.w3.org/2005/Atom}link",
        href=FEED,
        rel="self",
        type="application/rss+xml",
    )
    for item in items:
        node = ET.SubElement(channel, "item")
        ET.SubElement(node, "title").text = item["title"]
        ET.SubElement(node, "link").text = item["url"]
        ET.SubElement(node, "guid", isPermaLink="true").text = item["url"]
        date = datetime.fromisoformat(item["published_at"])
        ET.SubElement(node, "pubDate").text = format_datetime(date)
        ET.SubElement(node, "description").text = text_summary(item)
        if item.get("content_html"):
            ET.SubElement(node, "content:encoded").text = item["content_html"]
    ET.indent(rss)
    xml = ET.tostring(rss, encoding="utf-8", xml_declaration=True)
    if len(ET.fromstring(xml).findall("./channel/item")) != len(items):
        raise ValueError("RSS item count mismatch")
    return xml


def publish(items, status):
    xml = build_feed(items, status)
    for path, value in [(ROOT / "data/notices.json", items), (ROOT / "public/status.json", status)]:
        atomic_write(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())
    atomic_write(ROOT / "public/feed.xml", xml)


def positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return number


def nonnegative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return number


def request_interval(value: str) -> float:
    number = float(value)
    if number < 1:
        raise argparse.ArgumentTypeError("request interval must be at least 1 second")
    return number


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true", help="Revisit every currently listed page")
    parser.add_argument("--content-limit", type=nonnegative_int, default=100)
    parser.add_argument("--all-content", action="store_true", help="Disable the per-run content limit")
    parser.add_argument("--request-interval", type=request_interval, default=2.0)
    parser.add_argument("--headed", action="store_true", help="Show browser for manual verification")
    parser.add_argument("--verify-timeout", type=positive_int, default=120)
    args = parser.parse_args()

    archive = ROOT / "data/notices.json"
    previous = json.loads(archive.read_text()) if archive.exists() else []
    records = {item["url"]: normalise_record(item) for item in previous}
    status_path = ROOT / "public/status.json"
    old_status = json.loads(status_path.read_text()) if status_path.exists() else {}
    must_scan_all = args.full or not old_status.get("archive_complete", False)
    known = set(records)
    fetched = set()
    signatures = set()
    consecutive_known = 0

    # Any list/pagination error escapes before publish(), leaving every output untouched.
    with Fetcher(args.headed, args.verify_timeout, args.request_interval) as fetcher:
        number, maximum = 1, 1
        while number <= maximum:
            current, maximum = fetcher.read_list(number)
            urls = {row["url"] for row in current}
            signature = tuple(sorted(urls))
            if signature in signatures:
                raise ValueError(f"Duplicate page at {number}; archive unchanged")
            signatures.add(signature)
            consecutive_known = consecutive_known + 1 if urls <= known else 0
            fetched.update(urls)
            for row in current:
                records[row["url"]] = normalise_record({**records.get(row["url"], {}), **row})
            print(
                f"Page {number}/{maximum}: {len(current)} records, {len(fetched)} unique fetched",
                flush=True,
            )
            if previous and not must_scan_all and consecutive_known >= 2:
                break
            if number == maximum:
                break
            number += 1

        items = sorted(
            records.values(), key=lambda row: (row["published_at"], row["url"]), reverse=True
        )
        candidates = [
            item for item in items if not item.get("content_html") or not item.get("content_text")
        ]
        if not args.all_content:
            candidates = candidates[: args.content_limit]
        attempted = succeeded = failed = 0
        for item in candidates:
            attempted += 1
            try:
                content_html, content_text = fetcher.read_article(item["url"])
                mark_content_success(
                    item, content_html, content_text, datetime.now(CST).isoformat()
                )
                succeeded += 1
                print(f"Content OK: {item['url']}", flush=True)
            except Exception as error:
                mark_content_failure(item, error)
                failed += 1
                print(f"Content failed: {item['url']}: {error}", flush=True)

    completed_scan = number == maximum
    content_success_count = sum(item.get("content_status") == "ok" for item in items)
    content_pending_count = sum(item.get("content_status") == "pending" for item in items)
    content_failed_count = sum(item.get("content_status") == "failed" for item in items)
    status = {
        "updated_at": datetime.now(CST).isoformat(),
        "source_page": PAGE,
        "source_pages": maximum,
        "pages_fetched_this_run": number,
        "full_scan_this_run": must_scan_all and completed_scan,
        "fetched_unique_count": len(fetched),
        "archive_complete": completed_scan or old_status.get("archive_complete", False),
        "archive_count": len(items),
        "oldest_date": items[-1]["published_at"][:10] if items else None,
        "newest_date": items[0]["published_at"][:10] if items else None,
        "content_success_count": content_success_count,
        "content_pending_count": content_pending_count,
        "content_failed_count": content_failed_count,
        "content_attempted_this_run": attempted,
        "content_succeeded_this_run": succeeded,
        "content_failed_this_run": failed,
        "content_limit": None if args.all_content else args.content_limit,
        "automatic_updates": False,
        "mode": "local_collection",
        "coverage": "首次遍历栏目当前公开分页，此后累积保存；不包含官网已下架或不再列出的更早文章。",
    }
    publish(items, status)
    print(json.dumps(status, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
