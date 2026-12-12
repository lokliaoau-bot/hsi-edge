# HSI Edge v0.3 — 手机版 + 第三轮审查
独立、中文、本地港股研究工具。受 J Law 公开理念启发，非官方系统、非投资建议，不自动下单。沿用原始95只成分股快照（标记2026-12-07），尚未重新独立验证官方名单。默认合成数据。

## 推荐启动方式（Windows/macOS/Linux，Python 3.11–3.13）
```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements-core.txt
python -m pytest -q
python webapp.py
```
打开 http://127.0.0.1:8501 。新网页使用 FastAPI + 原生 HTML/JS，不依赖 Streamlit；只绑定本机，不要暴露到公网。默认模拟行情，留空全股票池扫描；可输入 0700,9988 等代码。真实模式需额外 `python -m pip install 'yfinance>=0.2.54,<2'`（网络及数据许可自负），尚未验证。

旧版 Streamlit 入口保留：`python -m pip install -r requirements.txt` 后 `python -m streamlit run app.py`，不要同时占用8501端口。该界面仅通过语法检查，未运行。

CLI：`python scan_cli.py --mode demo --out scan.csv`。同时生成 `scan.csv.quality.json`；部分失败返回退出码2。真实模式 `--mode live --refresh`，缺失最新已收盘日拒绝旧行情。Yahoo 日线可能在收盘后延迟可用，届时明确报错，稍后手动重试。

## 手机版（v0.3）
```bash
python -m pip install -r requirements-core.txt "yfinance>=0.2.54,<2"
python build_site.py --mode live --refresh      # 真实行情 → site/index.html
python build_site.py --mode demo                # 离线合成数据
```
`site/index.html` 是单个文件：放到 GitHub Pages 上手机打开并“添加到主屏幕”即可当 App 用；直接丢进云盘双击也能看。
上线流程（Claude↔Codex 互审、用户按 Merge 即自动上线、交易日自动刷新）见 `docs/AI_WORKFLOW.md`。

**重要：** 全池回测（`python research/pooled_backtest.py --mode live`）显示现行规则没有择时优势，扣成本后亏钱。工具目前只适合观察，不适合当买卖信号。

## 文档
- `ENGINEERING_REVIEW.md`：三轮问题、修复、QA及发布验收（第三轮含真实行情）。
- `AGENTS.md` / `docs/AI_WORKFLOW.md`：所有 AI 的规则与互审上线流程。
- `CLAUDE.md`：Claude Code 当前版本交接与后续优先级。
- `STRATEGY.md`：策略规范（v0.2 覆盖旧版差异）。
- `IMPLEMENTATION_STATUS.md`：完成与未完成事项。

当前版本是离线研究 MVP，不是生产级交易系统。成分股历史、公司行动、真实数据、新闻、实际券商成本/做空资格、组合与样本外验证均仍缺失。不能将完成交易统计当成全面收益，未解决仓位单列。模拟数据没有投资含义。
