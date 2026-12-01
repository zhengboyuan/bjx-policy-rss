import copy
import unittest
import xml.etree.ElementTree as ET

import collect


LONG_TEXT = "这是一段用于测试的能源政策正文，包含足够长的文字以确保不会被误判为空白或验证页面。"


def list_fixture(maximum=79):
    return f"""
    <html><body>
      <div class="cc-list-content"><ul>
        <li><a href="/html/20261105/1519064.shtml">  测试政策标题  </a><span>2026-11-05</span></li>
      </ul></div>
      <input name="pageNumber" max="{maximum}">
    </body></html>
    """


def article_fixture(body=None):
    if body is None:
        body = f"""
          <p onclick="steal()">{LONG_TEXT}<strong>重点内容</strong></p>
          <script>alert('bad')</script><style>p {{display:none}}</style>
          <iframe src="https://evil.example"></iframe>
          <form><input value="bad"><button>bad</button></form>
          <p><a href="../related.shtml" title="remove">相对链接</a>
             <a href="javascript:alert(1)">危险链接</a></p>
          <p><img src="/images/a.jpg" alt="政策图片" onerror="bad()">
             <img src="data:image/png;base64,bad" alt="丢弃"></p>
        """
    return f"""
    <html><body>
      <div id="article_cont">
        <nav>页面导航和相关推荐不应出现</nav>
        <div class="cc-article">{body}</div>
        <div class="share">分享按钮不应出现</div>
      </div>
      <aside>站外推荐不应出现</aside>
    </body></html>
    """


class ListParsingTests(unittest.TestCase):
    def test_list_and_pagination(self):
        items, maximum = collect.parse_page(list_fixture())
        self.assertEqual(maximum, 79)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "测试政策标题")
        self.assertEqual(
            items[0]["url"], "https://news.bjx.com.cn/html/20261105/1519064.shtml"
        )
        self.assertEqual(items[0]["published_at"], "2026-11-05T00:00:00+08:00")

    def test_list_waf_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "verification"):
            collect.parse_page("<html><title>滑动验证</title></html>")

    def test_changed_list_structure_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "list missing"):
            collect.parse_page('<html><input name="pageNumber" max="79"></html>')

    def test_missing_pagination_is_rejected(self):
        raw = list_fixture().replace('<input name="pageNumber" max="79">', "")
        with self.assertRaisesRegex(ValueError, "pagination"):
            collect.parse_page(raw)


class ArticleCleaningTests(unittest.TestCase):
    def test_only_article_is_cleaned_and_returned(self):
        content_html, content_text = collect.extract_article_content(
            article_fixture(), "https://news.bjx.com.cn/html/20261105/1519064.shtml"
        )
        self.assertIn(LONG_TEXT, content_text)
        self.assertIn("<strong>重点内容</strong>", content_html)
        self.assertNotIn("页面导航", content_html)
        self.assertNotIn("分享按钮", content_html)
        self.assertNotIn("站外推荐", content_html)
        self.assertNotIn("script", content_html)
        self.assertNotIn("iframe", content_html)
        self.assertNotIn("form", content_html)
        self.assertNotIn("onclick", content_html)
        self.assertNotIn("javascript:", content_html)
        self.assertIn(
            'href="https://news.bjx.com.cn/html/related.shtml"', content_html
        )
        self.assertIn('src="https://news.bjx.com.cn/images/a.jpg"', content_html)
        self.assertIn('alt="政策图片"', content_html)
        self.assertNotIn("data:image", content_html)
        self.assertIn("危险链接", content_text)

    def test_article_root_text_is_html_escaped(self):
        raw = article_fixture("&lt;script&gt;alert(1)&lt;/script&gt;" + LONG_TEXT)
        content_html, _ = collect.extract_article_content(
            raw, "https://news.bjx.com.cn/a.shtml"
        )
        self.assertIn("&lt;script&gt;", content_html)
        self.assertNotIn("<script>", content_html)

    def test_outer_content_is_not_a_fallback(self):
        raw = '<div id="article_cont"><p>页面其它内容</p></div>'
        with self.assertRaisesRegex(ValueError, "cc-article"):
            collect.extract_article_content(raw, "https://news.bjx.com.cn/a.shtml")

    def test_short_article_is_rejected(self):
        raw = article_fixture("<p>太短</p>")
        with self.assertRaisesRegex(ValueError, "too short"):
            collect.extract_article_content(raw, "https://news.bjx.com.cn/a.shtml")

    def test_article_waf_is_rejected(self):
        raw = article_fixture().replace("<html>", '<html data-x="aliyunWAF">')
        with self.assertRaisesRegex(ValueError, "verification"):
            collect.extract_article_content(raw, "https://news.bjx.com.cn/a.shtml")


class ContentStateTests(unittest.TestCase):
    def test_failure_preserves_old_content(self):
        item = collect.normalise_record({
            "title": "旧文章",
            "url": "https://news.bjx.com.cn/a.shtml",
            "published_at": "2026-11-05T00:00:00+08:00",
            "content_html": "<p>旧正文</p>",
            "content_text": "旧正文",
            "content_fetched_at": "2026-11-01T12:00:00+08:00",
            "content_status": "ok",
        })
        before = copy.deepcopy(item)
        collect.mark_content_failure(item, ValueError("temporary failure"))
        self.assertEqual(item["content_html"], before["content_html"])
        self.assertEqual(item["content_text"], before["content_text"])
        self.assertEqual(item["content_fetched_at"], before["content_fetched_at"])
        self.assertEqual(item["content_status"], "failed")
        self.assertIn("temporary failure", item["content_error"])

    def test_new_record_is_pending(self):
        item = collect.normalise_record({"title": "新文章"})
        self.assertEqual(item["content_status"], "pending")
        self.assertIsNone(item["content_html"])
        self.assertIsNone(item["content_text"])
        self.assertIsNone(item["content_fetched_at"])


class FeedTests(unittest.TestCase):
    def setUp(self):
        self.status = {
            "updated_at": "2026-11-06T12:00:00+08:00",
            "archive_complete": False,
        }
        self.base = {
            "title": "测试政策",
            "url": "https://news.bjx.com.cn/html/20261105/1519064.shtml",
            "published_at": "2026-11-05T00:00:00+08:00",
        }

    def test_content_encoded_and_text_description(self):
        item = {
            **self.base,
            "content_html": "<p>正文<strong>加粗</strong></p>",
            "content_text": LONG_TEXT,
        }
        xml = collect.build_feed([item], self.status)
        root = ET.fromstring(xml)
        encoded = root.find("./channel/item/{http://purl.org/rss/1.0/modules/content/}encoded")
        self.assertIsNotNone(encoded)
        self.assertEqual(encoded.text, "<p>正文<strong>加粗</strong></p>")
        description = root.findtext("./channel/item/description")
        self.assertIn("能源政策正文", description)
        self.assertNotEqual(description, "点击原文")
        self.assertIn(b'xmlns:content="http://purl.org/rss/1.0/modules/content/"', xml)

    def test_pending_item_has_no_content_encoded(self):
        xml = collect.build_feed([collect.normalise_record(self.base)], self.status)
        root = ET.fromstring(xml)
        self.assertIn("正文尚未采集", root.findtext("./channel/item/description"))
        self.assertIsNone(
            root.find("./channel/item/{http://purl.org/rss/1.0/modules/content/}encoded")
        )
        self.assertIn(b'xmlns:content="http://purl.org/rss/1.0/modules/content/"', xml)

    def test_self_url_is_github_pages(self):
        xml = collect.build_feed([], self.status)
        root = ET.fromstring(xml)
        link = root.find("./channel/{http://www.w3.org/2005/Atom}link")
        self.assertEqual(link.get("href"), collect.FEED)
        self.assertEqual(
            link.get("href"), "https://zhengboyuan.github.io/bjx-policy-rss/feed.xml"
        )


if __name__ == "__main__":
    unittest.main()
