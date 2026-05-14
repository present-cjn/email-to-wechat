# email-to-wechat

把订阅邮件转换成微信公众号草稿。第一版重点支持 tldr 邮件：IMAP 拉取邮件、按规则匹配、清洗无用内容、可选翻译、生成公众号排版 HTML，并调用公众号草稿箱接口创建草稿。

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
PYTHONPATH=src python3 -m email_to_wechat render-sample samples/tldr.eml
PYTHONPATH=src python3 -m email_to_wechat check-config
```

`--dry-run` 会输出本地渲染结果，不调用微信公众号接口。

## 配置

复制 `.env.example` 到 `.env` 后填写：

- `IMAP_*`：邮箱 IMAP 配置。
- `MAIL_RULE_*`：邮件筛选规则，默认适配 tldr。
- `TRANSLATION_*` 和 `OPENAI_*`：OpenAI 兼容翻译接口。
- `WECHAT_*`：微信公众号 AppID、Secret、封面素材等。

## 扩展

新增其他订阅源时，优先新增一个 parser，并在 parser registry 中注册；筛选规则和发布器不需要改动。
