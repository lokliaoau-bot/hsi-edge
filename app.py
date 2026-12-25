import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from edge.data import universe, get_prices, BENCHMARK
from edge.strategy import Config, features, signals, sector_context
from edge.backtest import simulate, metrics, size_position
from edge.scanner import scan_market

st.set_page_config(page_title='HSI Edge | 港股交易研究',layout='wide')
st.title('HSI Edge · 港股多重优势研究')
st.caption('独立研究原型 · J Law-inspired · 非官方产品 · 不自动下单')
u=universe(); cfg=Config()
with st.sidebar:
    mode=st.radio('数据模式',['demo','live'],format_func=lambda x:'模拟数据（离线）' if x=='demo' else 'Yahoo Finance（联网，日线）')
    refresh=st.checkbox('重新下载行情（否则读取 SQLite 缓存）')
    scope=st.radio('扫描范围',['全部95只','自选股票'])
    selected=st.multiselect('自选',u.ticker.tolist(),default=['0700.HK','9988.HK','3690.HK','0981.HK']) if scope=='自选股票' else u.ticker.tolist()
    run=st.button('开始扫描',type='primary')
if mode=='demo': st.warning('所有行情均为合成数据，不可用于投资判断。')
else: st.warning('研究用日线，价格已按分红复权（和券商报价可能不同）；可能有延迟、缺失。收盘 30 分钟后才纳入当天日线；刷新后仍须核查日期。')
if run:
    if not selected: st.error('请至少选择一只股票。'); st.stop()
    progress=st.progress(0)
    try: st.session_state['result']=scan_market(mode,selected,refresh,progress=progress.progress,cfg=cfg)
    except Exception as e: st.session_state.pop('result',None); st.error(f'扫描失败：{e}'); st.stop()
if 'result' not in st.session_state: st.info('点击开始扫描；默认使用离线模拟数据。'); st.stop()
result=st.session_state['result']
used,date,fs,ss,errors,requested=result.mode,result.date,result.features,result.signals,result.errors,len(result.requested)
if used!=mode or result.requested!=selected: st.warning('扫描范围或数据模式已改变，请重新扫描。'); st.stop()
st.write(f'行情截止：{date.date()} ｜ 成功 {len(fs)}/{requested} ｜ 数据：{result.source}')
if errors:
    with st.expander('缺失或失败股票'): st.json(errors)
if not fs: st.stop()
rank=result.ranking
a,b,c=st.columns(3); a.metric('技术就绪 · 多',int(((rank.state=='READY')&(rank.side=='LONG')).sum())); b.metric('技术就绪 · 空',int(((rank.state=='READY')&(rank.side=='SHORT')).sum())); c.metric('观察股票',int(rank.loc[rank.state=='WATCH','ticker'].nunique()))
scan,industry,detail,bt=st.tabs(['扫描雷达','行业强弱','单股图表','历史回测'])
with scan:
    side=st.selectbox('方向',['全部','LONG','SHORT']); view=rank if side=='全部' else rank.loc[rank.side.eq(side)]
    st.caption('READY 只表示基线规则 B3 的技术条件都满足：不是 J Law 的规则，也不是买卖建议。这套规则过去是亏钱的：2020 年以来的真实行情回推 593 笔，扣成本后平均每笔亏 0.30R（2026-12-25 的结果，最新的看手机版“战绩”）。新闻及实际做空资格均未验证；分数不是胜率。')
    st.dataframe(view,hide_index=True)
    st.download_button('下载扫描 CSV',view.to_csv(index=False).encode('utf-8-sig'),'scan.csv','text/csv')
with industry:
    st.caption('按当前股票池粗行业分类；自选或失败会导致覆盖不完整。非资金净流入统计。')
    st.dataframe(result.sectors,hide_index=True)
with detail:
    t=st.selectbox('股票',list(fs),key='detail'); f=fs[t].tail(150); s=ss[t]
    fig=go.Figure(go.Candlestick(x=f.index,open=f.open,high=f.high,low=f.low,close=f.close,name='OHLC'))
    for col in ['ma10','ma20','ma50','ema20']: fig.add_scatter(x=f.index,y=f[col],name=col,mode='lines')
    for label,color,symbol in [('LONG','green','triangle-up'),('SHORT','red','triangle-down')]:
        marks=s.loc[s.side.eq(label)&s.state.eq('READY')&s.date.isin(f.index)]
        fig.add_scatter(x=marks.date,y=marks.close,name=label,mode='markers',marker=dict(color=color,symbol=symbol,size=10))
    fig.update_layout(xaxis_rangeslider_visible=False,height=520); st.plotly_chart(fig)
    st.bar_chart(f.volume); st.dataframe(s.tail(20),hide_index=True)
    equity=st.number_input('账户净值（HKD）',min_value=1.,value=100000.); entry=st.number_input('计划入场价',min_value=.001,value=float(f.close.iloc[-1])); stop=st.number_input('计划止损价',min_value=.001,value=float(f.close.iloc[-1]*.97)); lot=st.number_input('每手单位（自行核实）',min_value=1,value=1)
    st.metric('研究仓位（股/单位，未计跳空及隔夜成本）',size_position(equity,entry,stop,lot=lot,fee_bps=15,slippage_bps=10))
with bt:
    st.warning('用今天的成分股回推历史，有幸存者偏差：做多的成绩会偏好看，做空的会偏难看。费用是示例，不是你的券商；做空假设随时借得到股票。只看一只股票，不是组合收益。')
    t=st.selectbox('股票',list(fs),key='bt'); h=st.selectbox('持有交易日上限',[5,10,20]); rr=st.selectbox('目标R',[3.,5.]); fee=st.number_input('单边费用 bps',min_value=0.,max_value=1000.,value=15.); slip=st.number_input('单边滑点 bps',min_value=0.,max_value=1000.,value=10.); carry=st.number_input('年化持仓成本 %',min_value=0.,max_value=100.,value=5.); exploratory=st.checkbox('允许使用2026-12-07之前的历史（有成分股偏差）')
    from dataclasses import replace
    f=fs[t]; trades=simulate(f,ss[t],replace(cfg,reward_r=rr),h,fee,slip,carry/100,start=None if exploratory else '2026-12-07')
    st.json(metrics(trades)); st.caption('交易审计记录：含拒绝和未解决持仓'); st.dataframe(trades.attrs['audit'],hide_index=True); st.download_button('下载交易审计 CSV',trades.attrs['audit'].to_csv(index=False).encode('utf-8-sig'),'audit.csv','text/csv'); st.dataframe(trades,hide_index=True); st.download_button('下载回测 CSV',trades.to_csv(index=False).encode('utf-8-sig'),'trades.csv','text/csv')
