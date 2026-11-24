import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import collect


VALID_PAGE = '''
<html><body>
<div class="cc-list-content"><ul>
  <li><a href="/html/20261124/1521422.shtml">  广东：推进\n  西北、西南送电  </a><span>2026-11-24</span></li>
</ul></div>
<input name="pageNumber" max="79">
</body></html>
'''
NOW = datetime.fromisoformat('2026-11-24T12:00:00+08:00')


def make_item(number, date='2026-11-24'):
    return {
        'title': f'政策 {number}',
        'url': f'https://news.bjx.com.cn/html/20261124/{number}.shtml',
        'published_at': f'{date}T00:00:00+08:00',
    }


class FakeFetcher:
    def __init__(self, items, maximum=79):
        self.items = items
        self.maximum = maximum
        self.reads = []

    def read(self, number):
        self.reads.append(number)
        return self.items, self.maximum


class ParsePageTests(unittest.TestCase):
    def test_parse_public_page(self):
        items, maximum = collect.parse_page(VALID_PAGE)
        self.assertEqual(maximum, 79)
        self.assertEqual(items, [{
            'title': '广东：推进 西北、西南送电',
            'url': 'https://news.bjx.com.cn/html/20261124/1521422.shtml',
            'published_at': '2026-11-24T00:00:00+08:00',
        }])

    def test_reject_challenge_page(self):
        with self.assertRaisesRegex(ValueError, 'possible access verification'):
            collect.parse_page('<html><title>访问验证</title></html>')

    def test_reject_external_article_link(self):
        raw = VALID_PAGE.replace('/html/20261124/1521422.shtml', 'https://example.com/article')
        with self.assertRaisesRegex(ValueError, 'Unexpected article link'):
            collect.parse_page(raw)


class DailyCollectionTests(unittest.TestCase):
    def test_only_reads_first_page_and_filters_today(self):
        fetcher = FakeFetcher([make_item(1), make_item(2, '2026-11-23')])
        items, status = collect.collect_daily(fetcher, now=NOW)
        self.assertEqual(fetcher.reads, [1])
        self.assertEqual(items, [make_item(1)])
        self.assertEqual(status['target_date'], '2026-11-24')
        self.assertEqual(status['article_count'], 1)
        self.assertEqual(status['fetched_unique_count'], 2)

    def test_allows_empty_daily_feed(self):
        fetcher = FakeFetcher([make_item(1, '2026-11-23')])
        items, status = collect.collect_daily(fetcher, now=NOW)
        self.assertEqual(items, [])
        self.assertEqual(status['article_count'], 0)

    def test_rejects_possible_continuation_to_second_page(self):
        fetcher = FakeFetcher([make_item(1), make_item(2)])
        with self.assertRaisesRegex(ValueError, 'refusing incomplete publication'):
            collect.collect_daily(fetcher, now=NOW)

    def test_allows_all_today_when_source_has_only_one_page(self):
        fetcher = FakeFetcher([make_item(1), make_item(2)], maximum=1)
        items, _ = collect.collect_daily(fetcher, now=NOW)
        self.assertEqual(len(items), 2)


class PublishTests(unittest.TestCase):
    def test_publish_writes_valid_daily_rss(self):
        with tempfile.TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            status = {
                'updated_at': '2026-11-24T12:00:00+08:00',
                'target_date': '2026-11-24',
                'article_count': 1,
            }
            item = make_item(1)
            item['title'] = '政策 A & B <测试>'
            with patch.object(collect, 'ROOT', root):
                collect.publish([item], status)

            feed = ET.parse(root / 'public/feed.xml')
            self.assertEqual(feed.findtext('./channel/title'), '北极星电力网｜政策（每日文章）')
            self.assertEqual(len(feed.findall('./channel/item')), 1)
            self.assertEqual(feed.findtext('./channel/item/title'), '政策 A & B <测试>')
            archived = json.loads((root / 'data/notices.json').read_text())
            self.assertEqual(archived, [item])


if __name__ == '__main__':
    unittest.main()
