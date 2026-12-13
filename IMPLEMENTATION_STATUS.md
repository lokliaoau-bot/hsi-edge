# 实施状态（v0.4 + 第 2 步代码，2026-12-13，Claude Code）

## 完成
- 第 2 步 H07 趋势离场（**只有代码，还没跑真实数据**）：`simulate(exit_rule='ma10'|'ma20')`（收盘反向穿过均线次日开盘离场，默认仍是 `fixed`）；`edge/h07.py`（四组离场、配对比较、两级门槛、选变体）；`research/h07_exits.py`（预注册没合并到 main 就拒跑；开发期截到 2023-12-31、清除 60 天窗口跨界的信号；检验期只能在开发期通过后跑一次；合成数据不写 TRIALS.csv）；`tests.yml` 的 `h07` job 在 GitHub 上用真实行情跑开发期（Claude 云端连不上 Yahoo）。预注册补了“H07 数据隔离与口径补充”（回应 Codex 对 PR #2 的疑问）。
- Codex 第二轮审查 PR #1（@32f5329）2 条已修：下载失败（超时、限流）和缺最新行情一起计入上线门槛；能配对的随机对照不足 30 笔时不说“好于随机”。
- v0.4（路线图第 0、1 步）：方法论入库与核对附注、`RULE_REGISTRY.yaml`（22 条，参数与代码一致由测试保证）、`research/PREREGISTRATION.md`（H01–H09，H07 完整门槛）、`research/TRIALS.csv`；手机版改称“技术条件满足 · 基线规则 B3”；每日前瞻记录 `edge/journal.py` → `journal` 分支。
- v0.2 全部内容（两轮修复、交易日历、缓存元数据、回测审计、共享扫描、行业覆盖、WATCH、失败门槛、本地网页/API、CLI）。
- 第三轮：半日市/抽风日占位 K 线修复（`repair_volume_defects`）、分红复权（`dividend_adjusted_v1`）、排除原因、PENDING 状态、全池研究与随机对照（`edge/research.py`、`research/pooled_backtest.py`）、港交所名称/每手/可卖空（`data/hkex_securities.csv`）。
- 手机版：`build_site.py` → `site/index.html` 单文件（数据内嵌，云盘双击也能开）+ PWA（可加到主屏幕、离线显示上次结果）。
- Codex 审查 PR #1（@04c6373）6 条全部处理（`tests/test_codex_review_pr1.py`，见 ENGINEERING_REVIEW.md“Codex 审查 PR #1”）：缺最新行情超过 2 只就不上线（`MAX_STALE`，按 1,710 天真实缓存定）；短历史不再让随机对照报错；半日市收盘没变的 K 线可能是停牌，不扫描也不在当天平仓（`est_uncertain`）；随机对照按自己的成交价放止损；网页数据里的 `<` 一律写成 `\u003c`；只有 1 个月份时不给 t 值。
- GitHub 流程：`tests.yml`（PR 测试）、`deploy.yml`（合并 main 即测试 + 真实行情生成 + 上线；交易日自动刷新）、`claude.yml`（Claude 审查 Codex 的 PR / @claude / 一键改进）、`AGENTS.md`（Codex 规则）、`docs/AI_WORKFLOW.md`。

## 已验证（真实命令）
- 2026-12-13：`python -m pytest -q` → 110 passed（PR #2 的 84 + Codex 第二轮 2 + H07 24）。反向检查：拿掉清除跨界信号 → `test_purge_line_is_the_60th_session_after_entry` 失败；同时拿掉价格截止 → 3 个隔离测试失败（含 Codex 的反例：改 2024-01-02 最高价不能改变开发期结果）；用旧 `backtest.py` → 10 个离场测试失败。`python research/h07_exits.py --mode demo --period test --dev-result x` 冒烟通过（合成数据 2024 年起，开发期 0 笔属正常）。真实数据：云端连不上 Yahoo（代理 403），**未运行**，也不应在预注册合并前运行。
- `python -m pytest -q` → 84 passed（原 25 + 第三轮 15 + 手机版 6 + Codex 审查 PR #1 24 + 前瞻记录 7 + 规则登记册 7）。登记册测试另做了“改错一个数会不会被抓到”的反向检查；Codex 审查的每条修复也做了反向检查（拿掉修复，对应测试会失败）。
- `python build_site.py --mode demo --reps 2` → 95/95，不生成前瞻记录输入；手机尺寸检查说明页、个股页（人为注入一只“技术条件满足”的股票看参考计划）和前瞻记录文字，无 null/undefined、无“可进场”。
- 内置浏览器：数据里含 `<!-- … --> </script><b>` 的手机页能正常读出数据，原样显示为文字，不会变成 HTML。
- 前瞻记录的 GitHub 步骤尚未在云端实际运行（要等 PR 合并后的第一次上线）。
- 以下为 v0.3 记录：
- 依赖锁定：`requirements-lock.txt` = 本机验证通过的精确版本（Python 3.13.14），CI 和每日上线都装它。已知：pandas 2.3.3 + NumPy 2.5 会报 `generic unit` DeprecationWarning（来自 pandas 内部，不是本项目代码），锁定版本后不会变成报错；升级 pandas/NumPy 要单独开 PR 验证。
- `python scan_cli.py --mode demo` → 95/95；`--mode live --refresh` → 92/95（3 只 Yahoo 漏数据，原因写明）。
- `python research/pooled_backtest.py --mode live` → 见 ENGINEERING_REVIEW.md 第三轮表格。
- `python webapp.py` 真实 HTTP 浏览器验收通过。
- `python build_site.py --mode demo` / `--mode live` 生成成功（live 1.86 MB，gzip 约 320 KB）；375×812 手机尺寸检查雷达/个股 `#stock-0700`/回测页，无 null/undefined 文字。

## 未验证
- 仓库 `lokliaoau-bot/hsi-edge`（公开）与 Pages 已于 2026-12-12 建好；PR #1 的 CI 结果见 PR 页面。Pages 首次上线（要先 Merge）、云端能否下载 Yahoo、Codex/Claude 自动审查（需用户一次性授权）尚未验证。
- Streamlit 旧入口（未安装）；pandas 3（requirements 仍锁 <3）。

## 未完成（按 CLAUDE.md backlog）
历史 point-in-time 成分股、供股/拆股的完整事件处理、新闻/主题、券商真实成本与借券、组合层回测、walk-forward。
**策略本身：全池回测无择时优势、扣成本后亏钱——改策略前先开 Issue，写下假设和通过门槛再看数据。**

发布等级：手机只读研究版。实盘 gate 不通过。
