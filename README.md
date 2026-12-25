# HSI Edge — 手机版 + 电脑版
独立、中文、本地港股研究工具。受 J Law 公开理念启发，非官方系统、非投资建议，不自动下单。95只成分股快照（标记2026-12-07）已与恒指公司 2026-11-20 季检公告附录 1 逐个核对一致。默认合成数据。

## 推荐启动方式（Windows/macOS/Linux，Python 3.11–3.13）
```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements-core.txt
python -m pytest -q
python webapp.py
```
打开 http://127.0.0.1:8501 。新网页使用 FastAPI + 原生 HTML/JS，不依赖 Streamlit；只绑定本机，不要暴露到公网。默认模拟行情，留空全股票池扫描；可输入 0700,9988 等代码。真实模式（Yahoo）用同一份安装清单，需要联网，数据许可自负；同一套扫描程序 2026-12-25 在云端读真实行情 95/95。

旧版 Streamlit 入口保留：`python -m pip install -r requirements.txt` 后 `python -m streamlit run app.py --server.address 127.0.0.1`（只让本机打开），不要同时占用8501端口。2026-12-25 用 Streamlit 1.40 和 1.69 逐个控件试过合成行情，断网时会写明原因；云端的测试不装 Streamlit，所以升级以后要自己打开看一次。

CLI：`python scan_cli.py --mode demo --out scan.csv`。同时生成 `scan.csv.quality.json`；部分失败返回退出码2，整次扫描失败返回1并写明原因，不改旧的 `scan.csv`。真实模式 `--mode live --refresh`，缺失最新已收盘日拒绝旧行情。Yahoo 日线可能在收盘后延迟可用，届时明确报错，稍后手动重试。

## 手机版（v0.3）
```bash
python -m pip install -r requirements-lock.txt   # 与云端完全相同的版本，需要 Python 3.12 或以上（云端用 3.13）
python build_site.py --mode live --refresh      # 真实行情 → site/index.html
python build_site.py --mode demo                # 离线合成数据
```
**手机网址：<https://lokliaoau-bot.github.io/hsi-edge/>**（每次 Merge 和每个交易日收盘后自动更新）。手机浏览器打开后“添加到主屏幕”即可当 App 用。
`site/index.html` 是单个文件，直接丢进云盘双击也能看。
上线流程（Claude↔Codex 互审、用户按 Merge 即自动上线、交易日自动刷新）见 `docs/AI_WORKFLOW.md`。

**重要：** 全池回测（`python research/pooled_backtest.py --mode live`）显示现行规则没有择时优势，扣成本后亏钱。手机版上的“买入信号 / 卖出信号”只表示技术条件满足，每张卡片都写着这套规则过去的战绩，不是买卖建议。

## 方法论和前瞻记录（v0.4）
- `METHODOLOGY.md`：研发基准（ChatGPT 方法论 v1.0，原文入库）；`docs/METHODOLOGY_REVIEW.md`：Claude 的来源和代码审计核对。
- 现行规则是**基线 B3**（ChatGPT 定的近似规则，不是 J Law 的规则），逐条登记在 `RULE_REGISTRY.yaml`；改规则先在 `research/PREREGISTRATION.md` 写门槛。
- 每个交易日的候选自动追加到 `journal` 分支（`runs.csv`、`signals.csv`），只追加不改，用来做真正的前瞻检验。

## 文档
- `ENGINEERING_REVIEW.md`：三轮问题、修复、QA及发布验收（第三轮含真实行情）。
- `AGENTS.md` / `docs/AI_WORKFLOW.md`：所有 AI 的规则与互审上线流程。
- `CLAUDE.md`：Claude Code 当前版本交接与后续优先级。
- `STRATEGY.md`：策略规范（v0.2 覆盖旧版差异）。
- `IMPLEMENTATION_STATUS.md`：完成与未完成事项。

当前版本是研究工具，不是生产级交易系统。成分股历史、新闻、实际券商成本/做空资格、组合与样本外验证均仍缺失。不能将完成交易统计当成全面收益，未解决仓位单列。模拟数据没有投资含义。
