# 实施状态（v0.3，2026-12-12，Claude Code 第三轮）

## 完成
- v0.2 全部内容（两轮修复、交易日历、缓存元数据、回测审计、共享扫描、行业覆盖、WATCH、失败门槛、本地网页/API、CLI）。
- 第三轮：半日市/抽风日占位 K 线修复（`repair_volume_defects`）、分红复权（`dividend_adjusted_v1`）、排除原因、PENDING 状态、全池研究与随机对照（`edge/research.py`、`research/pooled_backtest.py`）、港交所名称/每手/可卖空（`data/hkex_securities.csv`）。
- 手机版：`build_site.py` → `site/index.html` 单文件（数据内嵌，云盘双击也能开）+ PWA（可加到主屏幕、离线显示上次结果）。
- GitHub 流程：`tests.yml`（PR 测试）、`deploy.yml`（合并 main 即测试 + 真实行情生成 + 上线；交易日自动刷新）、`claude.yml`（Claude 审查 Codex 的 PR / @claude / 一键改进）、`AGENTS.md`（Codex 规则）、`docs/AI_WORKFLOW.md`。

## 已验证（真实命令）
- `python -m pytest -q` → 40 passed（原 25 + 第三轮 15）。
- `python scan_cli.py --mode demo` → 95/95；`--mode live --refresh` → 92/95（3 只 Yahoo 漏数据，原因写明）。
- `python research/pooled_backtest.py --mode live` → 见 ENGINEERING_REVIEW.md 第三轮表格。
- `python webapp.py` 真实 HTTP 浏览器验收通过。
- `python build_site.py --mode demo` / `--mode live` 生成成功，手机尺寸浏览器检查见 ENGINEERING_REVIEW.md。

## 未验证
- GitHub Actions 实际运行、Pages 上线、Codex/Claude 自动审查（需要仓库和用户一次性授权）。
- Streamlit 旧入口（未安装）；pandas 3（requirements 仍锁 <3）。

## 未完成（按 CLAUDE.md backlog）
历史 point-in-time 成分股、供股/拆股的完整事件处理、新闻/主题、券商真实成本与借券、组合层回测、walk-forward。
**策略本身：全池回测无择时优势、扣成本后亏钱——改策略前先开 Issue，写下假设和通过门槛再看数据。**

发布等级：手机只读研究版。实盘 gate 不通过。
