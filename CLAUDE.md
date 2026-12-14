# Claude Code 接手 — v0.3 当前入口（2026-12-12 更新）
**先读** `AGENTS.md`（所有 AI 共用规则）→ `docs/AI_WORKFLOW.md`（Claude↔Codex 互审、用户只按 Merge、合并即上线）→ `ENGINEERING_REVIEW.md` 第三轮 → `IMPLEMENTATION_STATUS.md`。

## PR #1 Codex 审查（2026-12-12）
Codex 在 @04c6373 提 2 个 P0 + 4 个 P1，Claude 全部修复并补 24 个测试（67 passed），其中“任一只缺最新行情就不上线”改为“超过 2 只才不上线”，证据见 ENGINEERING_REVIEW.md。随机对照修正后已重算全池回测。

## v0.3 已完成（第三轮，Claude Code）
- 真实 Yahoo 行情首次验收：92/95 覆盖；电脑版真实 HTTP 验收通过。
- 修复：半日市占位 K 线定时炸弹（2026-12-24 起会全部排除）、分红复权、排除原因、PENDING、港交所名称/每手/可卖空。43 tests。
- 全池回测 + 随机对照：现行规则**无择时优势、扣成本后每笔约 −0.27R（t −3.6）**。手机版首屏照实显示。
- 手机版 `build_site.py` → `site/index.html`（PWA 单文件）；GitHub Actions：`tests.yml` / `deploy.yml` / `claude.yml`。

## 下一步（需要用户决定的先问）
1. ✅ 2026-12-12 用户同意后已建公开仓库 `lokliaoau-bot/hsi-edge`、开 Pages（GitHub Actions），第一个 PR #1（Claude 作者，待 Codex 审查、用户 Merge）。手机网址 https://lokliaoau-bot.github.io/hsi-edge/ 。用户还需一次性授权 Codex 和 Claude（见 docs/AI_WORKFLOW.md）。
2. 策略改进必须先开 Issue：写下假设、改哪条规则、通过门槛（例如全池比随机进场 t ≥ 2 且扣成本后均值 > 0），**再**跑 `research/pooled_backtest.py`。不要看完结果再挑参数。
3. 2028 年起的半日市靠 exchange_calendars 推算，每年底检查 `half_days()` 是否含下一年的日期。

---
以下为 v0.2（ChatGPT）原入口，保留作历史：

## v0.2 入口（历史）
先阅读 README.md、ENGINEERING_REVIEW.md、STRATEGY.md、IMPLEMENTATION_STATUS.md，再读历史文件。历史 CLAUDE_v01_history.md 中已完成事项不要重复执行；现行文档优先。

用户目标：J Law-inspired 港股 HSI 多空研究软件，95只股票池快照，日线/周线，5/10/20日；中文，可解释、不自动下单。以正式软件工程流程持续迭代，不能从零重写。

## 立即验收
1. 安装 requirements-core.txt，`python -m pytest -q`（25项基线）；运行 `python scan_cli.py --mode demo --out scan.csv`，核对95/95及质量JSON。
2. `python webapp.py`，实际浏览器访问 localhost；扫描、筛选、个股图、回测、导出、参数变更及失败状态验证。当前仅进程内 API/DOM 测试通过，真实 HTTP 尚未验收。保留 Streamlit 可选入口。
3. 安装 yfinance 后仅测试 ^HSI、0700、9988、3690、0981，小范围检查数据日期、缓存元数据与来源授权。真实数据缺失要显示失败，禁止回退模拟行情。核对官方最新名单和日历。记录实际结果，不能伪造。

## 后续迭代 backlog
P0：历史 point-in-time 成分股、退市/公司行动（分红、供股、拆股）及交易时点口径；校验XHKG临时休市、数据完整性与全历史版本；真实行情 adapter；调整缓存同日更新/审计、备份迁移；明确未解决交易的估值和持仓恢复流程；实际CFD费用、外汇、合约乘数、手数、空头资格、保证金。完成之前不要显示真实组合表现。
P1：认知/主题引擎；HKEXnews或授权数据，保存发布和首次可见时间，盘后事件不回填，未知明确标记。行业历史成员、剔除自身的同业RS；META更精细的状态机、失效日志及确认后pivot。对照公开资料，不把研究假设当官方规则。完善新网页的仓位工具（旧Streamlit已有）、成交量/多均线/证据图层、公司名称和股票搜索。
P2：样本外 walk-forward、时间隔离、固定参数、消融与成本敏感性；组合并发、行业风险、最大回撤、置信区间。保留样本规模及拒绝/未解决交易，禁止收益过拟合。
P3：个人研究报告、交易日志、提醒、券商成本管理；安全和可维护性（依赖锁定、CI、结构化日志、备份），仅本地部署，若将来联网需身份验证及安全设计。

## 工程规则
每轮 PM 需求/验收→架构与量化审查→开发→QA新增测试→复核→发布记录；每次代码改动记录真实测试命令和结果，更新 IMPLEMENTATION_STATUS.md。禁止未来函数、幸存者偏差、虚假新闻、伪造收益；不自动下单。历史资料仅供参考。数据源权利和用户凭证保护优先。版本 v0.2 为离线研究版，不是实盘可用产品。
