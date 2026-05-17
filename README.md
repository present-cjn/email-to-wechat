# email-to-wechat

把订阅邮件和科技资讯候选源转换成微信公众号草稿。当前主线是栏目化简报 **「AI、金钱与碳基生物」**：按周一/三/五聚合 Hacker News、arXiv、GitHub 公开源，并用 TLDR 邮件作为补充，生成固定三栏中文公众号草稿。

## 当前 Git 说明

这个工作区自带了一个不可写的空 `.git` 占位目录，普通 `git init` 无法使用。项目历史暂时保存在 `.repo/git`，使用下面的辅助脚本运行 Git：

```bash
./scripts/git.sh status
./scripts/git.sh log --oneline
```

## 快速开始

```bash
cp .env.example .env
python3 -m email_to_wechat --help
python3 -m unittest
```

开发时可以不安装包，直接设置：

```bash
PYTHONPATH=src python3 -m email_to_wechat run --dry-run --limit 1
```

## 主要命令

```bash
PYTHONPATH=src python3 -m email_to_wechat run --dry-run
PYTHONPATH=src python3 -m email_to_wechat run-column --schedule mwf --dry-run
PYTHONPATH=src python3 -m email_to_wechat run --dry-run --yesterday --limit 100 --max-drafts 1 --ignore-state
PYTHONPATH=src python3 -m email_to_wechat render-sample samples/tldr.eml
PYTHONPATH=src python3 -m email_to_wechat check-config
PYTHONPATH=src python3 -m email_to_wechat check-wechat
```

`--dry-run` 会输出本地渲染结果，不调用微信公众号接口。`run-column` 的 dry-run 摘要会显示 `generated_by=model` 或 `generated_by=fallback`，如果是 fallback，说明模型生成失败或未启用，只能作为待改写草稿。调试信息源和模型输出时建议加 `--save-run`，它会把候选素材、市场快照、知识卡、模型请求、模型原始返回、本地 HTML 预览和发布前报告保存到 `.runs/column/<issue>/`。

云服务器长期运行、systemd 自动创建草稿和 cron 备选方案见 [部署文档](docs/DEPLOYMENT.md)。

真实创建草稿：

```bash
PYTHONPATH=src python3 -m email_to_wechat run --limit 5
```

真实运行默认最多创建 1 篇草稿，避免邮箱里有很多匹配邮件时批量创建。批量创建时显式指定：

```bash
PYTHONPATH=src python3 -m email_to_wechat run --limit 20 --max-drafts 5
```

新的栏目主线建议使用 `run-column`。默认 `--schedule mwf` 只在周一、周三、周五运行：

```bash
PYTHONPATH=src python3 -m email_to_wechat run-column --schedule mwf --dry-run --save-run
```

本地审核时重点看：

- `.runs/column/<issue>/preview.html`：公众号正文预览。
- `.runs/column/<issue>/publish_report.txt`：发布前摘要，包含是否 fallback、正文长度、候选来源数量、是否满足创建草稿条件。
- `.runs/column/<issue>/raw_candidates.json` 和 `selected_candidates.json`：原始候选与最终入模候选。

真实创建草稿：

```bash
PYTHONPATH=src python3 -m email_to_wechat run-column --schedule mwf
```

如果真实创建草稿时也加 `--save-run`，成功后会额外写入 `.runs/column/<issue>/publish_result.json`，里面包含公众号草稿 `media_id`。

真实创建草稿时，如果模型生成失败并退回 fallback，默认会拒绝创建公众号草稿。确实要创建 fallback 调试草稿时，必须显式加：

```bash
PYTHONPATH=src python3 -m email_to_wechat run-column --schedule mwf --allow-fallback-draft
```

周一会抓取上周五到周日，周三抓取周一到周二，周五抓取周三到周四。非发布日会直接跳过；测试时可以指定窗口：

```bash
PYTHONPATH=src python3 -m email_to_wechat run-column --from 2026-05-15 --to 2026-05-18 --issue 2026-05-18 --dry-run --save-run
```

如果某期已经创建过草稿，默认不会重复创建；确认要重建时使用：

```bash
PYTHONPATH=src python3 -m email_to_wechat run-column --from 2026-05-15 --to 2026-05-18 --issue 2026-05-18 --reprocess
```

旧邮件路径仍然保留。它按本地时区读取昨天邮件，不依赖未读状态。默认 `column` 模式会从单封 TLDR 邮件生成 **「AI、金钱与碳基生物」**：

```bash
PYTHONPATH=src python3 -m email_to_wechat run --yesterday --limit 100
```

测试旧邮件的新翻译/新排版时，使用 dry-run 的 `--ignore-state`，它不会创建草稿：

```bash
PYTHONPATH=src python3 -m email_to_wechat run --dry-run --yesterday --limit 100 --max-drafts 1 --ignore-state
```

确认效果后，如果需要用已处理过的邮件重新创建 1 篇测试草稿，显式使用 `--reprocess`：

```bash
PYTHONPATH=src python3 -m email_to_wechat run --yesterday --limit 100 --max-drafts 1 --reprocess
```

如果需要回退到旧的“翻译 newsletter”路径，显式使用：

```bash
PYTHONPATH=src python3 -m email_to_wechat run --mode article --yesterday --limit 100
```

如果需要使用较中性的科技简报风格，而不是固定三栏栏目，显式使用：

```bash
PYTHONPATH=src python3 -m email_to_wechat run --mode briefing --yesterday --limit 100
```

首次建议先用 `render-sample` 和 `run --dry-run` 验证排版与规则，再关闭 dry-run。

创建公众号草稿前，建议先检查公众号接口和封面素材：

```bash
PYTHONPATH=src python3 -m email_to_wechat check-wechat
```

这个命令会获取公众号 access token，并用 `WECHAT_COVER_MEDIA_ID` 检查封面素材是否可访问，但不会创建草稿。如果只想确认 AppID/Secret 是否可用，可以先跳过封面检查：

```bash
PYTHONPATH=src python3 -m email_to_wechat check-wechat --skip-cover-check
```

## 配置

复制 `.env.example` 到 `.env` 后填写：

- `IMAP_*`：邮箱 IMAP 配置。
- `MAIL_RULE_*`：邮件筛选规则，默认适配 tldr。
- `TRANSLATION_*` 和 `OPENAI_*`：OpenAI 兼容翻译接口。
- `WECHAT_*`：微信公众号 AppID、Secret、封面素材等。

翻译默认是关闭的。需要中文草稿时确认：

```bash
TRANSLATION_ENABLED=true
TRANSLATION_TARGET_LANGUAGE=zh-CN
OPENAI_BASE_URL=https://你的-openai-兼容服务/v1
OPENAI_API_KEY=你的key
OPENAI_MODEL=你的模型
```

正文排版由程序生成微信公众号 HTML，不让模型直接输出 HTML 或 Markdown。`run-column` 会先把多来源条目统一成候选池，过滤广告/促销/课程/webinar 等弱价值内容，再生成读者不用点英文链接也能看懂的三栏中文草稿。公众号正文会在卡片底部展示来源，并在本地预览和草稿 HTML 中保留来源链接。

默认信息源会偏向“AI 动向 + 金钱/市场 + 经典知识”：HN AI 热点、arXiv AI 论文、GitHub AI/devtool 项目、CoinGecko 加密市场、Stooq 市场快照、内置知识卡。可用 `AI_RSS_URLS` 和 `MONEY_RSS_URLS` 追加你信任的新闻/RSS 源。

金钱板块会把 `MONEY_RSS_URLS` 的条目按宏观、市场、公司资本和 Web3 自动打标签。推荐优先配置你信任的宏观/金融新闻源，例如央行与经济数据、市场新闻、公司融资/IPO/并购/财报、Web3 监管和稳定币等 RSS；普通 AI 工具和 GitHub 项目不会仅因为“看起来和商业有关”就优先进入金钱板块。市场温度计默认覆盖 `qqq.us,spy.us,smh.us,gld.us,uso.us,ashr.us,kweb.us,uup.us` 和 `bitcoin,ethereum`，可用 `MARKET_SYMBOLS`、`COINGECKO_IDS` 调整。

建议先用下面几类来源稳定金钱板块：

- `Seeking Alpha Wall Street Breakfast`：适合做每日市场早报和美股大盘背景。Seeking Alpha 的 feeds 页面列出了 Wall Street Breakfast、All News、IPO Analysis、ETFs 等 RSS。
- `Investing.com RSS`：适合补充市场新闻、经济指标、商品、外汇、债券和加密新闻。它的 RSS 页面按 News、Analysis & Opinion、Central Banks 等分类提供 feed。
- `Axios Markets`：更像有编辑判断的每日市场 newsletter，适合通过邮箱订阅后观察是否值得做专门 parser。
- `Finimize Daily Brief`：工作日短版投资早报，语言更口语，适合通过邮箱订阅后作为“金钱”板块的参考输入。

可以先把 RSS 放进 `MONEY_RSS_URLS` 本地试跑；邮箱日报建议先订阅到同一个收件箱，等连续几期质量稳定后，再为它们新增 newsletter parser，避免一开始就为低质量来源写定制逻辑。

重复控制按内容类型区分：文章、论文和仓库默认跨期去重；知识卡有冷却期，避免连续重复；市场快照不参与普通去重，可以每期作为背景数据出现。金钱板块的 prompt 会优先使用新闻事实，市场价格只作为辅助数据，不让模型凭涨跌自行归因。

## 扩展

新增公开信息源时，优先新增一个 source adapter，让它输出统一的 `SourceCandidate`；新增邮件订阅源时，优先新增 parser，并在 parser registry 中注册。

## 开发验证

```bash
PYTHONPATH=src python3 -m unittest
PYTHONPATH=src python3 -m compileall -q src tests
```

当前模块边界：

- `mail.py`：IMAP 和 MIME 邮件解析。
- `rules.py`：邮件筛选规则。
- `parser.py` / `cleaner.py`：订阅源解析和清洗。
- `translator.py`：OpenAI 兼容翻译。
- `renderer.py`：微信公众号 HTML 排版。
- `sources.py` / `aggregator.py`：公开信息源抓取、去重、打分和筛选。
- `wechat.py`：微信公众号草稿箱接口。
- `pipeline.py`：端到端编排。
