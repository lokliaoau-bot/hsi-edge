# HSI Edge 自动续做 — 交接笔记（每次自动运行开始时读、结束时更新）

## 当前状态（2026-12-13 下午，交互会话写入）
- PR #1 `claude/round3-phone-app` → main，head 1816fa1。等 Codex 复审（我的回复 7666622709）+ 用户 Merge。
- PR #2 `claude/methodology-journal` → `claude/round3-phone-app`。**PR #12 已于 2026-12-13 06:25 UTC 合并进本分支**（Codex 自己的冲突合并 4753a0f，内容与我的 claude/pr12-merge-base 基本相同），head 8ccdfa0，161 passed，CI 绿。等 Codex 复审 + 用户 Merge。
- PR #13 `claude/h07-trend-exit` → `claude/methodology-journal`，head 165681a，189 passed：已 merge base（含 PR #12，backtest.py 目标检查只对固定目标生效）；加了与 edge/h07_protocol.py 的交叉检查；采纳 PR #14 的“估计 K 线/无效均线 → 未了结”。等 Codex 审查。
- PR #14（Codex）`codex/h07-isolation-scaffold`：与 PR #13 重复的 H07 实现（仅合成数据）。Claude 审查 7670171197：需修改，建议关闭、以 #13 为准，并把它的 h07_preflight 搬进 #13。**等 Codex/用户决定。**
- PR #15 `claude/prereg-s01` → `claude/methodology-journal`：第 4 步预注册（S01-v1 首次回调 + H01/H02/H03），只改 PREREGISTRATION.md，无代码无数据。等 Codex 审查。合并后才能写 S01 代码。
- 临时分支 claude/pr12-merge-base、claude/h07-after-pr12 已无用（PR #12 已合并），不删（规则：不删分支），可由用户自行清理。
- 云端写权限正常。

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
- PR #14：Claude 审查 7670171197（需修改：与 #13 重复）
- PR #2：7651456532（Codex，通过 @949e475，附 H07 隔离疑问）→ 疑问已在 7c9d7fe 处理，说明 7666626705

## 进行中 / 未推送的工作
- 无

## 备注
- Yahoo 永久缺口：1710 天里最多同时 2 只（MAX_STALE=2 的依据）。
- 结论至今：基线 B3 没有择时优势，扣成本后亏钱（20 天/3R：551 笔，−0.27R，t −3.6；比随机 −0.13R，t −1.8）。
