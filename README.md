# HSI Edge 前瞻记录（只追加）

每个港股交易日收盘后，GitHub 自动把当天“技术条件满足”和“观察中”的股票记在这里。
**在知道结果之前写下来**，将来用来检验规则；历史回测难免事后诸葛亮，这份记录不会（METHODOLOGY.md 第 21 章 G4）。

- `runs.csv`：每次自动运行一行。同一交易日只有第一次标 `recorded`，之后的重试标 `duplicate`，更早的日期标 `stale`。
- `signals.csv`：每个交易日第一次运行时的候选（股票、方向、状态、分数、收盘、止损、目标、还差的条件）。
- `strategy_version` 列：当时用的规则版本，见主分支的 `RULE_REGISTRY.yaml`。

规则：只追加。任何人和 AI 都不改写、不删除旧行，不手工补记。由主分支 `.github/workflows/deploy.yml` 的 journal 步骤写入（代码在 `edge/journal.py`）。
这是研究记录，不是投资建议。
