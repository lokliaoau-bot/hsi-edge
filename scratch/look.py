import yfinance as yf, pandas as pd, warnings; warnings.filterwarnings('ignore')
pd.set_option('display.width',200)
print('UTC now', pd.Timestamp.now(tz='UTC'))
for t in ('0005.HK','0700.HK','0291.HK','^HSI'):
    for kw in (dict(period='10d',interval='1d'),dict(start='2026-12-21',end='2026-12-25',interval='1d'),dict(start='2026-12-21',end='2026-12-26',interval='1d'),dict(period='5d',interval='60m'),dict(period='5d',interval='30m')):
        try:
            f=yf.Ticker(t).history(auto_adjust=False,actions=False,**kw); print(t,kw,len(f)); print(f.tail(3).to_string())
        except Exception as e: print(t,kw,type(e).__name__,e)
    try: print(t,{k:v for k,v in yf.Ticker(t).fast_info.items() if k in ('lastPrice','previousClose','open','dayHigh','dayLow','lastVolume')})
    except Exception as e: print(type(e).__name__,e)
