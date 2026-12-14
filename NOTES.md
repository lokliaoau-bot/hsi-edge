# HSI Edge 自动续做 — 交接笔记（每次自动运行开始时读、结束时更新）

## 当前状态（2026-12-14 05:00 UTC，交互会话写入）
- main = f570b7d。已合并：PR #1（2df9a2d）、#2（e5351db）、#13（84557fd）、#16（1c648ad，另一个会话移植的 ChatGPT v1.2 加固包：输入校验、现金仓位、台账核对、H07 锁加强；STRATEGY_VERSION → B3-v0.2-r4）、#15（f570b7d）。**没有开放的 PR。**
- main 自检（本会话）：`python -m pytest -q` → 385 passed；`python build_site.py --mode demo --reps 2` → 95/95；H07 冒烟（demo test）通过；`h07_rules()` 保留；CODE_FILES 已扩到 requirements-lock.txt、RULE_REGISTRY.yaml、edge/__init__.py。
- 手机版每次合并都自动上线成功（92/95，数据 2026-12-11）。journal 第一行 late（正常）。
- **H07 开发期尚未运行**：等用户决定（自己在 Actions 点“研究实验（真实行情）”→ dev，或让 Claude 代为启动）。运行后读 research-ledger 的结果，开 PR 同步 research/results/ 和 research/TRIALS.csv，用大白话写结论。
- **S01（第 4 步）**：预注册已在 main。按约定由 Codex 从 main 开 codex/ 分支实现，Claude 审查。**注意顺序**：H07 代码哈希（CODE_FILES）包含 edge/strategy.py、edge/backtest.py、edge/research.py、edge/data.py、RULE_REGISTRY.yaml、requirements-lock.txt 等；S01 实现或依赖升级只要改到其中任一文件，H07 开发期结果就无法解锁检验期。所以 H07 开发期 →（通过的话）检验期要在这类 PR 合并之前跑完，或先和用户确认。
- 第 3 步券商成本：**用户 2026-12-14 回答：用 CMC Markets 和 Capital.com 交易港股（都是 CFD）**。下一步先查两家港股 CFD 的佣金/点差、隔夜融资、做空借券和保证金条款（以官网当期费率表为准，记录日期），再开只改 PREREGISTRATION.md 的成本情景 PR。

## 路线图（用户 2026-12-12 同意；每步一个 PR）
- 第 0、1 步：PR #2（方法论入库、规则登记册、预注册、手机版改说法、每日前瞻记录）。
- 第 2 步 H07 趋势离场：**必须等 PR #2 合并进 main**（预注册在 main 上才算数），然后严格按 research/PREREGISTRATION.md 的 H07 规格跑：先开发期，通过才跑一次锁定检验期；每次运行记 research/TRIALS.csv。
- 第 3 步：历史成分股（恒指季检公告重建）、未了结交易不阻断、基准改总收益、券商实际成本（**等用户回答用哪家券商/CFD**，见 给用户的问题.md）。先开只改 PREREGISTRATION.md 的 PR，合并后再实现。
- 第 4 步：重写形态识别（S01 状态机），一次加一个因素做消融。先预注册。
- 第 5 步：独立做空、事件和题材证据、组合层模拟。先预注册。

## 已处理的审查评论（id，避免重复处理）
- PR #1：7650572156（Codex，需修改 @04c6373）→ 已处理 @32f5329
- PR #1：7651456256（Codex，需修改 @32f5329）→ 已处理 @1816fa1，回复 7666622709
- PR #12：Claude 审查 7666809546（需修改：冲突）→ Codex 自行合并后用户已合并
- PR #14：Claude 审查 7670171197（需修改：与 #13 重复）→ Codex 已关闭
- PR #1：Codex 通过 6319197168
- PR #2：Codex 6319199769（需修改）→ 已处理 @b7c3f97，回复 7670503565
- PR #13：Codex 6319201902（需修改）→ 已处理 @fe066aa，回复 7670509316、7670585310
- PR #15：Codex 6319205837（需修改）→ 已处理 @99814bd，回复 7670565026
- PR #2：7651456532（Codex，通过 @949e475，附 H07 隔离疑问）→ 疑问已在 7c9d7fe 处理，说明 7666626705

## 进行中 / 未推送的工作
- 无

## 备注
- Yahoo 永久缺口：1710 天里最多同时 2 只（MAX_STALE=2 的依据）。
- 结论至今：基线 B3 没有择时优势，扣成本后亏钱（20 天/3R：551 笔，−0.27R，t −3.6；比随机 −0.13R，t −1.8）。
