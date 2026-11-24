# 北极星电力网政策 RSS

源栏目：<https://news.bjx.com.cn/zc/1/>

**当前状态：每日文章模式，本机已验证，尚未自动更新。** 2026-11-24 使用有界面标准浏览器读取第一页 64 篇，筛选出当天文章 24 篇。普通 HTTP 和无头浏览器仍可能被源站验证页阻挡，定时任务继续暂停。

订阅地址：<https://raw.githubusercontent.com/zhengboyuan/bjx-policy-rss/main/public/feed.xml>

非官方订阅生成器，仅收集当天文章的标题、发布日期和原文链接，不保留完整历史。每次运行会替换上一日条目，RSS 阅读器是否保留旧条目取决于阅读器。

程序只访问栏目第一页。如果存在后续分页且第一页最旧文章仍是当天，程序会停止并保留上一版数据，避免漏掉第二页中的当天文章。发布日期保留原日期，不伪造新日期。

抓取使用普通 HTTP 或标准 Playwright 浏览器；不处理滑动验证，不保存浏览器凭据。遇到访问验证、结构变化或网络错误即失败，保留上一版正式数据。

```sh
pip install -r requirements.txt
python -m playwright install --with-deps chromium
python collect.py
python collect.py --headed  # 无头模式被拦截时，使用有界面的标准浏览器
python -m unittest discover -s tests -v
```

可手动运行 GitHub Actions：`collect` 尝试采集后发布，`publish` 仅部署已核实的数据。恢复可靠访问后再启用定时采集。正文请访问原文。
