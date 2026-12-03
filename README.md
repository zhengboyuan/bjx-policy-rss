# 北极星电力网政策 RSS

源栏目：<https://news.bjx.com.cn/zc/1/>

订阅地址：<https://zhengboyuan.github.io/bjx-policy-rss/feed.xml>

非官方订阅生成器。采集代码保存标题、发布日期、原文链接及经过安全清洗的正文。首次运行或 `archive_complete=false` 时遍历当前全部公开分页；归档完整后采用增量扫描，连续两页均为已知文章时停止。公开分页覆盖范围不等于网站创办以来的全部文章。

## 本机采集

北极星页面经常出现阿里云 WAF 滑动验证，**本机负责采集，GitHub 只负责发布已核实的文件**。GitHub Actions 不提供定时采集，也不保证能访问源站。

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PLAYWRIGHT_BROWSERS_PATH=.state/ms-playwright .venv/bin/python -m playwright install chromium
.venv/bin/python collect.py
.venv/bin/python collect.py --full                         # 强制重新扫描全部分页
.venv/bin/python collect.py --content-limit 100            # 默认值，逐次补齐正文
.venv/bin/python collect.py --all-content                  # 明确取消单次正文数量限制
.venv/bin/python collect.py --request-interval 2           # 请求间隔秒数，最低 1 秒
PLAYWRIGHT_BROWSERS_PATH=.state/ms-playwright .venv/bin/python collect.py --headed --verify-timeout 120  # 显示浏览器，手动完成滑动验证
```

程序优先使用 HTTP；遇到验证页或结构解析失败才切换到 Playwright。切换后，列表分页和文章共用同一 browser context。`--headed` 模式下如需验证，请在打开的窗口中手动完成滑块；程序只等待目标列表或正文出现，不自动绕过验证，也不读取第三方浏览器凭据。默认使用 headless。

每次默认最多抓取 100 条缺失正文；重复运行会逐步补齐。已有正文不会重复抓取，正文失败会记录错误并在后续运行重试，旧正文不会因失败被删除。请求间隔默认 2 秒。列表出现验证、结构变化、重复分页或网络错误时，本次不会覆盖归档和 RSS。

正文只提取 `#article_cont .cc-article`，不包含页面导航、相关推荐或分享区域。RSS 的 `description` 是纯文本摘要；已采集正文同时写入 `content:encoded`，未采集条目明确标注“正文尚未采集”。

## 测试与发布

无需 Playwright 即可运行纯函数测试：

```sh
python -m unittest discover -s tests -v
```

本机采集并核实 `data/notices.json`、`public/feed.xml`、`public/status.json` 后，将这些文件更新到 GitHub 仓库，推送到main分支时自动运行 **Publish verified policy RSS** workflow，也可手动运行。该 workflow 仅把 `public/` 部署到 GitHub Pages，不运行采集，不自动提交或推送。

本机EnergyKB定时任务每30分钟读取政策第一页前50条，合并到现有归档，不删除历史或已有正文。归档是否完整仍按实际扫描结果标注；定时读取当前页不等于补齐全部历史分页。脚本与运行日志位于本机EnergyKB运行目录。GitHub仅发布已经在本机生成并提交的文件。

`status.json` 如实记录归档完整性、正文成功/待抓/失败数量及 `automatic_updates`（定时列表采集为true，手动采集本身不代表已启用定时任务）。发布日期保留原日期；RSS 阅读器是否加载全部历史取决于阅读器。版权归原作者。
