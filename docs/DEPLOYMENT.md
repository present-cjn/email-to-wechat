# 云服务器部署与长期运行

本文档用于把 `email-to-wechat` 部署到固定公网 IP 的云服务器，并长期以“自动生成公众号草稿，人工审核后发布”的方式运行。

## 1. 服务器准备

建议使用固定公网 IP 的 Linux 云服务器。微信公众号接口会校验出口 IP，服务器公网 IP 必须加入公众号后台：

```text
设置与开发 -> 基本配置 -> IP白名单
```

如果遇到 `40164 invalid ip ... not in whitelist`，说明当前服务器出口 IP 没有加入白名单。

安装基础环境：

```bash
sudo apt-get update
sudo apt-get install -y git python3 python3-venv
```

建议部署目录：

```bash
sudo mkdir -p /opt/email-to-wechat
sudo chown "$USER":"$USER" /opt/email-to-wechat
```

## 2. 首次部署

拉取代码后进入项目目录：

```bash
cd /opt/email-to-wechat
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -e .
cp .env.example .env
```

编辑 `.env`，至少确认：

- `STATE_DB=.state/email_to_wechat.sqlite`
- `TRANSLATION_ENABLED=true`
- `OPENAI_BASE_URL`
- `OPENAI_API_KEY`
- `OPENAI_MODEL`
- `WECHAT_APP_ID`
- `WECHAT_APP_SECRET`
- `WECHAT_COVER_MEDIA_ID`
- `AI_RSS_URLS` / `MONEY_RSS_URLS`，按需要补充

生产检查：

```bash
bash scripts/check-production.sh
```

这个脚本会运行 `check-config` 和 `check-wechat`，不会创建草稿。

## 3. 发布日前工作流

初版建议先只自动生成本地预览，不自动创建公众号草稿：

```bash
bash scripts/column-dry-run.sh
```

查看本期输出：

```bash
ls -la .runs/column/
cat .runs/column/<issue>/publish_report.txt
```

重点检查：

- `preview.html`：公众号正文预览。
- `publish_report.txt`：是否 fallback、正文长度、候选数量、能否创建草稿。
- `selected_candidates.json`：最终入模候选是否合理。

确认内容可以进入公众号后台后，再创建草稿：

```bash
bash scripts/column-create-draft.sh
```

创建成功后查看：

```bash
cat .runs/column/<issue>/publish_result.json
```

然后到公众号后台草稿箱人工审核、修改、发布。

## 4. 推荐：systemd 用户定时器

如果你希望“输入一个命令后进入自动创建草稿模式”，推荐使用 systemd 用户 timer：

```bash
bash scripts/install-systemd-user-timer.sh
```

安装后会启用：

- `email-to-wechat-column.timer`：每周一/三/五 `08:30` 触发。
- `email-to-wechat-column.service`：执行 `bash scripts/column-create-draft.sh`。

查看自动任务状态：

```bash
bash scripts/systemd-status.sh
```

停止自动模式：

```bash
bash scripts/uninstall-systemd-user-timer.sh
```

云服务器通常希望用户退出 SSH 后 timer 仍继续运行。安装脚本会检查 linger 状态；如果提示未启用，建议执行：

```bash
sudo loginctl enable-linger "$USER"
```

自动任务只创建公众号草稿，不会自动发布文章。如果同一期已经创建过，状态库会让任务跳过，避免重复创建。

## 5. 备选：Cron 定时

建议先只定时 dry-run，把真实创建草稿保留为手动动作。

编辑 crontab：

```bash
crontab -e
```

示例：每周一/三/五早上 07:30 生成本地预览。

```cron
30 7 * * 1,3,5 cd /opt/email-to-wechat && . .venv/bin/activate && bash scripts/column-dry-run.sh
```

连续运行几周稳定后，如果想自动创建草稿，可以再增加一条稍晚的任务：

```cron
30 8 * * 1,3,5 cd /opt/email-to-wechat && . .venv/bin/activate && bash scripts/column-create-draft.sh
```

不建议自动发布公众号文章，最终发布仍应在公众号后台人工确认。

## 6. 状态、日志与备份

生产环境需要长期保留：

- `.env`：生产密钥配置，不提交 Git。
- `.state/email_to_wechat.sqlite`：已处理 issue、已使用 URL、知识卡冷却状态。
- `.runs/column/`：每期本地预览、模型返回、发布报告。
- `logs/`：cron 运行日志。

建议每周备份状态库：

```bash
mkdir -p backups
cp .state/email_to_wechat.sqlite "backups/email_to_wechat.$(date +%F).sqlite"
```

如果误删 `.state/email_to_wechat.sqlite`，系统会忘记哪些来源已经用过，可能造成重复选题或重复创建草稿。

## 7. 后续迭代流程

推荐所有代码修改都在本地完成并提交 Git，再部署到服务器。

服务器更新代码后先验证：

```bash
. .venv/bin/activate
python3 -m unittest
bash scripts/check-production.sh
PYTHONPATH=src python3 -m email_to_wechat run-column --schedule mwf --dry-run --save-run --force
```

确认最新一期 `preview.html` 和 `publish_report.txt` 正常后，再恢复 cron 或手动创建草稿。

上线后优先迭代：

- 更稳定的信息源，尤其是财经 RSS 和 AI 产业新闻。
- 更好的本地审稿入口，例如生成 `.runs/column/index.html`。
- 失败通知，例如邮件、Telegram 或企业微信。
- 内容质量报告，持续淘汰低质量来源。

## 8. 常见问题

`40164 invalid ip`：服务器公网 IP 没加入微信公众号 IP 白名单。

`fallback draft refused`：模型生成失败，真实创建草稿被保护逻辑拦截。查看 `model_response_raw.txt` 和 `publish_report.txt`。

`already published`：该 issue 已经在 `.state` 里记录为已创建草稿。确认要重建时使用 `--reprocess`。

草稿箱没有新草稿：先看 `logs/column-create-draft.log` 和 `.runs/column/<issue>/publish_result.json`。

systemd timer 没有按时运行：先跑 `bash scripts/systemd-status.sh`；如果 SSH 退出后不运行，确认是否执行过 `sudo loginctl enable-linger "$USER"`。
