# 实施状态（v0.4，2026-12-12，Claude Code）

## v0.4 审查增量（2026-12-13，独立修复分支；未合并）

- P0：普通行情请求异常、空结果或缺最新日都计入原有 MAX_STALE 发布门槛；已知历史缺口、停牌等正常排除仍单列。意外计算异常单列 failed，禁止发布，且不会留下部分成功的覆盖记录。
- P1：随机对照配对数不足 30 时不下择时结论；显著负向差异（t ≤ -2）不再误报为无可靠差别。报告有效配对数量。保留原有 B3 规则、执行模型、成本及统计门槛，未进行新策略实验。
- 新增 tests/test_v04_review.py（7 个测试用例，含参数化）；完整测试及手机版冒烟须由本分支 CI 独立验证。当前编辑环境无法直接克隆 GitHub，尚未本地执行 v0.4 完整测试。不得将既有 84 passed 当成本轮结果。
- 仅针对 PR #2 之上的修复，独立分支 codex/review-v04-release-evidence；不改 main 或 journal，不触发正式上线。

### 前瞻记录和研究报告复核（2026-12-13）

- 前瞻日志：以港交所交易日历计算收盘和下一交易日开盘前 30 分钟的截止时间；另预留 5 分钟提交。使用实际写入时钟，超时记 late，不进入信号记录；校验时间戳、候选结构和重复键。新增 8 个回归用例。提交 795f5e8 的 push CI 和 PR CI 均通过（runs 49052438772 / 49052443364）；远端实际接收时间仍待独立审计，日志分支未修改。
- 研究报告：零成本组是独立重跑，可能成交不同交易，删除“均值差就是成本”的错误解释。全池结果显示 READY 审计总数、待执行/跳过/未了结、实际随机对照次数及有效配对；聚类标准误无效时不再一律归因于月份太少。新增 4 个回归用例，最新 CI 待核验。
- 明确剩余研究限制：当前扫描可用性导致历史样本选择偏差；随机对照是探索性全历史随机日，并非 H01 预注册的匹配突破实验；95% 区间为正态近似。上述限制未通过改参数掩盖，未运行任何新假设的真实数据实验。
- 不改变 B3 交易规则、执行、成本或预注册门槛。H07 等 PR #2 合并后才能运行真实历史实验。

### 行情与执行数据防御性复核（2026-12-13）

- 上轮统计/手机版报告提交 02b5025 的 push CI（49052671148）及 PR CI（49052674807）均通过。
- 本轮：无效 OHLC、非有限价格/成交量、负成交量，进场标记 INVALID_ENTRY_BAR；持仓期间标记 INVALID_HELD_BAR 并按原缺失持仓行情规则暂停后续交易。此为事后数据质量审计，不是声称开盘时已知整日高低价。恒指基准必须有有效行情而不只是完整日期；股票出现非交易日记录拒绝处理；短历史清洗后缺最后一天仍记 stale。手机版新增中文解释。新增 11 个参数化/独立回归用例，待本轮 CI。
- 仍待预注册及验证：后复权数据不是历史时点快照；尤其是后来分红、拆股、供股、舍入与基准价格/总收益口径，不能宣称已消除未来数据影响。现行估算 K 线用历史均量/振幅补值，持仓估算日以收盘替代开盘及高低价；实际止损成交时点未知，可能影响研究结果。禁止把这些估算数据当成交证据，拟在后续数据/执行研究中独立对照。未改 B3 参数、估算/复权规则或退出假设，未跑新真实数据实验。

## 完成
- v0.4（路线图第 0、1 步）：方法论入库与核对附注、`RULE_REGISTRY.yaml`（22 条，参数与代码一致由测试保证）、`research/PREREGISTRATION.md`（H01–H09，H07 完整门槛）、`research/TRIALS.csv`；手机版改称“技术条件满足 · 基线规则 B3”；每日前瞻记录 `edge/journal.py` → `journal` 分支。
- v0.2 全部内容（两轮修复、交易日历、缓存元数据、回测审计、共享扫描、行业覆盖、WATCH、失败门槛、本地网页/API、CLI）。
- 第三轮：半日市/抽风日占位 K 线修复（`repair_volume_defects`）、分红复权（`dividend_adjusted_v1`）、排除原因、PENDING 状态、全池研究与随机对照（`edge/research.py`、`research/pooled_backtest.py`）、港交所名称/每手/可卖空（`data/hkex_securities.csv`）。
- 手机版：`build_site.py` → `site/index.html` 单文件（数据内嵌，云盘双击也能开）+ PWA（可加到主屏幕、离线显示上次结果）。
- Codex 审查 PR #1（@04c6373）6 条全部处理（`tests/test_codex_review_pr1.py`，见 ENGINEERING_REVIEW.md“Codex 审查 PR #1”）：缺最新行情超过 2 只就不上线（`MAX_STALE`，按 1,710 天真实缓存定）；短历史不再让随机对照报错；半日市收盘没变的 K 线可能是停牌，不扫描也不在当天平仓（`est_uncertain`）；随机对照按自己的成交价放止损；网页数据里的 `<` 一律写成 `\u003c`；只有 1 个月份时不给 t 值。
- GitHub 流程：`tests.yml`（PR 测试）、`deploy.yml`（合并 main 即测试 + 真实行情生成 + 上线；交易日自动刷新）、`claude.yml`（Claude 审查 Codex 的 PR / @claude / 一键改进）、`AGENTS.md`（Codex 规则）、`docs/AI_WORKFLOW.md`。

## 已验证（真实命令）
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
