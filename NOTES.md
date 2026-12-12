# HSI Edge 自动续做 — 交接笔记（每次自动运行开始时读、结束时更新）

## 当前状态（2026-12-12 23:20 悉尼时间，由交互会话写入，搬到 GitHub）
- 仓库：https://github.com/lokliaoau-bot/hsi-edge （公开）。手机网址 https://lokliaoau-bot.github.io/hsi-edge/
- PR #1 `claude/round3-phone-app` → main，head 32f5329。Codex 审查（评论 7650572156，需修改，6 条）已全部处理，回复评论 7651236031。**等 Codex 复审 + 用户按 Merge。**
- PR #2 `claude/methodology-journal` → base `claude/round3-phone-app`（叠在 #1 上），head 949e475（已用 merge 同步 #1 的修复，不强推）。同步说明评论 7651276384。**等审查；#1 合并后要改 base 为 main 再审。**
- `journal` 分支已建（只有 README），只能由 deploy.yml 的 journal job 写。
- 假设 Issue #3–#11（H01–H09，标签“假设”“数据阻塞”）。
- 本地测试：84 passed（PR #2 头）。

## 路线图（用户 2026-12-12 同意；每步一个 PR）
- 第 0、1 步：PR #2（方法论入库、规则登记册、预注册、手机版改说法、每日前瞻记录）。
- 第 2 步 H07 趋势离场：**必须等 PR #2 合并进 main**（预注册在 main 上才算数），然后严格按 research/PREREGISTRATION.md 的 H07 规格跑：先开发期，通过才跑一次锁定检验期；每次运行记 research/TRIALS.csv。
- 第 3 步：历史成分股（恒指季检公告重建）、未了结交易不阻断、基准改总收益、券商实际成本（**等用户回答用哪家券商/CFD**，见 给用户的问题.md）。先开只改 PREREGISTRATION.md 的 PR，合并后再实现。
- 第 4 步：重写形态识别（S01 状态机），一次加一个因素做消融。先预注册。
- 第 5 步：独立做空、事件和题材证据、组合层模拟。先预注册。

## 已处理的审查评论（id，避免重复处理）
- PR #1：7650572156（Codex，需修改 @04c6373）→ 已处理 @32f5329

## 进行中 / 未推送的工作
- 无

## 备注
- Yahoo 永久缺口：1710 天里最多同时 2 只（MAX_STALE=2 的依据）。
- 结论至今：基线 B3 没有择时优势，扣成本后亏钱（20 天/3R：551 笔，−0.27R，t −3.6；比随机 −0.13R，t −1.8）。
