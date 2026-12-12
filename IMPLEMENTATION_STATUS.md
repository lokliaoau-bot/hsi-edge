# v0.2 实施状态
完成：两轮修复、交易日历、缓存元数据与最新日校验、缺失/停牌回测审计、共享扫描服务、行业覆盖、WATCH状态、失败门槛、新本地网页与API、CLI CSV/质量JSON、25项测试、全量95只合成扫描。
已验证：核心Python测试、compileall、真实HTML DOM通过进程内API测试桥（非真实HTTP）、CLI离线。
未验证：真实 Yahoo Finance、最新官方成分股、Streamlit 启动、实际 HTTP 网络部署、跨平台安装。包源无法安装 Streamlit/yfinance；浏览器策略禁止直接HTTP导航。
未完成：历史成分股、公司行动、券商资格/成本、新闻/主题完整模型、组合及样本外验证、新网页高级图表和仓位计算、依赖锁文件和CI。
发布等级：离线研究MVP。真实交易 gate 不通过。详细见 ENGINEERING_REVIEW.md。
