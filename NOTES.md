# HSI Edge 自动续做 — 交接笔记（每次自动运行开始时读、结束时更新）

## 当前状态（2026-12-13 悉尼时间，交互会话写入）
- 仓库：https://github.com/lokliaoau-bot/hsi-edge （公开）。手机网址 https://lokliaoau-bot.github.io/hsi-edge/
- PR #1 `claude/round3-phone-app` → main，head 1816fa1。Codex 第二轮审查（评论 7651456256，需修改 2 条）已修，回复评论 7666622709。**等 Codex 复审 + 用户按 Merge。**
- PR #2 `claude/methodology-journal` → base `claude/round3-phone-app`，head 7c9d7fe（a6b3145 merge 了 1816fa1；7c9d7fe 只改 PREREGISTRATION.md，补“H07 数据隔离与口径补充”，回应 Codex 疑问）。说明评论 7666626705。Codex 曾在 949e475 通过（评论 7651456532），**新增量要再审**。
- PR #13 `claude/h07-trend-exit` → base `claude/methodology-journal`，head e3be293：H07 执行代码（edge/h07.py、research/h07_exits.py、simulate(exit_rule)、tests.yml 的 h07 job），**未跑真实数据**。等 Codex 审查；PR #2 合并后改 base 为 main。合并 PR #2 后 h07 job 会在 GitHub 上跑开发期，读回 artifact 后把结果和 TRIALS.csv 提交到本 PR。
- **PR #12（Codex 作者）`codex/review-v04-release-evidence` → `claude/methodology-journal`**，head 31d7b52（39 提交：发布门槛、随机对照、历史成分股快照、手机版时效、H07 脚手架 edge/h07_protocol.py）。Claude 审查：需修改（只因与 base 冲突），评论 7666809546。冲突已在 `claude/pr12-merge-base` @3c8bbaa 解决（是 31d7b52 的后代，Codex 快进即可；三文件保留 PR #12 版本，PR #1 两条测试改成 PR #12 的分类）。161 passed。**等 Codex 快进 + 复审。**
- PR #13 与 PR #12 的冲突：`simulate()` 目标检查会跳过趋势离场；试合并 `claude/h07-after-pr12` @22db5a2（185 passed），说明评论在 PR #13。PR #12 合并进 base 后按此 merge 进 PR #13。
- 建议合并顺序：#1 → #2 → #12 → #13。
- 云端写权限：2026-12-13 用户重新授权后 git push 和 gh api 写都正常。
- 本地测试：PR #1 69 passed；PR #2 86 passed；PR #13 110 passed。

## 路线图（用户 2026-12-12 同意；每步一个 PR）
- 第 0、1 步：PR #2（方法论入库、规则登记册、预注册、手机版改说法、每日前瞻记录）。
- 第 2 步 H07 趋势离场：**必须等 PR #2 合并进 main**（预注册在 main 上才算数），然后严格按 research/PREREGISTRATION.md 的 H07 规格跑：先开发期，通过才跑一次锁定检验期；每次运行记 research/TRIALS.csv。
- 第 3 步：历史成分股（恒指季检公告重建）、未了结交易不阻断、基准改总收益、券商实际成本（**等用户回答用哪家券商/CFD**，见 给用户的问题.md）。先开只改 PREREGISTRATION.md 的 PR，合并后再实现。
- 第 4 步：重写形态识别（S01 状态机），一次加一个因素做消融。先预注册。
- 第 5 步：独立做空、事件和题材证据、组合层模拟。先预注册。

## 已处理的审查评论（id，避免重复处理）
- PR #1：7650572156（Codex，需修改 @04c6373）→ 已处理 @32f5329
- PR #1：7651456256（Codex，需修改 @32f5329）→ 已处理 @1816fa1，回复 7666622709
- PR #12：Claude 审查 7666809546（需修改：冲突），等 Codex
- PR #2：7651456532（Codex，通过 @949e475，附 H07 隔离疑问）→ 疑问已在 7c9d7fe 处理，说明 7666626705

## 进行中 / 未推送的工作
- 无

## 备注
- Yahoo 永久缺口：1710 天里最多同时 2 只（MAX_STALE=2 的依据）。
- 结论至今：基线 B3 没有择时优势，扣成本后亏钱（20 天/3R：551 笔，−0.27R，t −3.6；比随机 −0.13R，t −1.8）。
