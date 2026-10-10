"""Read-only technical screening for spot early-move research; never places orders."""
from __future__ import annotations
import csv, json, math, sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import ccxt
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
SETTINGS=json.loads((ROOT/"config/settings.json").read_text(encoding="utf-8"))
RULES=json.loads((ROOT/"config/early_radar_rules.json").read_text(encoding="utf-8"))
REPORTS=ROOT/"reports"
TFS=["1h","4h","1d"]

def ok(x):
    try: return x is not None and math.isfinite(float(x))
    except (TypeError,ValueError): return False

def candles(ex,symbol,tf,limit):
    rows=ex.fetch_ohlcv(symbol,timeframe=tf,limit=limit)
    if not rows: return pd.DataFrame()
    d=pd.DataFrame(rows,columns=["ts","open","high","low","close","volume"])
    d=d[d.ts+ex.parse_timeframe(tf)*1000<=ex.milliseconds()].copy()
    for c in ["open","high","low","close","volume"]: d[c]=pd.to_numeric(d[c],errors="coerce")
    return d.dropna().drop_duplicates("ts").sort_values("ts").reset_index(drop=True)

def features(d):
    d=d.copy(); c=d.close; p=c.shift(1)
    tr=pd.concat([d.high-d.low,(d.high-p).abs(),(d.low-p).abs()],axis=1).max(axis=1)
    d["atr"]=tr.rolling(14,min_periods=14).mean()
    for n in [20,50,200]: d[f"ema{n}"]=c.ewm(span=n,adjust=False).mean()
    delta=c.diff(); gain=delta.clip(lower=0).ewm(alpha=1/14,min_periods=14,adjust=False).mean()
    loss=(-delta.clip(upper=0)).ewm(alpha=1/14,min_periods=14,adjust=False).mean()
    d["rsi"]=100-100/(1+gain/loss.replace(0,float("nan")))
    d["volavg"]=d.volume.rolling(20,min_periods=10).mean()
    d["vr"]=d.volume/d.volavg.replace(0,float("nan"))
    d["priorhigh"]=d.high.shift(1).rolling(20,min_periods=10).max()
    d["upperwick"]=(d.high-pd.concat([d.open,c],axis=1).max(axis=1))/d.open.replace(0,float("nan"))*100
    return d

def regime(d):
    if len(d)<55:return {"state":"unknown"}
    x=features(d).iloc[-1]
    state="bullish" if x.close>x.ema20>x.ema50 and x.rsi>=50 else "bearish" if x.close<x.ema20<x.ema50 and x.rsi<50 else "mixed"
    return {"state":state,"close":float(x.close),"rsi":round(float(x.rsi),2) if ok(x.rsi) else None,
      "last_closed_utc":datetime.fromtimestamp(int(x.ts)/1000,tz=timezone.utc).isoformat()}

def analyse(symbol,fs,ticker,qclass,regimes):
    h=features(fs["1h"]); f=features(fs["4h"]); day=features(fs["1d"])
    x,y,z=h.iloc[-1],f.iloc[-1],day.iloc[-1]; price=float(x.close)
    atr=float(x.atr) if ok(x.atr) and x.atr>0 else price*.03
    if price<=0: raise ValueError("invalid close")
    support=float(h.low.tail(48).min()); resistance=float(h.high.tail(48).max())
    rsi=float(x.rsi) if ok(x.rsi) else 50; vr=float(x.vr) if ok(x.vr) else 0
    ret1=(price/float(h.iloc[-2].close)-1)*100
    ret4=(price/float(h.iloc[-5].close)-1)*100 if len(h)>5 else 0
    room=(resistance/price-1)*100 if resistance>price else 0
    above=(price/support-1)*100 if support>0 else 999
    spread=None
    if ok(ticker.get("bid")) and ok(ticker.get("ask")) and ticker["bid"]>0 and ticker["ask"]>=ticker["bid"]:
        spread=(ticker["ask"]-ticker["bid"])/((ticker["ask"]+ticker["bid"])/2)*100
    structure=0; reasons=[]
    if x.close>x.ema20>x.ema50: structure+=8; reasons.append("1h EMA20>EMA50")
    if y.close>y.ema20>y.ema50: structure+=9; reasons.append("4h trend bullish")
    if z.close>z.ema20: structure+=5; reasons.append("daily close above EMA20")
    if 45<=rsi<=68: structure+=3; reasons.append("RSI supportive")
    if ok(x.priorhigh) and price>=x.priorhigh*.985 and price<=x.priorhigh*1.025: structure+=5; reasons.append("near 20-bar breakout")
    volume=0; flags=[]
    if vr>=1.5 and ret1>0 and (not ok(x.upperwick) or x.upperwick<1.8): volume=12; reasons.append("volume expansion with positive close")
    elif vr>=1.2 and ret1>0: volume=7; reasons.append("positive candle above average volume")
    if vr>=2 and ret1<=0: flags.append("volume_without_price_progress"); reasons.append("high volume without positive progress")
    entry=0
    if room>=4: entry+=10; reasons.append("room to recent resistance")
    elif room>=2: entry+=6
    if above<=4: entry+=5; reasons.append("near recent support")
    if abs(ret1)>7 or ret4>18: entry=max(0,entry-10); flags.append("extended_move"); reasons.append("extended move / chase risk")
    if ok(x.upperwick) and x.upperwick>3: entry=max(0,entry-5); flags.append("upper_wick_supply_risk")
    if spread is None: flags.append("spread_unknown")
    elif spread>1: flags.append("spread_very_wide")
    elif spread>.5: entry=max(0,entry-8); flags.append("wide_spread")
    regime_score=0; btc=regimes.get("BTC/USDT",{}); eth=regimes.get("ETH/USDT",{})
    if btc.get("1h",{}).get("state")=="bullish": regime_score+=3
    if btc.get("4h",{}).get("state")=="bullish": regime_score+=5
    if eth.get("4h",{}).get("state")=="bullish": regime_score+=3
    if btc.get("4h",{}).get("state")=="bearish": regime_score-=5; flags.append("btc_4h_bearish")
    if btc.get("1d",{}).get("state")=="bearish": regime_score-=3; flags.append("btc_daily_bearish")
    regime_score=max(0,min(10,regime_score))
    score=round(max(0,min(100,(structure+volume+entry+regime_score)/65*100)),1)
    stoplo=max(0,price-1.5*atr); stophi=max(0,price-atr)
    invalid=max(0,min(support-.25*atr,stophi))
    risk=max(atr,price-invalid)
    if room<2: flags.append("limited_resistance_room")
    blocked=any(a in flags for a in RULES["blocking_flags"])
    eligible=score>=RULES["candidate_min_score"] and not blocked
    return {"symbol":symbol,"price_last_closed_1h":price,"score":score,"status":"watch_candidate" if eligible else "monitor_or_reject",
      "score_components":{"structure":structure,"volume_price":volume,"entry_room":entry,"btc_eth_regime":regime_score},
      "trend_1h":regime(fs["1h"])["state"],"trend_4h":regime(fs["4h"])["state"],"trend_1d":regime(fs["1d"])["state"],
      "rsi_1h":round(rsi,2),"relative_volume_20h":round(vr,2) if ok(vr) else None,"return_1h_pct":round(ret1,2),"return_4h_pct":round(ret4,2),
      "atr_1h_pct":round(atr/price*100,2),"support_recent_48h":support,"resistance_recent_48h":resistance,
      "resistance_room_pct":round(room,2),"spread_pct":round(spread,4) if spread is not None else None,"quality_class":qclass,
      "entry_reference_low":round(max(support,price-.5*atr),12),"entry_reference_high":round(min(price+.15*atr,(float(x.priorhigh)*1.01 if ok(x.priorhigh) else price+.15*atr)),12),
      "atr_stop_zone_low":round(stoplo,12),"atr_stop_zone_high":round(stophi,12),"structural_invalidation_reference":round(invalid,12),
      "illustrative_target_1":round(price+2*risk,12),"illustrative_target_2":round(price+3*risk,12),
      "reasons":"; ".join(reasons),"risk_flags":"; ".join(flags),
      "last_closed_1h_utc":datetime.fromtimestamp(int(x.ts)/1000,tz=timezone.utc).isoformat(),
      "disclaimer":"Research ranking only, not a probability or buy instruction. Manually review all levels."}

def main():
    ex=getattr(ccxt,SETTINGS["exchange"])({"enableRateLimit":True,"timeout":30000,"options":{"defaultType":"spot"}})
    errors=[]; results=[]; regimes={}
    try:
        markets=ex.load_markets(); tickers=ex.fetch_tickers()
        path=ROOT/"reports/spot_quality_universe.csv"
        if not path.exists():
            print("Missing reports/spot_quality_universe.csv; run quality screen first.",file=sys.stderr); return 2
        rows=list(csv.DictReader(path.open(encoding="utf-8")))
        rows.sort(key=lambda r:float(r.get("quote_volume_24h_usdt") or 0),reverse=True)
        for s in ["BTC/USDT","ETH/USDT"]:
            regimes[s]={}
            for tf in TFS:
                try: regimes[s][tf]=regime(candles(ex,s,tf,RULES["ohlcv_limit"]))
                except Exception as e: regimes[s][tf]={"state":"unknown","error":str(e)}; errors.append({"symbol":s,"timeframe":tf,"error":str(e)})
        selected=[r for r in rows if r.get("symbol") in markets and r.get("symbol") in tickers and r.get("symbol") not in ("BTC/USDT","ETH/USDT")][:int(RULES["max_symbols"])]
        for i,row in enumerate(selected,1):
            s=row["symbol"]
            try:
                fs={tf:candles(ex,s,tf,RULES["ohlcv_limit"]) for tf in TFS}
                if any(len(fs[tf])<RULES["minimum_closed_candles"][tf] for tf in TFS):
                    errors.append({"symbol":s,"timeframe":"all","error":"insufficient_closed_candle_history"}); continue
                results.append(analyse(s,fs,tickers[s],row.get("quality_class","unknown"),regimes))
            except Exception as e: errors.append({"symbol":s,"timeframe":"all","error":f"{type(e).__name__}: {e}"})
            if i%10==0 or i==len(selected): print(f"SCAN_PROGRESS={i}/{len(selected)}")
    except Exception as e:
        errors.append({"symbol":"*","timeframe":"*","error":f"{type(e).__name__}: {e}"}); print(f"FATAL: {e}",file=sys.stderr)
    finally:
        try: ex.close()
        except Exception: pass
    results.sort(key=lambda r:(r["status"]=="watch_candidate",r["score"]),reverse=True)
    REPORTS.mkdir(parents=True,exist_ok=True)
    report={"project":SETTINGS["project_name"],"generated_at_utc":datetime.now(timezone.utc).isoformat(),"exchange":SETTINGS["exchange"],
      "mode":"read_only_research_no_trading","symbols_scanned":len(results),"candidate_count":sum(r["status"]=="watch_candidate" for r in results),
      "regimes":regimes,"errors_count":len(errors),"trading_enabled":False,"telegram_enabled":False,
      "scoring_note":"Initial unvalidated heuristic ranking, not probability-calibrated. Fundamental/news analysis and historical backtesting are not yet integrated.",
      "candidates":results,"errors":errors}
    (REPORTS/"early_radar_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    fields=list(results[0].keys()) if results else ["symbol","score","status","risk_flags"]
    with (REPORTS/"early_radar_candidates.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore"); w.writeheader(); w.writerows(results)
    print(f"SYMBOLS_SCANNED={len(results)}"); print(f"WATCH_CANDIDATES={report['candidate_count']}")
    print(f"ERROR_COUNT={len(errors)}"); print("TRADING_ENABLED=false"); print("TELEGRAM_ENABLED=false")
    print("REPORTS=reports/early_radar_report.json,reports/early_radar_candidates.csv")
    return 0 if results else 1
if __name__=="__main__": raise SystemExit(main())
