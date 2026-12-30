#/usr/bin/env python3
"""KMI-30 long-horizon research data refresh. Never fabricates unavailable fundamentals."""
import os
import json, time, datetime as dt, re, csv, io
from pathlib import Path
import requests

# PSX Lens publicly documents these endpoints. If the provider changes its schema,
# fields remain unavailable rather than being silently guessed.
BASE = "https://api.psxlens.com/v1"
OUT = Path("data/market.json")
FALLBACK = [
("AIRLINK","Air Link Communication Limited"),("ATRL","Attock Refinery Limited"),("CNERGY","Cnergyico PK Limited"),("DGKC","D.G. Khan Cement Company Limited"),("EFERT","Engro Fertilizers Limited"),("ENGROH","Engro Holdings Limited"),("FATIMA","Fatima Fertilizer Company Limited"),("FCCL","Fauji Cement Company Limited"),("FFC","Fauji Fertilizer Company Limited"),("FFL","Fauji Foods Limited"),("GHNI","Ghandhara Industries Limited"),("HUBC","The Hub Power Company Limited"),("LUCK","Lucky Cement Limited"),("MARI","Mari Energies Limited"),("MEBL","Meezan Bank Limited"),("MLCF","Maple Leaf Cement Factory Limited"),("MTL","Millat Tractors Limited"),("NCPL","Nishat Chunian Power Limited"),("NML","Nishat Mills Limited"),("NRL","National Refinery Limited"),("OGDC","Oil & Gas Development Company Limited"),("PAEL","Pak Elektron Limited"),("PIBTL","Pakistan International Bulk Terminal"),("PPL","Pakistan Petroleum Limited"),("PRL","Pakistan Refinery Limited"),("PSO","Pakistan State Oil Company Limited"),("SAZEW","Sazgar Engineering Works Limited"),("SEARL","The Searle Company Limited"),("SNGP","Sui Northern Gas Pipelines Limited"),("SYS","Systems Limited")]
# Official PSX KMI-30 Annexure A, notice PSX/N-1489 dated 2026-12-01;
# composition implemented 2026-12-09 for review period 2026-01-01 to 2026-06-30.
OFFICIAL_KMI30_NOTICE_URL = "https://dps.psx.com.pk/download/attachment/290476-1.pdf"
OFFICIAL_KMI30_EFFECTIVE_DATE = "2026-12-09"
OFFICIAL_KMI30_REVIEW_PERIOD = "2026-01-01 to 2026-06-30"
OFFICIAL_KMI30_SYMBOLS = {
    "AIRLINK","ATRL","CNERGY","DGKC","EFERT","ENGROH","FATIMA","FCCL","FFC","FFL",
    "GHNI","HUBC","LUCK","MARI","MEBL","MLCF","MTL","NCPL","NML","NRL","OGDC",
    "PAEL","PIBTL","PPL","PRL","PSO","SAZEW","SEARL","SNGP","SYS"
}
S=requests.Session(); S.headers.update({"User-Agent":"KMI30-LongTerm-Research/3.0","Accept":"application/json"})
def get(path):
    # Respect provider rate limits instead of silently losing later symbols.
    last=None
    for attempt in range(6):
        try:
            r=S.get(BASE+path,timeout=40)
            if r.status_code in (408,425,429,500,502,503,504):
                retry=r.headers.get("Retry-After")
                try: wait=max(2.0,float(retry)) if retry else min(45.0,2.0*(2**attempt))
                except Exception: wait=min(45.0,2.0*(2**attempt))
                last=RuntimeError(f"HTTP {r.status_code} for {path}; retry in {wait:g}s")
                if attempt < 5:
                    time.sleep(wait); continue
            r.raise_for_status()
            body=r.json()
            if isinstance(body,dict) and (body.get("error") or body.get("detail")) and not any(k in body for k in ("data","result","results")):
                raise ValueError(str(body.get("error") or body.get("detail"))[:240])
            time.sleep(0.7)
            return body
        except requests.HTTPError:
            # Permanent 4xx responses (notably 404) are not transient; do not
            # waste a minute retrying an unsupported/missing endpoint.
            raise
        except requests.RequestException as e:
            last=e
            if attempt < 5:
                time.sleep(min(45.0,2.0*(2**attempt))); continue
            raise
    raise last or RuntimeError(f"Request failed: {path}")
def num(v):
    try:
        if v is None or v=="" or str(v).lower() in ("n/a","null","-","none"): return None
        return float(str(v).replace(",","").replace("%","").strip())
    except Exception:return None
def pick(d,*keys):
    if not isinstance(d,dict):return None
    low={str(k).lower():v for k,v in d.items()}
    for k in keys:
        if k.lower() in low and low[k.lower()] is not None:return low[k.lower()]
    return None
def unwrap(x):
    if isinstance(x,dict):
        for k in ("data","result","results","financials","statements","items"):
            if isinstance(x.get(k),(dict,list)):return x[k]
    return x
def deep_find(obj, aliases):
    wanted={a.lower() for a in aliases}
    if isinstance(obj,dict):
        for k,v in obj.items():
            if str(k).lower() in wanted:
                if not isinstance(v,(dict,list)): return v
                if isinstance(v,dict):
                    for vk in ("value","raw","current","ratio","percent","pct","amount","latest"):
                        if vk in v and not isinstance(v[vk],(dict,list)) and v[vk] is not None:return v[vk]
        for v in obj.values():
            z=deep_find(v,aliases)
            if z is not None:return z
    elif isinstance(obj,list):
        for v in obj:
            z=deep_find(v,aliases)
            if z is not None:return z
    return None
def rows_from(obj):
    rows=all_dict_rows(obj)
    # Prefer a coherent list of statement/dividend records over flattened nested objects.
    return rows

def norm_pct(value):
    """Normalize provider ratios such as 0.0545 to percentage points (5.45)."""
    n=num(value)
    if n is None:return None
    return n*100 if 0 < abs(n) <= 1.0000001 else n

def find_section(obj,names):
    wanted={str(x).lower() for x in names}
    if isinstance(obj,dict):
        for k,v in obj.items():
            if str(k).lower() in wanted and isinstance(v,(dict,list)):return v
        for v in obj.values():
            found=find_section(v,names)
            if found is not None:return found
    elif isinstance(obj,list):
        for v in obj:
            found=find_section(v,names)
            if found is not None:return found
    return None


def all_dict_rows(obj):
    out=[]
    if isinstance(obj,dict):
        for v in obj.values():out.extend(all_dict_rows(v))
    elif isinstance(obj,list):
        for v in obj:
            if isinstance(v,dict):out.append(v)
            out.extend(all_dict_rows(v))
    return out


def annual_metric_map(financials,field):
    """Extract year-keyed annual statement values from research-package rows."""
    out={}
    for row in rows_from(unwrap(financials)):
        period_type=str(pick(row,"period_type","frequency","interval") or "").lower()
        period_label=str(pick(row,"period_label","fiscal_year","year","period","period_end","date") or "")
        if any(token in period_type for token in ("quarter","quarterly","interim")) or re.match(r"^q[1-4]",period_type):
            continue
        if re.search(r"\bq[1-4]\b|quarter",period_label.lower()):
            continue
        match=re.search(r"20\d{2}",period_label)
        value=num(pick(row,field))
        if match and value is not None:
            out[int(match.group())]=value
    return {year:out[year] for year in sorted(out)}

def price_bars(obj):
    """Find the deepest/longest OHLCV-like list in a research payload."""
    candidates=[]
    def walk(x):
        if isinstance(x,list):
            rows=[r for r in x if isinstance(r,dict) and any(k in r for k in ("close","adjusted_close","adj_close"))]
            if rows:candidates.append(rows)
            for v in x:walk(v)
        elif isinstance(x,dict):
            for v in x.values():walk(v)
    walk(obj)
    return max(candidates,key=len) if candidates else []


def provider_ema200(research):
    """Read EMA200 from the provider's technicals package when locally fetched bars are short."""
    tech=find_section(research,("technicals",)) or {}
    direct=deep_find(tech,("ema200","ema_200","ema_200d","ema200_value"))
    direct_value=num(direct)
    if direct_value is not None:return direct_value
    moving=pick(tech,"moving_averages") if isinstance(tech,dict) else None
    if isinstance(moving,dict):
        ema=pick(moving,"ema")
        if isinstance(ema,list):
            for item in ema:
                period=num(pick(item,"period","length","window","days","timeperiod"))
                if period is not None and int(period)==200:
                    value=num(pick(item,"value","ema","current","price","last"))
                    if value is not None:return value
        for key,value in moving.items():
            if "ema" in str(key).lower() and "200" in str(key).lower():
                found=num(value)
                if found is not None:return found
    return None

def trend_from_bars(bars):
    rows=[]
    for b in bars:
        close=num(pick(b,"close","price"))
        adjusted=num(pick(b,"adjusted_close","adj_close"))
        date=str(pick(b,"date","trade_date","session_date","timestamp") or "")
        if close is not None and close>0:
            rows.append((date,close,adjusted))
    rows.sort(key=lambda x:x[0])
    empty={"ema200":None,"price_vs_ema200_pct":None,"price_change_30d_pct":None,
           "max_drawdown_30d_pct":None,"price_change_1y_pct":None,
           "price_cagr_5y_pct":None,"max_drawdown_1y_pct":None,
           "return_30d_pct":None,"return_1y_pct":None,"return_5y_cagr_pct":None,
           "observations":0,"performance_basis":"unavailable",
           "corporate_action_adjusted":False}
    if not rows:return empty
    closes=[x[1] for x in rows]
    # Never mix adjusted and unadjusted observations in one performance series.
    adjusted_complete=all(x[2] is not None and x[2]>0 for x in rows)
    performance=[x[2] for x in rows] if adjusted_complete else closes
    basis="adjusted_close" if adjusted_complete else "raw_close_unadjusted"
    ema=None
    if len(closes)>=200:
        alpha=2/(200+1)
        for value in closes:ema=value if ema is None else alpha*value+(1-alpha)*ema
    latest=closes[-1]
    perf_latest=performance[-1]
    def period_change(days):
        if len(rows)<2:return None
        if not re.match(r"^20\d{2}-\d{2}-\d{2}",rows[-1][0]):return None
        last_date=dt.date.fromisoformat(rows[-1][0][:10])
        cutoff=(last_date-dt.timedelta(days=days)).isoformat()
        if not re.match(r"^20\d{2}-\d{2}-\d{2}",rows[0][0]):return None
        first_date=dt.date.fromisoformat(rows[0][0][:10])
        if first_date>last_date-dt.timedelta(days=days-30):return None
        prior_index=next((i for i,x in enumerate(rows) if x[0][:10]>=cutoff),None)
        if prior_index is None or performance[prior_index]<=0:return None
        return (perf_latest/performance[prior_index]-1)*100
    one=period_change(365)
    five=period_change(365*5)
    recent30=performance[-30:]
    change30=(recent30[-1]/recent30[0]-1)*100 if len(recent30)>=2 and recent30[0]>0 else None
    def drawdown(values):
        peak=None;worst=0.0
        for value in values:
            peak=value if peak is None else max(peak,value)
            if peak:worst=min(worst,(value/peak-1)*100)
        return round(worst,2) if values else None
    recent_year=[]
    if re.match(r"^20\d{2}-\d{2}-\d{2}",rows[-1][0]) and re.match(r"^20\d{2}-\d{2}-\d{2}",rows[0][0]):
        last_date=dt.date.fromisoformat(rows[-1][0][:10])
        first_date=dt.date.fromisoformat(rows[0][0][:10])
        if first_date<=last_date-dt.timedelta(days=335):
            cutoff=(last_date-dt.timedelta(days=365)).isoformat()
            recent_year=[performance[i] for i,x in enumerate(rows) if x[0][:10]>=cutoff]
    cagr5=((1+five/100)**(1/5)-1)*100 if five is not None and five>-100 else None
    result={"ema200":round(ema,4) if ema is not None else None,
            "price_vs_ema200_pct":round((latest/ema-1)*100,2) if ema else None,
            "price_change_30d_pct":round(change30,2) if change30 is not None else None,
            "max_drawdown_30d_pct":drawdown(recent30),
            "price_change_1y_pct":round(one,2) if one is not None else None,
            "price_cagr_5y_pct":round(cagr5,2) if cagr5 is not None else None,
            "max_drawdown_1y_pct":drawdown(recent_year),
            # Deprecated aliases retained for compatibility; UI uses price_* labels.
            "return_30d_pct":round(change30,2) if change30 is not None else None,
            "return_1y_pct":round(one,2) if one is not None else None,
            "return_5y_cagr_pct":round(cagr5,2) if cagr5 is not None else None,
            "observations":len(rows),"performance_basis":basis,
            "corporate_action_adjusted":adjusted_complete,
            "history_basis":"adjusted_close" if adjusted_complete else "raw close; not adjusted for dividends, bonuses or splits"}
    return result


def technical_risk_analysis(bars, current_price=None, fundamental_signal=None):
    """Separate technical/risk module; adjusted prices only when a complete series is supplied."""
    by_date={}
    for bar in bars or []:
        close=num(pick(bar,"close","price")); adjusted=num(pick(bar,"adjusted_close","adj_close"))
        date=str(pick(bar,"date","trade_date","session_date","timestamp") or "")[:10]
        if re.match(r"^20\d{2}-\d{2}-\d{2}$",date) and close is not None and close>0:
            by_date[date]={"date":date,"close":close,"adjusted_close":adjusted}
    rows=[by_date[k] for k in sorted(by_date)]; closes=[x["close"] for x in rows]
    adjusted_complete=bool(rows) and all(x["adjusted_close"] is not None and x["adjusted_close"]>0 for x in rows)
    performance=[x["adjusted_close"] for x in rows] if adjusted_complete else closes[:]
    basis="adjusted_close" if adjusted_complete else ("raw_close_unadjusted" if rows else "unavailable")
    latest=num(current_price) or (closes[-1] if closes else None)
    sma200=sum(closes[-200:])/200 if len(closes)>=200 else None
    distance=((latest/sma200)-1)*100 if latest is not None and sma200 else None
    return30=((performance[-1]/performance[-31])-1)*100 if len(performance)>=31 and performance[-31]>0 else None
    def max_drawdown(values):
        if len(values)<2:return None
        peak=values[0];worst=0.0
        for value in values:
            peak=max(peak,value)
            if peak>0:worst=min(worst,(value/peak-1)*100)
        return round(worst,2)
    mdd_window=performance[-252:] if len(performance)>=252 else performance
    mdd=max_drawdown(mdd_window)
    def annualized_vol(values,sessions):
        if len(values)<sessions+1:return None
        returns=[values[i]/values[i-1]-1 for i in range(len(values)-sessions,len(values)) if values[i-1]>0]
        if len(returns)!=sessions:return None
        mean=sum(returns)/len(returns)
        variance=sum((x-mean)**2 for x in returns)/(len(returns)-1)
        return variance**0.5*(252**0.5)*100
    vol30=annualized_vol(performance,30); vol90=annualized_vol(performance,90)
    selected_vol=vol90 if vol90 is not None else vol30
    vol_category=("Low" if selected_vol<20 else "Moderate" if selected_vol<35 else "High" if selected_vol<55 else "Very High") if selected_vol is not None else None
    components={}
    def add(name,points,maximum):
        if points is not None:components[name]={"points":round(points,2),"max":maximum}
    if distance is not None:
        points=(35 if distance<=15 else 28 if distance<=25 else 20) if distance>=0 else (25 if distance>=-5 else 19 if distance>=-10 else 12 if distance>=-20 else 5)
        add("200_dma_trend",points,35)
    if return30 is not None:
        points=25 if 0<=return30<=10 else 22 if 10<return30<=15 else 18 if 15<return30<=20 else 12 if return30>20 else 15 if return30>=-5 else 8 if return30>=-10 else 3
        add("30_session_momentum",points,25)
    if mdd is not None:
        magnitude=abs(mdd); points=20 if magnitude<=10 else 16 if magnitude<=20 else 12 if magnitude<=30 else 7 if magnitude<=45 else 2
        add("maximum_drawdown",points,20)
    if selected_vol is not None:
        points=20 if selected_vol<20 else 17 if selected_vol<30 else 13 if selected_vol<40 else 8 if selected_vol<55 else 4 if selected_vol<70 else 0
        add("historical_volatility",points,20)
    available=sum(x["max"] for x in components.values())
    score=round(sum(x["points"] for x in components.values())/available*100,1) if available>=45 else None
    above=distance is not None and distance>=0
    overheated=distance is not None and return30 is not None and distance>20 and return30>20
    weak_risk=(mdd is not None and mdd<=-30) or vol_category=="Very High"
    if overheated:timing="Overheated"
    elif weak_risk or (distance is not None and distance<-15 and return30 is not None and return30<-10):timing="Caution"
    elif fundamental_signal in ("HIGH QUALITY CANDIDATE","RESEARCH WATCHLIST") and (not above or (return30 is not None and return30<0)) and not weak_risk:timing="Watchlist"
    elif above and return30 is not None and 0<=return30<=15 and mdd is not None and mdd>-30 and vol_category in ("Low","Moderate"):timing="Favourable"
    else:timing="Caution" if score is not None else "Insufficient history"
    return {
        "current_price":round(latest,4) if latest is not None else None,
        "sma200":round(sma200,4) if sma200 is not None else None,
        "distance_from_sma200_pct":round(distance,2) if distance is not None else None,
        "trend_status":"Above 200 DMA" if above else "Below 200 DMA" if distance is not None else None,
        "return_30_sessions_pct":round(return30,2) if return30 is not None else None,
        "maximum_drawdown_pct":mdd,
        "maximum_drawdown_period":"1Y (252 sessions)" if len(performance)>=252 else f"Available history ({len(performance)} sessions)" if len(performance)>=2 else None,
        "volatility_30d_pct":round(vol30,2) if vol30 is not None else None,
        "volatility_90d_pct":round(vol90,2) if vol90 is not None else None,
        "volatility_category":vol_category,"technical_score":score,
        "technical_score_available_weight":available,"technical_score_components":components,
        "entry_timing":timing,"observations":len(rows),"history_source":None,
        "price_basis":basis,"corporate_action_adjusted":adjusted_complete,
        "timing_warning":("Adjusted-close series used for return, drawdown and volatility calculations." if adjusted_complete else "RAW / UNADJUSTED prices — interpret technical signals cautiously; dividends, bonus issues and splits may distort momentum, drawdown and volatility."),
        "data_note":"Adjusted prices are used only when a complete adjusted-close series exists; raw prices can be distorted by corporate actions.",
        "benchmark_comparison":{"kse100":None,"sector":None,"status":"Unavailable: no reliable aligned free daily benchmark series."}
    }


def cagr(series):
    # Do not skip loss-making years: doing so would manufacture a misleading CAGR.
    vals=[num(x) for x in series if num(x) is not None]
    if len(vals)<2 or any(x<=0 for x in vals):return None
    return ((vals[-1]/vals[0])**(1/(len(vals)-1))-1)*100

def norm_stock(symbol, stock, financials, dividends):
    src={"stock":stock,"financials":financials,"dividends":dividends}
    def m(*keys):return num(deep_find(src,keys))
    # Common ratios from provider; names deliberately explicit to avoid ambiguous calculations.
    f={
      "roe":m("roe","return_on_equity","roe_pct","return_on_equity_pct"),"net_margin":m("net_margin","net_profit_margin","net_margin_pct"),"roa":m("roa","return_on_assets","roa_pct"),
      "revenue_cagr_5y":m("revenue_cagr_5y","sales_growth_5y","revenue_growth_5y","revenue_growth_5y_pct"),"eps_cagr_5y":m("eps_cagr_5y","eps_growth_5y","eps_growth_5y_pct"),
      "positive_eps_years_5y":m("positive_eps_years_5y"),"debt_to_equity":m("debt_to_equity","de_ratio"),
      "interest_coverage":m("interest_coverage","interest_coverage_ratio"),"current_ratio":m("current_ratio"),
      "fcf_positive_years_5y":m("fcf_positive_years_5y","positive_fcf_years_5y"),"fcf_to_net_income":m("fcf_to_net_income","fcf_net_income_ratio"),
      "pe":m("pe","pe_ratio","trailing_pe","pe_ttm"),"pb":m("pb","pb_ratio","price_to_book","pb_mrq"),"ev_ebitda":m("ev_ebitda","ev_to_ebitda"),"dividend_yield":m("dividend_yield","dividend_yield_pct","yield","dividend_yield_ttm"),
      "dividend_years_5y":m("dividend_years_5y","dividend_consistency_5y","years_paid_5y","dividend_years_paid_5y","dividend_consistency_years_5y"),"payout_ratio":m("payout_ratio","dividend_payout_ratio"),
      # Banking-specific metrics; only used for bank sector peer model.
      "capital_adequacy_ratio":m("capital_adequacy_ratio","car","capital_adequacy"),"infection_ratio":m("infection_ratio","non_performing_loans_ratio","npl_ratio"),
      "provision_coverage":m("provision_coverage","coverage_ratio","npl_coverage"),"nim":m("nim","net_interest_margin"),"cost_to_income":m("cost_to_income","cost_income_ratio"),"casa_ratio":m("casa_ratio","casa"),"deposit_growth_5y":m("deposit_growth_5y","deposit_growth") ,
      "gross_margin":m("gross_margin","gross_profit_margin"),"ebitda_margin":m("ebitda_margin","operating_ebitda_margin"),"net_debt_to_ebitda":m("net_debt_to_ebitda","net_debt_ebitda"),"capacity_utilization":m("capacity_utilization","capacity_utilisation"),"production_growth_5y":m("production_growth_5y","production_growth"),"reserve_replacement_ratio":m("reserve_replacement_ratio","reserve_replacement"),"lifting_cost":m("lifting_cost","unit_lifting_cost"),"receivable_days":m("receivable_days","days_sales_outstanding"),"inventory_days":m("inventory_days","days_inventory_outstanding"),"plant_availability":m("plant_availability","plant_availability_factor"),"recurring_revenue_pct":m("recurring_revenue_pct","recurring_revenue"),"export_revenue_pct":m("export_revenue_pct","exports_pct") }
    # Provider commonly returns percentage ratios as fractions (e.g. 0.15 = 15%).
    for key in ("roe","net_margin","roa","revenue_cagr_5y","eps_cagr_5y","dividend_yield","payout_ratio","capital_adequacy_ratio","infection_ratio","provision_coverage","nim","cost_to_income","casa_ratio","gross_margin","ebitda_margin","capacity_utilization","production_growth_5y","reserve_replacement_ratio","plant_availability","recurring_revenue_pct","export_revenue_pct"):
        f[key]=norm_pct(f.get(key))
    # Extract 5-year trends from annual statement rows when provider supplies line-item history.
    annual=rows_from(unwrap(financials))
    def annual_values(names):
        vals=[]
        for row in annual:
            label=str(pick(row,"metric","name","item","title","particulars","account") or "").lower()
            if any(n in label for n in names):
                val=num(pick(row,"value","amount","total","current_year","reported_value"))
                if val is not None: vals.append(val)
        return vals[-6:]
    if f["revenue_cagr_5y"] is None:
        v=annual_values(("revenue","net sales","sales")); f["revenue_cagr_5y"]=cagr(v) if len(v)>=6 else None
    if f["eps_cagr_5y"] is None:
        v=annual_values(("earnings per share","eps")); f["eps_cagr_5y"]=cagr(v) if len(v)>=6 else None
    if f["positive_eps_years_5y"] is None:
        v=annual_values(("earnings per share","eps")); f["positive_eps_years_5y"]=sum(x>0 for x in v[-5:]) if v else None
    # Research-package annual rows use one row per period (period_label, period_type,
    # revenue, net_profit, EPS). Derive only from annual periods with explicit years.
    annual_revenue=annual_metric_map(financials,"revenue")
    annual_eps=annual_metric_map(financials,"eps")
    annual_profit=annual_metric_map(financials,"net_profit")
    annual_gross=annual_metric_map(financials,"gross_profit")
    annual_fcf=annual_metric_map(financials,"free_cash_flow")
    f["revenue_growth_years"]=5 if len(annual_revenue)>=6 else (3 if len(annual_revenue)>=4 else None)
    f["eps_growth_years"]=5 if len(annual_eps)>=6 else (3 if len(annual_eps)>=4 else None)
    if f["revenue_cagr_5y"] is None and len(annual_revenue)>=6:
        f["revenue_cagr_5y"]=cagr(list(annual_revenue.values())[-6:])
    if f["eps_cagr_5y"] is None and len(annual_eps)>=6:
        f["eps_cagr_5y"]=cagr(list(annual_eps.values())[-6:])
    if f.get("revenue_cagr_3y") is None and len(annual_revenue)>=4:
        f["revenue_cagr_3y"]=cagr(list(annual_revenue.values())[-4:])
    if f.get("eps_cagr_3y") is None and len(annual_eps)>=4:
        f["eps_cagr_3y"]=cagr(list(annual_eps.values())[-4:])
    if f["positive_eps_years_5y"] is None and len(annual_eps)>=5:
        f["positive_eps_years_5y"]=sum(v>0 for v in list(annual_eps.values())[-5:])
    if f.get("positive_eps_years_4y") is None and len(annual_eps)>=4:
        f["positive_eps_years_4y"]=sum(v>0 for v in list(annual_eps.values())[-4:])
    common=sorted(set(annual_revenue)&set(annual_profit))
    if common:
        latest=common[-1]
        if f["net_margin"] is None and annual_revenue[latest]>0:
            f["net_margin"]=annual_profit[latest]/annual_revenue[latest]*100
        if f["gross_margin"] is None and latest in annual_gross and annual_revenue[latest]>0:
            f["gross_margin"]=annual_gross[latest]/annual_revenue[latest]*100
    if annual_fcf:
        if f["fcf_positive_years_5y"] is None:
            f["fcf_positive_years_5y"]=sum(v>0 for v in list(annual_fcf.values())[-5:])
        common_fcf=sorted(set(annual_fcf)&set(annual_profit))
        if f["fcf_to_net_income"] is None and common_fcf:
            latest=common_fcf[-1]
            if annual_profit[latest]>0:f["fcf_to_net_income"]=annual_fcf[latest]/annual_profit[latest]
    f.setdefault("revenue_cagr_3y",None);f.setdefault("eps_cagr_3y",None);f.setdefault("positive_eps_years_4y",None)
    # Dividend years are calculated only from explicit dated dividend records.
    divrows=rows_from(unwrap(dividends)); years=set()
    current_year=dt.datetime.now(dt.timezone.utc).year
    for d in divrows:
        date=str(pick(d,"date","ex_date","announcement_date","year","fiscal_year","financial_year") or "")
        match=re.search(r"20\d{2}",date)
        amount=num(pick(d,"amount","cash_amount","dividend","dps","cash_dividend","dividend_per_share","cash_per_share"))
        if match and current_year-4<=int(match.group())<=current_year and amount is not None and amount>0:
            years.add(match.group())
    if years:f["dividend_years_5y"]=len(years)
    sector_relative=find_section(src,("sector_relative",)) or {}
    if f.get("pe_sector_premium_pct") is None:
        f["pe_sector_premium_pct"]=num(pick(sector_relative,"pe_premium_pct"))
    f["sector_median_pe"]=num(pick(sector_relative,"sector_median_pe"))
    f["sector_median_dividend_yield"]=norm_pct(pick(sector_relative,"sector_median_dividend_yield"))
    f["dividend_yield_premium_pct"]=num(pick(sector_relative,"dividend_yield_premium_pct"))
    f["earnings_growth_pct"]=num(pick(sector_relative,"earnings_growth_pct"))
    f["sector_median_earnings_growth_pct"]=num(pick(sector_relative,"sector_median_earnings_growth_pct"))
    f["earnings_growth_gap_pp"]=num(pick(sector_relative,"earnings_growth_gap_pp"))
    return f

# Point bands. Percentages are expressed as percentage points; leverage ratios as multiples.
def pts(v,bands):
    if v is None:return 0,False
    for test,score in bands:
        if test(v):return score,True
    return 0,True
def sector_model(sector):
    # Only actual commercial-bank sectors use bank accounting. Investment/holding
    # companies must not be classified as banks merely because their sector says "investment".
    s=re.sub(r"[^a-z]+"," ",(sector or "").lower()).strip()
    if s in ("commercial banks","commercial banking"):return "bank"
    if "investment" in s or "securities" in s or "inv banks" in s or "inv cos" in s:return "investment_company"
    return "non_bank"
def score(row):
    f=row["fundamentals"]; model=sector_model(row.get("sector"))
    if model=="investment_company":
        row.update(score=None,raw_score=None,available_weight=None,coverage_pct=None,ranking_eligible=False,score_breakdown={},metric_details={},group_coverage={},core_evidence_gaps=["specialist model"],core_evidence_complete=False,peer_model="Investment / holding company — specialist model required")
        row["signal"]="MANUAL REVIEW"
        row["ranking_block_reason"]="Specialist investment / holding-company model required; not ranked with industrial-company ratios."
        return
    bank=model=="bank"
    if bank:
        # Banks are not assessed with industrial debt/equity, current ratio or FCF tests.
        specs={"profitability":{"roe":(10,[(lambda x:x>=20,10),(lambda x:x>=15,8),(lambda x:x>=10,5),(lambda x:x>=5,2)]),"nim":(5,[(lambda x:x>=5,5),(lambda x:x>=4,4),(lambda x:x>=3,2)]),"roa":(5,[(lambda x:x>=2,5),(lambda x:x>=1.5,4),(lambda x:x>=1,2)])},
        "growth":{"revenue_cagr_5y":(10,[(lambda x:x>=15,10),(lambda x:x>=10,7),(lambda x:x>=5,4),(lambda x:x>0,1)]),"eps_cagr_5y":(10,[(lambda x:x>=15,10),(lambda x:x>=10,7),(lambda x:x>=5,4),(lambda x:x>0,1)])},
        "balance_sheet_asset_quality":{"capital_adequacy_ratio":(10,[(lambda x:x>=20,10),(lambda x:x>=17,8),(lambda x:x>=14,5),(lambda x:x>=11,2)]),"infection_ratio":(5,[(lambda x:x<=2,5),(lambda x:x<=4,4),(lambda x:x<=6,2)]),"provision_coverage":(5,[(lambda x:x>=100,5),(lambda x:x>=80,4),(lambda x:x>=60,2)])},
        "efficiency_and_deposits":{"cost_to_income":(7,[(lambda x:x<=40,7),(lambda x:x<=50,5),(lambda x:x<=60,3)]),"casa_ratio":(4,[(lambda x:x>=60,4),(lambda x:x>=50,3),(lambda x:x>=40,1)]),"deposit_growth_5y":(4,[(lambda x:x>=15,4),(lambda x:x>=10,3),(lambda x:x>0,1)])},
        "valuation":{"pe":(8,[(lambda x:0<x<=8,8),(lambda x:0<x<=12,6),(lambda x:0<x<=16,3)]),"pb":(4,[(lambda x:0<x<=1.2,4),(lambda x:0<x<=1.8,3),(lambda x:0<x<=2.5,1)]),"dividend_yield":(3,[(lambda x:x>=6,3),(lambda x:x>=3,2),(lambda x:x>0,1)])},
        "shareholder_returns":{"dividend_years_5y":(6,[(lambda x:x>=5,6),(lambda x:x>=4,5),(lambda x:x>=3,3),(lambda x:x>=1,1)]),"payout_ratio":(4,[(lambda x:0<x<=60,4),(lambda x:0<x<=80,3),(lambda x:0<x<=100,1)])}}
    else:
        specs={"profitability":{"roe":(10,[(lambda x:x>=20,10),(lambda x:x>=15,8),(lambda x:x>=10,5),(lambda x:x>=5,2)]),"net_margin":(5,[(lambda x:x>=15,5),(lambda x:x>=10,4),(lambda x:x>=5,2)]),"roa":(5,[(lambda x:x>=10,5),(lambda x:x>=6,4),(lambda x:x>=3,2)])},
        "growth":{"revenue_cagr_5y":(7,[(lambda x:x>=15,7),(lambda x:x>=10,5),(lambda x:x>=5,3),(lambda x:x>0,1)]),"eps_cagr_5y":(8,[(lambda x:x>=15,8),(lambda x:x>=10,6),(lambda x:x>=5,3),(lambda x:x>0,1)]),"positive_eps_years_5y":(5,[(lambda x:x>=5,5),(lambda x:x>=4,4),(lambda x:x>=3,2)])},
        "balance_sheet":{"debt_to_equity":(8,[(lambda x:x<=.3,8),(lambda x:x<=.6,6),(lambda x:x<=1,4),(lambda x:x<=1.5,2)]),"interest_coverage":(6,[(lambda x:x>=8,6),(lambda x:x>=5,5),(lambda x:x>=3,3),(lambda x:x>=1.5,1)]),"current_ratio":(6,[(lambda x:x>=2,6),(lambda x:x>=1.5,5),(lambda x:x>=1.2,3),(lambda x:x>=1,1)])},
        "cash_flow":{"fcf_positive_years_5y":(8,[(lambda x:x>=5,8),(lambda x:x>=4,6),(lambda x:x>=3,3),(lambda x:x>=1,1)]),"fcf_to_net_income":(7,[(lambda x:x>=1,7),(lambda x:x>=.8,6),(lambda x:x>=.5,4),(lambda x:x>0,2)])},
        "valuation":{"pe":(8,[(lambda x:0<x<=12,8),(lambda x:0<x<=16,6),(lambda x:0<x<=22,3)]),"pb":(4,[(lambda x:0<x<=1.5,4),(lambda x:0<x<=2.5,3),(lambda x:0<x<=4,1)]),"ev_ebitda":(3,[(lambda x:0<x<=6,3),(lambda x:0<x<=9,2),(lambda x:0<x<=12,1)])},
        "dividends":{"dividend_years_5y":(4,[(lambda x:x>=5,4),(lambda x:x>=4,3),(lambda x:x>=3,2),(lambda x:x>=1,1)]),"payout_ratio":(3,[(lambda x:0<x<=60,3),(lambda x:0<x<=80,2),(lambda x:0<x<=100,1)]),"dividend_yield":(3,[(lambda x:x>=6,3),(lambda x:x>=3,2),(lambda x:x>0,1)])}}
    # Prefer peer-relative P/E when the provider supplies a same-sector median;
    # otherwise retain the absolute P/E bands.
    valuation_specs=specs.get("valuation",{})
    if f.get("pe_sector_premium_pct") is not None and "pe" in valuation_specs:
        pe_weight=valuation_specs.pop("pe")[0]
        valuation_specs["pe_sector_premium_pct"]=(pe_weight,[(lambda x:x<=-20,pe_weight),(lambda x:x<=-10,pe_weight*0.75),(lambda x:x<=0,pe_weight*0.625),(lambda x:x<=10,pe_weight*0.5),(lambda x:x<=25,pe_weight*0.25)])
    # Prefer true 5Y observations; when the provider has only FY2022–FY2025,
    # use clearly labelled 3Y CAGRs and four-year EPS consistency with slightly
    # lower growth weights. Never relabel a 3Y result as a 5Y result.
    growth={}
    if f.get("revenue_cagr_5y") is not None:
        growth["revenue_cagr_5y"]=(8,[(lambda x:x>=15,8),(lambda x:x>=10,6),(lambda x:x>=5,4),(lambda x:x>0,1)])
    elif f.get("revenue_cagr_3y") is not None:
        growth["revenue_cagr_3y"]=(7,[(lambda x:x>=20,7),(lambda x:x>=12,5),(lambda x:x>=5,3),(lambda x:x>0,1)])
    if f.get("eps_cagr_5y") is not None:
        growth["eps_cagr_5y"]=(8,[(lambda x:x>=15,8),(lambda x:x>=10,6),(lambda x:x>=5,4),(lambda x:x>0,1)])
    elif f.get("eps_cagr_3y") is not None:
        growth["eps_cagr_3y"]=(7,[(lambda x:x>=20,7),(lambda x:x>=12,5),(lambda x:x>=5,3),(lambda x:x>0,1)])
    if f.get("positive_eps_years_5y") is not None:
        growth["positive_eps_years_5y"]=(4,[(lambda x:x>=5,4),(lambda x:x>=4,3),(lambda x:x>=3,2)])
    elif f.get("positive_eps_years_4y") is not None:
        growth["positive_eps_years_4y"]=(6,[(lambda x:x>=4,6),(lambda x:x>=3,4),(lambda x:x>=2,2)])
    specs["growth"]=growth
    earned=available=0; breakdown={}; details={}
    for group,items in specs.items():
        g=0
        for key,(weight,bands) in items.items():
            p,known=pts(f.get(key),bands);earned+=p;g+=p
            if known:available+=weight
            details[key]={"points":p,"max":weight,"available":known}
        breakdown[group]=round(g,1)
    coverage=round(available,1)
    quality_score=round((earned/available)*100,1) if available>0 else None
    # A high normalized score is not enough: key financial dimensions must
    # each have at least 25% of their model weight represented by actual data.
    core_groups=(["profitability","growth","balance_sheet_asset_quality","efficiency_and_deposits","valuation"]
                 if bank else ["profitability","growth","balance_sheet","cash_flow","valuation"])
    group_coverage={}
    for group,items in specs.items():
        group_max=sum(weight for weight,_ in items.values())
        group_available=sum(details[key]["max"] for key in items if details[key]["available"])
        group_coverage[group]=round(group_available/group_max*100,1) if group_max else 0.0
    evidence_gaps=[group for group in core_groups if group_coverage.get(group,0)<25]
    core_evidence_complete=not evidence_gaps
    row.update(score=quality_score,raw_score=round(earned,1),available_weight=coverage,coverage_pct=coverage,ranking_eligible=quality_score is not None,score_breakdown=breakdown,metric_details=details,peer_model="Bank-specific" if bank else "Non-bank industrial/general",group_coverage=group_coverage,core_evidence_gaps=evidence_gaps,core_evidence_complete=core_evidence_complete)
    row["data_confidence"]="STRONG" if coverage>=70 and core_evidence_complete else ("MODERATE" if coverage>=40 and core_evidence_complete else ("LIMITED" if coverage>0 else "NO SCORED METRICS"))
    if quality_score is None:
        row["signal"]="MANUAL REVIEW"
        row["ranking_block_reason"]="No scored fundamental metrics are available yet."
    elif coverage<40 or not core_evidence_complete:
        # Retain the score for discovery, but do not label incomplete evidence
        # as a quality candidate or normal research watchlist.
        row["signal"]="LIMITED DATA WATCH"
        row["ranking_block_reason"]="Core evidence gaps: "+", ".join(evidence_gaps) if evidence_gaps else "Fundamental metric coverage is below 40%."
    else:
        row["signal"]="HIGH QUALITY CANDIDATE" if quality_score>=75 else ("RESEARCH WATCHLIST" if quality_score>=55 else "WEAK / NOT QUALIFIED")


def build_data_audit(stocks):
    """Summarize coverage using only metrics applicable to each company's scoring model."""
    buckets={"0-39%":0,"40-59%":0,"60-69%":0,"70%+":0}
    models={}
    coverage=[]
    for row in stocks:
        cov=row.get("coverage_pct")
        if isinstance(cov,(int,float)):
            coverage.append(float(cov))
            if cov < 40: buckets["0-39%"]+=1
            elif cov < 60: buckets["40-59%"]+=1
            elif cov < 70: buckets["60-69%"]+=1
            else: buckets["70%+"]+=1
        model=row.get("peer_model") or "Unclassified"
        entry=models.setdefault(model,{"companies":0,"metrics":{}})
        entry["companies"]+=1
        for key,detail in (row.get("metric_details") or {}).items():
            metric=entry["metrics"].setdefault(key,{"applicable":0,"available":0})
            metric["applicable"]+=1
            if detail.get("available"): metric["available"]+=1
    model_output=[]
    for name,entry in sorted(models.items()):
        metrics=[]
        for key,counts in entry["metrics"].items():
            applicable=counts["applicable"]
            metrics.append({"metric":key,"applicable":applicable,"available":counts["available"],
                            "coverage_pct":round(counts["available"]/applicable*100,1) if applicable else None})
        metrics.sort(key=lambda x:(x["coverage_pct"] if x["coverage_pct"] is not None else 101,x["metric"]))
        model_output.append({"model":name,"companies":entry["companies"],"metrics":metrics})
    return {"company_count":len(stocks),"average_coverage_pct":round(sum(coverage)/len(coverage),1) if coverage else 0,
            "ranking_eligible":sum(bool(x.get("ranking_eligible")) for x in stocks),
            "coverage_buckets":buckets,"models":model_output}



# Optional secondary filing dataset. Kept separate from primary fundamentals and scoring.
SECONDARY_FACTS_URL = "https://raw.githubusercontent.com/wasayijaz/psx-financials/main/data/facts.csv"
SECONDARY_DATASET_URL = "https://github.com/wasayijaz/psx-financials"
SECONDARY_LICENSE = "CC BY 4.0 compilation attribution; underlying issuer/PSX filings retain their own rights"
SECONDARY_STATUS_PRIORITY = {"admitted_checked": 2, "collected_checked": 1}

def parse_secondary_facts(csv_text, symbols, max_years=6):
    """Parse source-linked annual facts without mixing bases or changing primary scores."""
    allowed = {str(x).upper() for x in symbols}
    grouped = {}
    reader = csv.DictReader(io.StringIO(csv_text))
    required = {"symbol", "statement", "line_item", "period_end", "period_type",
                "fiscal_year", "basis", "value", "unit", "status", "source_url"}
    if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
        raise ValueError("Secondary facts CSV schema is missing required columns")
    for raw in reader:
        symbol = str(raw.get("symbol") or "").upper()
        if symbol not in allowed or str(raw.get("period_type") or "").lower() != "annual":
            continue
        try:
            year = int(raw.get("fiscal_year") or str(raw.get("period_end") or "")[:4])
            value = float(str(raw.get("value") or "").replace(",", ""))
        except (TypeError, ValueError):
            continue
        if not (1900 <= year <= 2100) or not raw.get("line_item") or not raw.get("basis"):
            continue
        basis = str(raw["basis"]).lower()
        key = (symbol, basis, str(raw.get("period_end") or ""), str(raw.get("statement") or ""),
               str(raw.get("line_item") or ""))
        row = {
            "statement": str(raw.get("statement") or ""),
            "line_item": str(raw.get("line_item") or ""),
            "reported_label": str(raw.get("reported_label") or raw.get("line_item") or ""),
            "period_end": str(raw.get("period_end") or ""),
            "fiscal_year": year,
            "basis": basis,
            "value": value,
            "unit": str(raw.get("unit") or ""),
            "currency": str(raw.get("currency") or ""),
            "status": str(raw.get("status") or "unverified"),
            "checks_passed": str(raw.get("checks_passed") or ""),
            "document_id": str(raw.get("document_id") or ""),
            "source_url": str(raw.get("source_url") or ""),
            "page": str(raw.get("page") or ""),
            "published_on": str(raw.get("published_on") or ""),
            "retrieved_on": str(raw.get("retrieved_on") or "")
        }
        previous = grouped.setdefault(symbol, {}).setdefault(basis, {}).get(key)
        if previous is None or SECONDARY_STATUS_PRIORITY.get(row["status"], 0) > SECONDARY_STATUS_PRIORITY.get(previous["status"], 0):
            grouped[symbol][basis][key] = row
        elif (SECONDARY_STATUS_PRIORITY.get(row["status"], 0) ==
              SECONDARY_STATUS_PRIORITY.get(previous["status"], 0) and
              row["value"] != previous["value"]):
            # Same-period, same-tier conflicting transcriptions must never be
            # resolved by CSV row order. Keep the conflict visible and exclude it.
            previous["conflict"] = True
            previous["conflicting_values"] = sorted({previous["value"], row["value"]})

    companies = {}
    total_records = 0
    for symbol in sorted(allowed):
        basis_groups = grouped.get(symbol, {})
        candidates = []
        for basis, facts in basis_groups.items():
            years = {v["fiscal_year"] for v in facts.values()}
            latest = max(years) if years else 0
            priority = 1 if basis == "consolidated" else 0
            candidates.append((len(years), latest, priority, basis, facts))
        if not candidates:
            companies[symbol] = {"status": "no_data", "basis": None, "years_available": [],
                                 "latest_period": None, "record_count": 0, "records": []}
            continue
        _, _, _, basis, facts = max(candidates, key=lambda x: (x[0], x[1], x[2]))
        all_years = sorted({v["fiscal_year"] for v in facts.values()}, reverse=True)
        selected_years = set(all_years[:max_years])
        records = [v for v in facts.values() if v["fiscal_year"] in selected_years]
        records.sort(key=lambda x: (x["fiscal_year"], x["statement"], x["line_item"]))
        total_records += len(records)
        companies[symbol] = {
            "status": "available", "basis": basis, "years_available": sorted(selected_years),
            "latest_period": max((x["period_end"] for x in records), default=None),
            "record_count": len(records), "records": records
        }
    available = sum(x["status"] == "available" for x in companies.values())
    return {"source": SECONDARY_DATASET_URL, "facts_url": SECONDARY_FACTS_URL,
            "license_note": SECONDARY_LICENSE, "status": "available",
            "available_companies": available, "company_count": len(allowed),
            "record_count": total_records, "companies": companies}



SECONDARY_ACCEPTED_STATUSES = {"admitted_checked", "collected_checked"}
SECONDARY_OFFICIAL_PREFIX = "https://dps.psx.com.pk/download/document/"

# Material consolidation-perimeter changes make selected cross-period ratios
# non-comparable even when each source fact is individually admitted-checked.
# MLCF obtained control of Pioneer Cement on 2026-02-20; FY2026 consolidated
# results therefore include a newly consolidated subsidiary, unlike FY2025.
# Evidence: https://dps.psx.com.pk/download/document/270820.pdf
NON_COMPARABLE_PERIOD_EVENTS = {
    "MLCF": {
        2026: {
            "reason": "Pioneer Cement became a consolidated subsidiary on 2026-02-20; FY2026 group assets and earnings are not directly comparable with FY2025.",
            "source_url": "https://dps.psx.com.pk/download/document/270820.pdf",
            "affected_metrics": {
                "roe", "roa", "revenue_cagr_3y", "revenue_cagr_5y",
                "eps_cagr_3y", "eps_cagr_5y"
            }
        }
    }
}

def derive_fundamentals_from_secondary(company, symbol=None):
    """Derive ratios only from unambiguous, same-period, same-basis annual filing facts."""
    if not isinstance(company, dict) or company.get("status") != "available":
        return {"basis": None, "values": {}, "scoring_values": {}, "details": {},
                "status": "no_verified_facts", "data_quality_warnings": []}
    basis = str(company.get("basis") or "").lower()
    if basis not in ("consolidated", "standalone"):
        return {"basis": basis or None, "values": {}, "scoring_values": {}, "details": {},
                "status": "unsupported_basis", "data_quality_warnings": []}

    candidates = {}
    periods_by_year = {}
    for record in company.get("records", []):
        if not isinstance(record, dict) or record.get("conflict"):
            continue
        if str(record.get("basis") or "").lower() != basis:
            continue
        if str(record.get("status") or "").lower() not in SECONDARY_ACCEPTED_STATUSES:
            continue
        if not str(record.get("source_url") or "").startswith(SECONDARY_OFFICIAL_PREFIX):
            continue
        unit = str(record.get("unit") or "").strip().upper().replace(" ", "")
        if unit not in ("PKR", "PKR/SHARE"):
            continue
        currency = str(record.get("currency") or "").strip().upper()
        if currency and currency not in ("PKR", "RS", "RUPEE", "RUPEES"):
            continue
        try:
            year = int(record.get("fiscal_year"))
            value = float(record.get("value"))
            period_end = dt.date.fromisoformat(str(record.get("period_end") or "")[:10])
        except (TypeError, ValueError):
            continue
        if not 1990 <= year <= 2100 or not __import__("math").isfinite(value):
            continue
        statement = str(record.get("statement") or "").lower()
        line = str(record.get("line_item") or "").lower()
        if not statement or not line:
            continue
        periods_by_year.setdefault(year, set()).add(period_end.isoformat())
        candidates.setdefault(year, {}).setdefault(statement, {})[line] = record

    # A fiscal-year label alone is not enough: annual rows for the same FY must
    # refer to one and only one reporting date across all three statements.
    ambiguous_years = sorted(y for y, dates in periods_by_year.items() if len(dates) != 1)
    annual = {y: rows for y, rows in candidates.items() if y not in set(ambiguous_years)}
    years = sorted(annual)
    period_dates = {
        y: dt.date.fromisoformat(next(iter(periods_by_year[y])))
        for y in years
    }
    warnings = ([f"FY {y} excluded: conflicting annual period_end dates {sorted(periods_by_year[y])}."
                 for y in ambiguous_years])

    def fact(year, statement, *lines):
        section = annual.get(year, {}).get(statement, {})
        for line in lines:
            record = section.get(line)
            if record is not None:
                return record
        return None

    def value(year, statement, *lines):
        record = fact(year, statement, *lines)
        return num(record.get("value")) if record else None

    def period_aligned(years_used):
        dates = [period_dates.get(y) for y in years_used]
        return all(d is not None for d in dates) and len({(d.month, d.day) for d in dates}) == 1

    def source_fact(record):
        return {
            "fiscal_year": record.get("fiscal_year"),
            "period_end": record.get("period_end"),
            "statement": record.get("statement"),
            "line_item": record.get("line_item"),
            "reported_label": record.get("reported_label"),
            "value": record.get("value"),
            "unit": record.get("unit"),
            "currency": record.get("currency"),
            "source_url": record.get("source_url"),
            "page": record.get("page"),
            "document_id": record.get("document_id"),
            "status": record.get("status")
        }

    values = {}
    scoring_values = {}
    details = {}
    symbol = str(symbol or company.get("symbol") or "").upper()
    event_warnings = []
    for year, event in NON_COMPARABLE_PERIOD_EVENTS.get(symbol, {}).items():
        if year in years:
            event_warnings.append(f"FY {year} comparability warning: {event['reason']} Source: {event['source_url']}")

    def put(key, result, years_used, formula, records):
        if result is None or not isinstance(result, (int, float)) or not __import__("math").isfinite(result):
            return
        unique = []
        seen = set()
        for record in records:
            if record is not None:
                ident = (record.get("fiscal_year"), record.get("period_end"),
                         record.get("statement"), record.get("line_item"),
                         record.get("source_url"), record.get("page"))
                if ident not in seen:
                    seen.add(ident)
                    unique.append(record)
        source_facts = [source_fact(x) for x in unique]
        values[key] = round(float(result), 4)
        # Only the upstream admitted-check tier may affect score coverage.
        blocked_events = [
            event for event_year, event in NON_COMPARABLE_PERIOD_EVENTS.get(symbol, {}).items()
            if event_year in years_used and key in event["affected_metrics"]
        ]
        all_admitted = bool(source_facts) and all(
            str(item.get("status") or "").lower() == "admitted_checked"
            for item in source_facts
        )
        scoring_eligible = all_admitted and not blocked_events
        if scoring_eligible:
            scoring_values[key] = values[key]
        if blocked_events:
            confidence_note = "Display only: a material consolidation-perimeter change makes these fiscal years non-comparable for this metric. " + " ".join(x["reason"] for x in blocked_events)
        elif scoring_eligible:
            confidence_note = "Admitted-check tier; still verify the original filing."
        else:
            confidence_note = "Display only: at least one source fact is collected_checked; structural/source checks are not independent audit assurance."
        details[key] = {
            "value": values[key], "formula": formula,
            "fiscal_years": list(years_used), "basis": basis,
            "scoring_eligible": scoring_eligible,
            "confidence_note": confidence_note,
            "comparability_events": [
                {"reason": x["reason"], "source_url": x["source_url"]}
                for x in blocked_events
            ],
            "source_facts": source_facts
        }

    # Average-balance ratios: profit is from the latest year; only opening/closing
    # balance-sheet values are used for the denominator.
    for year in reversed(years):
        prior = year - 1
        if prior not in annual or not period_aligned([prior, year]):
            continue
        pat_rec = fact(year, "income_statement", "profit_after_tax")
        equity_now_rec = fact(year, "balance_sheet", "total_equity")
        equity_prev_rec = fact(prior, "balance_sheet", "total_equity")
        pat = num(pat_rec.get("value")) if pat_rec else None
        equity_now = num(equity_now_rec.get("value")) if equity_now_rec else None
        equity_prev = num(equity_prev_rec.get("value")) if equity_prev_rec else None
        if pat is not None and equity_now is not None and equity_prev is not None and equity_now + equity_prev > 0:
            put("roe", pat / ((equity_now + equity_prev) / 2) * 100, [prior, year],
                "profit_after_tax (current FY) / average(opening and closing total_equity) × 100",
                [pat_rec, equity_now_rec, equity_prev_rec])
            break

    for year in reversed(years):
        prior = year - 1
        if prior not in annual or not period_aligned([prior, year]):
            continue
        pat_rec = fact(year, "income_statement", "profit_after_tax")
        assets_now_rec = fact(year, "balance_sheet", "total_assets")
        assets_prev_rec = fact(prior, "balance_sheet", "total_assets")
        pat = num(pat_rec.get("value")) if pat_rec else None
        assets_now = num(assets_now_rec.get("value")) if assets_now_rec else None
        assets_prev = num(assets_prev_rec.get("value")) if assets_prev_rec else None
        if pat is not None and assets_now is not None and assets_prev is not None and assets_now + assets_prev > 0:
            put("roa", pat / ((assets_now + assets_prev) / 2) * 100, [prior, year],
                "profit_after_tax (current FY) / average(opening and closing total_assets) × 100",
                [pat_rec, assets_now_rec, assets_prev_rec])
            break

    for year in reversed(years):
        ca_rec = fact(year, "balance_sheet", "total_current_assets")
        cl_rec = fact(year, "balance_sheet", "total_current_liabilities", "current_liabilities")
        ca = num(ca_rec.get("value")) if ca_rec else None
        cl = num(cl_rec.get("value")) if cl_rec else None
        if ca is not None and cl is not None and cl > 0:
            put("current_ratio", ca / cl, [year],
                "total_current_assets / total_current_liabilities", [ca_rec, cl_rec])
            break

    for year in reversed(years):
        short_rec = fact(year, "balance_sheet", "short_term_borrowings", "short_term_debt")
        long_rec = fact(year, "balance_sheet", "long_term_borrowings", "long_term_debt")
        equity_rec = fact(year, "balance_sheet", "total_equity")
        short_debt = num(short_rec.get("value")) if short_rec else None
        long_debt = num(long_rec.get("value")) if long_rec else None
        equity = num(equity_rec.get("value")) if equity_rec else None
        if short_debt is not None and long_debt is not None and equity is not None and equity > 0:
            put("debt_to_equity", (max(0, short_debt) + max(0, long_debt)) / equity, [year],
                "(short_term_borrowings + long_term_borrowings) / total_equity; lease liabilities may be excluded",
                [short_rec, long_rec, equity_rec])
            break

    # Interest coverage uses reported operating profit / EBIT, not PBT plus finance cost.
    for year in reversed(years):
        op_rec = fact(year, "income_statement",
                      "operating_profit", "profit_from_operations", "operating_income", "ebit")
        finance_rec = fact(year, "income_statement", "finance_cost")
        operating_profit = num(op_rec.get("value")) if op_rec else None
        finance_cost = num(finance_rec.get("value")) if finance_rec else None
        if operating_profit is not None and finance_cost is not None and abs(finance_cost) > 0:
            put("interest_coverage", operating_profit / abs(finance_cost), [year],
                "reported operating_profit / absolute(finance_cost expense)",
                [op_rec, finance_rec])
            break

    fcf_by_year = {}
    fcf_records = {}
    for year in years:
        cfo_rec = fact(year, "cash_flow", "operating_cash_flow", "net_cash_from_operating_activities")
        capex_rec = fact(year, "cash_flow", "capital_expenditure", "purchase_of_property_plant_equipment")
        cfo = num(cfo_rec.get("value")) if cfo_rec else None
        capex = num(capex_rec.get("value")) if capex_rec else None
        if cfo is not None and capex is not None:
            fcf_by_year[year] = cfo - abs(capex)
            fcf_records[year] = [cfo_rec, capex_rec]
    if fcf_by_year:
        latest_fcf_year = max(fcf_by_year)
        pat_rec = fact(latest_fcf_year, "income_statement", "profit_after_tax")
        pat = num(pat_rec.get("value")) if pat_rec else None
        if pat is not None and pat > 0:
            put("fcf_to_net_income", fcf_by_year[latest_fcf_year] / pat,
                [latest_fcf_year], "(operating_cash_flow - absolute(capital_expenditure)) / profit_after_tax",
                fcf_records[latest_fcf_year] + [pat_rec])
        last5 = list(range(latest_fcf_year - 4, latest_fcf_year + 1))
        if all(y in fcf_by_year for y in last5) and period_aligned(last5):
            all_inputs = [r for y in last5 for r in fcf_records[y]]
            put("fcf_positive_years_5y", sum(fcf_by_year[y] > 0 for y in last5), last5,
                "count of positive annual free cash flow years in five consecutive fiscal years",
                all_inputs)

    # Growth is comparable only when all annual observations are consecutive and
    # each fiscal year ends on the same month/day (avoids changed year-end periods).
    for field, line in (("revenue", "revenue"), ("eps", "basic_eps")):
        series = [(y, fact(y, "income_statement", line)) for y in years]
        series = [(y, rec) for y, rec in series if rec is not None]
        for horizon, intervals in ((5, 5), (3, 3)):
            needed = intervals + 1
            if len(series) >= needed:
                tail = series[-needed:]
                tail_years = [y for y, _ in tail]
                if (all(tail_years[i] + 1 == tail_years[i+1] for i in range(len(tail)-1))
                    and period_aligned(tail_years)):
                    growth = cagr([num(rec.get("value")) for _, rec in tail])
                    key = f"{field}_cagr_{horizon}y"
                    if growth is not None:
                        put(key, growth, tail_years,
                            f"{line} CAGR across {intervals} consecutive annual intervals",
                            [rec for _, rec in tail])
                        break

    eps_series = [(y, fact(y, "income_statement", "basic_eps")) for y in years]
    eps_series = [(y, rec) for y, rec in eps_series if rec is not None]
    for horizon in (5, 4):
        tail = eps_series[-horizon:] if len(eps_series) >= horizon else []
        tail_years = [y for y, _ in tail]
        if (len(tail) == horizon
            and all(tail_years[i] + 1 == tail_years[i+1] for i in range(horizon-1))
            and period_aligned(tail_years)):
            put(f"positive_eps_years_{horizon}y",
                sum(num(rec.get("value")) > 0 for _, rec in tail),
                tail_years,
                f"count of positive basic EPS values in {horizon} consecutive fiscal years",
                [rec for _, rec in tail])

    return {
        "basis": basis, "values": values, "scoring_values": scoring_values,
        "details": details,
        "status": "derived" if values else "no_derivable_metrics",
        "years_available": years,
        "excluded_ambiguous_period_years": ambiguous_years,
        "data_quality_warnings": warnings + event_warnings
    }

def load_secondary_financials(symbols):
    """Download the public CSV once per refresh; failure never blocks primary data."""
    try:
        response = S.get(SECONDARY_FACTS_URL, timeout=45)
        response.raise_for_status()
        result = parse_secondary_facts(response.text, symbols)
        result["retrieved_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        return result
    except Exception as exc:
        return {"source": SECONDARY_DATASET_URL, "facts_url": SECONDARY_FACTS_URL,
                "license_note": SECONDARY_LICENSE, "status": "unavailable",
                "error": str(exc)[:300], "available_companies": 0,
                "company_count": len(symbols), "record_count": 0,
                "retrieved_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "companies": {str(x).upper(): {"status": "unavailable", "basis": None,
                    "years_available": [], "latest_period": None, "record_count": 0, "records": []}
                    for x in symbols}}



# Additional public-source integrations. Each source remains separately labelled.
PSXDATA_BASE = "https://psxdata-api.fastapicloud.dev"
PSXDATA_DOCS = "https://psxdata.mintlify.app"
SUPERX_BASE = "https://superx.pk/stocks"
OPENDOORS_URL = "https://opendoors.pk/financials/"

class _TableReader(__import__("html.parser", fromlist=["HTMLParser"]).HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables=[]; self._table_depth=0; self._rows=[]; self._row=None; self._cell=None
    def handle_starttag(self, tag, attrs):
        if tag=="table":
            if self._table_depth==0:self._rows=[]
            self._table_depth+=1
        elif self._table_depth and tag=="tr":
            if self._table_depth==1:self._row=[]
        elif self._table_depth and tag in ("td","th"):
            if self._table_depth==1:self._cell=[]
    def handle_data(self, data):
        if self._cell is not None:self._cell.append(data)
    def handle_endtag(self, tag):
        if tag in ("td","th") and self._cell is not None:
            if self._row is not None:self._row.append(" ".join(" ".join(self._cell).split()))
            self._cell=None
        elif tag=="tr" and self._row is not None:
            if any(x.strip() for x in self._row):self._rows.append(self._row)
            self._row=None
        elif tag=="table" and self._table_depth:
            self._table_depth-=1
            if self._table_depth==0 and self._rows:self.tables.append(self._rows)

def _html_tables(source):
    parser=_TableReader()
    parser.feed(source or "")
    return parser.tables

def _clean_header(value):
    return re.sub(r"[^a-z0-9]+"," ",str(value or "").lower()).strip()

def _display_number(value):
    """Parse a displayed amount while retaining original text in the record."""
    if value is None:return None
    s=str(value).strip().replace(",","")
    if not s or s in ("—","-","–","N/A","n/a"):return None
    negative=s.startswith("(") and s.endswith(")")
    s=s.strip("()").replace("Rs.","").replace("Rs","").replace("PKR","").strip()
    scale=1.0
    low=s.lower()
    for token,mult in (("billion",1e9),(" bn",1e9),("million",1e6),(" mn",1e6),("crore",1e7),("lakh",1e5)):
        if token in low:
            scale=mult;s=re.sub(re.escape(token),"",s,flags=re.I).strip();break
    s=s.replace("%","").replace("x","").strip()
    match=re.search(r"[-+]?\d+(?:\.\d+)?",s)
    if not match:return None
    try:
        n=float(match.group())*scale
        return -n if negative else n
    except Exception:return None

def parse_open_doors_financials(html_text,symbols):
    """Parse the public Key Financials table; absolute amounts keep the site's unspecified unit."""
    allowed={str(x).upper() for x in symbols}; grouped={s:[] for s in allowed}
    for table in _html_tables(html_text):
        if not table:continue
        header_index=None;headers=[]
        for i,row in enumerate(table[:4]):
            normalized=[_clean_header(x) for x in row]
            joined=" ".join(normalized)
            if "symbol" in normalized and "year" in normalized and "sales" in normalized and "equity" in normalized:
                header_index=i;headers=normalized;break
        if header_index is None:continue
        for cells in table[header_index+1:]:
            if len(cells)<len(headers):continue
            raw=dict(zip(headers,cells));symbol=str(raw.get("symbol","")).strip().upper()
            if symbol not in allowed:continue
            year_num=_display_number(raw.get("year"))
            if year_num is None:continue
            year=int(year_num)
            if year<1990 or year>2100:continue
            record={"fiscal_year":year,"period_end":raw.get("year end"),
                    "basis":"not stated by source","unit":"source unit not stated on page",
                    "source":"Open Doors for All — public Key Financials",
                    "source_url":OPENDOORS_URL,"status":"source-published; not independently reconciled",
                    "raw":{},"values":{}}
            for key in ("share capital","face value","shares","equity","assets","sales","interest ex","ebt","net income","eps","dividend"):
                if key in raw:
                    record["raw"][key]=raw[key]
                    record["values"][key.replace(" ","_")]=_display_number(raw[key])
            grouped[symbol].append(record)
    for symbol in grouped:
        grouped[symbol].sort(key=lambda x:x["fiscal_year"],reverse=True)
    available=sum(bool(v) for v in grouped.values())
    return {"source":"Open Doors for All","url":OPENDOORS_URL,"status":"available" if available else "no_data",
            "available_companies":available,"company_count":len(allowed),
            "record_count":sum(len(v) for v in grouped.values()),"companies":grouped}

def load_open_doors_financials(symbols,names_by_symbol=None):
    """Use each company's public profile page; the global table is only a short first-page preview."""
    names_by_symbol=names_by_symbol or {}
    companies={str(s).upper():[] for s in symbols};errors=[];consecutive_failures=0
    from urllib.parse import quote_plus
    for i,symbol in enumerate(symbols):
        name=str(names_by_symbol.get(str(symbol).upper()) or symbol).strip()
        company_query=name+"- OpenDoors.Pk"
        url="https://opendoors.pk/company-profiles/?c="+quote_plus(company_query)+"&symbol="+quote_plus(str(symbol))
        try:
            response=S.get(url,timeout=8);response.raise_for_status()
            parsed=parse_open_doors_financials(response.text,[symbol])
            records=parsed.get("companies",{}).get(str(symbol).upper(),[])
            for record in records:record["source_url"]=url
            companies[str(symbol).upper()]=records
            consecutive_failures=0
        except Exception as exc:
            errors.append(f"{symbol}: {str(exc)[:120]}")
            consecutive_failures+=1
            if consecutive_failures>=3:
                break
        time.sleep(1.05)
    available=sum(bool(v) for v in companies.values())
    return {"source":"Open Doors for All company profiles","url":"https://opendoors.pk/company-profiles/",
            "status":"available" if available else ("unavailable" if errors else "no_data"),
            "available_companies":available,"company_count":len(symbols),
            "record_count":sum(len(v) for v in companies.values()),
            "retrieved_at":dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "errors":errors[:12],"companies":companies}

def parse_superx_financials(html_text,symbol):
    """Extract only explicit annual table values from SuperX's public financial page."""
    annual={}
    source_url=f"{SUPERX_BASE}/{symbol}/financials/"
    for table in _html_tables(html_text):
        if not table:continue
        header=None;header_index=None
        for i,row in enumerate(table[:4]):
            h=[_clean_header(x) for x in row]
            joined=" ".join(h)
            if any(x=="year" or x.startswith("year ") for x in h) and (("earnings per share" in joined) or ("revenue" in joined and "equity" in joined)):
                header=h;header_index=i;break
        if not header:continue
        for cells in table[header_index+1:]:
            if not cells:continue
            row={header[i]:cells[i] for i in range(min(len(header),len(cells)))}
            first=" ".join(cells)
            match=re.search(r"(?:19|20)\d{2}",first)
            if not match:continue
            year=int(match.group())
            if year<1990 or year>2100:continue
            item=annual.setdefault(year,{"fiscal_year":year,"source":"SuperX company financials",
                "source_url":source_url,"status":"transcribed from filed-account tables; verify original filing",
                "basis":None,"raw":{},"values":{}})
            for key,value in row.items():
                norm=_clean_header(key)
                if not norm:continue
                item["raw"][norm]=value
                parsed=_display_number(value)
                if parsed is not None:item["values"][norm.replace(" ","_")]=parsed
                if norm=="basis" and value.strip():item["basis"]=value.strip().lower()
    records=[annual[y] for y in sorted(annual,reverse=True)]
    return {"status":"available" if records else "no_data","source":"SuperX",
            "source_url":source_url,"record_count":len(records),"years_available":sorted(annual),
            "records":records[:12]}

def load_superx_financials(symbols):
    companies={};errors=[]
    consecutive_failures=0
    for i,symbol in enumerate(symbols):
        url=f"{SUPERX_BASE}/{symbol}/financials/"
        try:
            response=S.get(url,timeout=10);response.raise_for_status()
            companies[str(symbol).upper()]=parse_superx_financials(response.text,str(symbol).upper())
            consecutive_failures=0
        except Exception as exc:
            companies[str(symbol).upper()]={"status":"unavailable","source":"SuperX",
                "source_url":url,"record_count":0,"years_available":[],"records":[],"error":str(exc)[:180]}
            errors.append(f"{symbol}: {str(exc)[:120]}")
            consecutive_failures+=1
            if consecutive_failures>=3:
                for remaining in symbols[i+1:]:
                    companies[str(remaining).upper()]={"status":"skipped_source_unavailable","source":"SuperX",
                        "source_url":f"{SUPERX_BASE}/{remaining}/financials/","record_count":0,"years_available":[],"records":[]}
                break
        time.sleep(1.05)
    available=sum(x["status"]=="available" for x in companies.values())
    status="available" if available else ("blocked" if any("403" in e for e in errors) else "unavailable")
    return {"source":"SuperX","base_url":"https://superx.pk/data/","status":status,
            "company_count":len(symbols),"available_companies":available,
            "record_count":sum(x.get("record_count",0) for x in companies.values()),
            "retrieved_at":dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "errors":errors[:12],"companies":companies}

def _api_data(body):
    if isinstance(body,dict):
        for key in ("data","results","result"):
            if key in body and isinstance(body[key],(dict,list)):return body[key]
    return body

def _find_symbol_rows(body):
    data=_api_data(body)
    if isinstance(data,dict):
        for key in ("stocks","matches","symbols","constituents","items","reports","financial_reports","statements"):
            if isinstance(data.get(key),list):return data[key]
        # Index endpoints may return a map of index -> symbols.
        for value in data.values():
            if isinstance(value,list) and value and all(isinstance(x,str) for x in value):return value
    return data if isinstance(data,list) else []

def parse_psxdata_price_history(body):
    """Normalize psxdata REST history into dated raw OHLCV rows; never invent adjusted prices."""
    data=_api_data(body)
    candidates=[]
    def walk(value):
        if isinstance(value,list):
            rows=[x for x in value if isinstance(x,dict) and
                  pick(x,"date","trade_date","session_date","timestamp") is not None and
                  num(pick(x,"close","closing_price","ldcp","last")) is not None]
            if rows:candidates.append(rows)
            for child in value:walk(child)
        elif isinstance(value,dict):
            for child in value.values():walk(child)
    walk(data)
    source_rows=max(candidates,key=len) if candidates else []
    normalized={}
    for item in source_rows:
        date=str(pick(item,"date","trade_date","session_date","timestamp") or "")[:10]
        close=num(pick(item,"close","closing_price","ldcp","last"))
        if not re.match(r"^20\d{2}-\d{2}-\d{2}$",date) or close is None or close<=0:
            continue
        normalized[date]={
            "date":date,
            "open":num(pick(item,"open","opening_price")),
            "high":num(pick(item,"high","highest_price")),
            "low":num(pick(item,"low","lowest_price")),
            "close":close,
            "adjusted_close":None,
            "volume":num(pick(item,"volume","turnover_volume","shares_traded"))
        }
    return [normalized[key] for key in sorted(normalized)]


def load_psxdata_market(symbols):
    """Fetch free public PSX market history, screener and KMI-30 constituents via psxdata REST."""
    from urllib.parse import quote
    allowed=[str(x).upper() for x in symbols]
    companies={s:{"screener":None,"reports":[],"price_history":[],"history_status":"not_fetched","status":"no_data"} for s in allowed}
    meta={"source":"psxdata public REST API (independent open-source wrapper over PSX public data)",
          "base_url":PSXDATA_BASE,"docs":"https://docs.psxdata.org/rest-api",
          "status":"unavailable","kmi30_symbols":[],"screener_count":0,
          "report_link_companies":0,"history_companies":0,"history_rows":0,
          "history_years":5,"price_basis":"raw, unadjusted PSX OHLCV; not adjusted for dividends, bonus shares or splits",
          "companies":companies,"errors":[]}
    def request(path,timeout=25):
        response=S.get(PSXDATA_BASE+path,timeout=timeout)
        response.raise_for_status()
        return response.json()
    try:
        index_body=request("/indices/KMI30")
        index_rows=_find_symbol_rows(index_body)
        index_symbols=[]
        for item in index_rows:
            if isinstance(item,str):index_symbols.append(item.upper())
            elif isinstance(item,dict):
                value=pick(item,"symbol","ticker","code")
                if value:index_symbols.append(str(value).upper())
        meta["kmi30_symbols"]=sorted(set(index_symbols))
        meta["kmi30_verified"]=bool(set(index_symbols))
    except Exception as exc:meta["errors"].append("KMI30: "+str(exc)[:160])
    screen_map={}
    try:
        screener_body=request("/screener")
        screen_rows=_find_symbol_rows(screener_body)
        screen_map={str(pick(x,"symbol","ticker","code") or "").upper():x for x in screen_rows if isinstance(x,dict)}
        meta["screener_count"]=len(screen_map)
        for symbol in allowed:
            if symbol in screen_map:
                item=screen_map[symbol]
                companies[symbol]["screener"]={
                    "symbol":symbol,
                    "price":pick(item,"price","close","current_price","ldcp"),
                    "pe_ratio":pick(item,"pe_ratio","pe","trailing_pe"),
                    "dividend_yield":pick(item,"dividend_yield","yield"),
                    "market_cap":pick(item,"market_cap","market_capitalization"),
                    "change_1y_pct":pick(item,"change_1y_pct","one_year_return","return_1y"),
                    "average_volume_30d":pick(item,"average_volume_30d","avg_volume_30d","volume_30d"),
                    "free_float":pick(item,"free_float","free_float_pct")
                }
                companies[symbol]["status"]="available"
    except Exception as exc:meta["errors"].append("screener: "+str(exc)[:160])
    # One cached historical request per KMI-30 company; 30 requests remain below
    # the documented public API ceiling of 60 requests/minute.
    today=dt.datetime.now(dt.timezone.utc).date()
    start=today.replace(year=today.year-5) if today.month!=2 or today.day!=29 else today.replace(year=today.year-5,day=28)
    for symbol in allowed:
        path=f"/stocks/{quote(symbol,safe='')}/historical?start={start.isoformat()}&end={today.isoformat()}"
        try:
            body=request(path,timeout=35)
            bars=parse_psxdata_price_history(body)
            companies[symbol]["price_history"]=bars
            companies[symbol]["history_status"]="available" if bars else "no_rows"
            companies[symbol]["history_count"]=len(bars)
            companies[symbol]["history_first_date"]=bars[0]["date"] if bars else None
            companies[symbol]["history_last_date"]=bars[-1]["date"] if bars else None
            companies[symbol]["history_source_url"]=PSXDATA_BASE+path
            if bars:
                companies[symbol]["status"]="available"
                meta["history_companies"]+=1
                meta["history_rows"]+=len(bars)
        except Exception as exc:
            companies[symbol]["history_status"]="unavailable"
            companies[symbol]["history_count"]=0
            companies[symbol]["history_error"]=str(exc)[:180]
            meta["errors"].append(f"{symbol} history: {str(exc)[:120]}")
        time.sleep(1.05)
    # The /fundamentals endpoint returns filing links, not normalized statement values.
    # Existing official-PSX-filing facts remain the only supplemental scoring inputs.
    meta["report_link_companies"]=0
    meta["status"]="available" if meta["history_companies"] or meta["screener_count"] or meta["kmi30_symbols"] else "unavailable"
    meta["retrieved_at"]=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    return meta



# Optional pyPSX Trading API source. A free paper API key pair is required.
PYPSX_PAPER_BASE="https://paper-api.pypsx.com"
PYPSX_DOCS="https://docs.pypsx.com/data-coverage/"

def _record_count(value):
    if isinstance(value,list):return len(value)
    if isinstance(value,dict):
        for key in ("statements","financials","records","items","results","data"):
            if isinstance(value.get(key),(list,dict)):return _record_count(value[key])
        return len(value)
    return 0

def load_pypsx_financials(symbols):
    key_id=os.getenv("PYPSX_API_KEY_ID","").strip()
    secret=os.getenv("PYPSX_API_SECRET_KEY","").strip()
    companies={str(s).upper():{"status":"not_configured","record_count":0,"data":None} for s in symbols}
    meta={"source":"pyPSX Trading API (paper data key)","docs":PYPSX_DOCS,
          "base_url":PYPSX_PAPER_BASE,"status":"requires_credentials",
          "company_count":len(symbols),"available_companies":0,"record_count":0,
          "retrieved_at":dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
          "companies":companies}
    if not key_id or not secret:return meta
    headers={"PYPSX-API-KEY-ID":key_id,"PYPSX-API-SECRET-KEY":secret,"Accept":"application/json"}
    errors=[]
    for symbol in symbols:
        try:
            response=S.get(f"{PYPSX_PAPER_BASE}/v1/fundamentals/{symbol}",headers=headers,timeout=35)
            response.raise_for_status()
            body=response.json()
            data=_api_data(body)
            count=_record_count(data)
            companies[str(symbol).upper()]={"status":"available" if count else "no_data",
                "record_count":count,"data":data,"source_url":f"{PYPSX_PAPER_BASE}/v1/fundamentals/{symbol}",
                "retrieved_at":dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        except Exception as exc:
            companies[str(symbol).upper()]={"status":"unavailable","record_count":0,"data":None,
                "error":str(exc)[:180],"source_url":f"{PYPSX_PAPER_BASE}/v1/fundamentals/{symbol}"}
            errors.append(f"{symbol}: {str(exc)[:100]}")
        time.sleep(1.05)
    available=sum(x["status"]=="available" for x in companies.values())
    meta.update({"status":"available" if available else "unavailable","available_companies":available,
                 "record_count":sum(x["record_count"] for x in companies.values()),"errors":errors[:12],
                 "retrieved_at":dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
    meta["companies"]=companies
    return meta


def main():
    is_private_repo=os.getenv("REPOSITORY_PRIVATE","false").strip().lower()=="true"
    now=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"); universe=[]; errors=[]
    # Official PSX index feed if exposed by provider; otherwise clearly identify fallback.
    try:
        raw=unwrap(get("/indices/KMI30")); raw=raw.get("constituents",raw.get("stocks",[])) if isinstance(raw,dict) else raw
        for x in raw or []:
            if isinstance(x,dict):
                sym=pick(x,"symbol","ticker","code")
                if sym:universe.append((str(sym).upper(),str(pick(x,"name","company","company_name") or sym)))
            elif isinstance(x,str):universe.append((x.upper(),x))
    except Exception as e:errors.append("KMI-30 endpoint: "+str(e))
    if len(universe)<20:universe=FALLBACK[:]; universe_source="Fallback list; confirm against latest PSX KMI-30 notice"
    else:universe_source="Provider KMI-30 constituents endpoint"
    # One screener request supplies broad-market valuation/yield fields when present.
    screener_map={}
    try:
        sr=get("/screener?limit=500")
        matches=sr.get("matches",[]) if isinstance(sr,dict) else []
        if isinstance(matches,list):
            screener_map={str(x.get("symbol","")).upper():x for x in matches if isinstance(x,dict) and x.get("symbol")}
    except Exception as e:errors.append("Screener endpoint: "+str(e))
    stocks=[]
    for sym,name in universe:
        # Prefer the documented all-in-one research package. It includes quote,
        # prices, financials, dividends, technicals and freshness in one request.
        research={}
        try:
            raw_research=get(f"/stocks/{sym}/research")
            # Unwrap only an explicit response envelope. Do not unwrap a nested
            # "financials" member and accidentally discard quote/price/technical data.
            research=raw_research
            if isinstance(raw_research,dict):
                for envelope in ("data","result","results"):
                    if isinstance(raw_research.get(envelope),(dict,list)):
                        research=raw_research[envelope];break
            if not isinstance(research,dict) or not research:research={}
        except Exception as e:
            errors.append(f"{sym} research package unavailable; using legacy endpoints: {e}")
        if research:
            profile_data=find_section(research,("profile","company"))
            profile=profile_data or research
            financials=find_section(research,("financials","financial_statements","statements")) or {}
            dividends=find_section(research,("dividends","dividend_history","payout_history")) or {}
            quote=find_section(research,("quote","latest_quote")) or {}
        else:
            profile_data=None
            try:
                profile=unwrap(get(f"/stocks/{sym}"))
                if not isinstance(profile,dict) or not profile:raise ValueError("empty stock payload")
            except Exception as primary_error:
                try:profile=unwrap(get(f"/companies/{sym}"))
                except Exception as fallback_error:
                    profile={};errors.append(f"{sym} profile: {primary_error}; companies endpoint: {fallback_error}")
            try:financials=get(f"/financials/{sym}")
            except Exception as e:financials={};errors.append(f"{sym} financials: {e}")
            try:quote=unwrap(get(f"/quotes/{sym}"))
            except Exception as e:quote={};errors.append(f"{sym} quote: {e}")
            try:dividends=get(f"/dividends/{sym}")
            except Exception as e:dividends={};errors.append(f"{sym} dividends: {e}")
        screen=screener_map.get(sym,{})
        combined={"research":research,"profile":profile,"financials":financials,"dividends":dividends,"screener":screen,"quote":quote}
        sector=deep_find(profile,("sector","sector_name","industry")) or deep_find(research,("sector","sector_name","industry"))
        fundamentals=norm_stock(sym,combined,financials,dividends)
        # Screener fallbacks are normalized to percentage points too.
        for key,aliases in {
          "pe":("pe_ttm","pe","pe_ratio"),"dividend_yield":("dividend_yield","yield"),
          "payout_ratio":("payout_ratio","dividend_payout_ratio")
        }.items():
            if fundamentals.get(key) is None:
                value=num(deep_find(screen,aliases))
                fundamentals[key]=norm_pct(value) if key in ("dividend_yield","payout_ratio") else value
        current_price=num(deep_find(quote,("price","current_price","close","last_price"))) or num(deep_find(profile,("price","current_price","close","last_price")))
        market_cap=num(deep_find(profile,("market_cap","market_capitalization","market_cap_rs"))) or num(deep_find(research,("market_cap","market_capitalization","market_cap_rs")))
        company_name=deep_find(profile,("name","company_name","company")) or deep_find(research,("name","company_name")) or name
        row={"symbol":sym,"name":str(company_name),"sector":sector,"price":current_price,"market_cap":market_cap,"fundamentals":fundamentals,"_research_price_bars":price_bars(research) if research else [],"source_records":{"research_package":bool(research),"profile":bool(profile_data) if research else bool(profile),"financials":bool(financials),"dividends":bool(dividends),"quote":bool(quote),"screener":bool(screen)}}
        freshness=find_section(research,("freshness","data_freshness")) if research else None
        if freshness:row["data_freshness"]=freshness
        status=deep_find(research,("data_status","quote_status")) if research else None
        row["source_status"]=str(status) if status is not None else "not reported"
        sector_rel=find_section(research,("sector_relative",)) or {}
        div_health=find_section(research,("dividend_sustainability",)) or {}
        liquidity=find_section(research,("liquidity_quality",)) or {}
        historical=find_section(research,("historical_context",)) or {}
        technicals=find_section(research,("technicals",)) or {}
        technical_summary=pick(technicals,"summary") if isinstance(technicals,dict) else {}
        row["sector_valuation"]={"sector_median_pe":num(pick(sector_rel,"sector_median_pe")),"pe_premium_pct":num(pick(sector_rel,"pe_premium_pct")),"sector_median_dividend_yield":norm_pct(pick(sector_rel,"sector_median_dividend_yield")),"dividend_yield_premium_pct":num(pick(sector_rel,"dividend_yield_premium_pct")),"earnings_growth_gap_pp":num(pick(sector_rel,"earnings_growth_gap_pp"))}
        row["dividend_quality"]={"consecutive_years_paid":num(pick(div_health,"consecutive_years_paid")),"years_paid":num(pick(div_health,"years_paid")),"earnings_coverage":num(pick(div_health,"earnings_coverage")),"operating_cash_flow_coverage":num(pick(div_health,"operating_cash_flow_coverage")),"free_cash_flow_coverage":num(pick(div_health,"free_cash_flow_coverage")),"special_dependency_pct":num(pick(div_health,"special_dependency_pct")),"cuts":len(pick(div_health,"cuts") or []),"omissions":len(pick(div_health,"omissions") or [])}
        row["liquidity_quality"]={"median_value_traded_20d":num(pick(liquidity,"median_value_traded_20d")),"median_value_traded_50d":num(pick(liquidity,"median_value_traded_50d")),"trading_days_pct_20d":num(pick(liquidity,"trading_days_pct_20d")),"zero_volume_days_20d":num(pick(liquidity,"zero_volume_days_20d")),"liquidity_percentile_in_sector":num(pick(liquidity,"liquidity_percentile_in_sector"))}
        row["historical_context"]={"price_percentile_1y":num(pick(historical,"price_percentile_1y")),"volatility_percentile_1y":num(pick(historical,"volatility_percentile_1y")),"rsi_percentile_1y":num(pick(historical,"rsi_percentile_1y")),"distance_from_52w_high_pct":num(pick(historical,"distance_from_52w_high_pct")),"distance_from_52w_low_pct":num(pick(historical,"distance_from_52w_low_pct"))}
        row["technical_context"]={"trend":pick(technical_summary or {},"trend"),"momentum":pick(technical_summary or {},"momentum"),"volatility":pick(technical_summary or {},"volatility"),"volume_confirmation":pick(technical_summary or {},"volume_confirmation"),"bars_used":num(pick(technicals,"bars_used"))}
        verified_universe=universe_source.startswith("Provider KMI-30")
        row["shariah_screening"]={"basis":"Provider KMI-30 constituents" if verified_universe else "Fallback list — not verified against latest KMI-30 notice","status":"Index membership is not permanent Shariah certification; verify latest PSX/Meezan notice" if verified_universe else "Not verified — fallback universe only; do not assume current Shariah status","universe_source":universe_source,"checked_at":now}
        sec=(sector or "").lower()
        sector_keys=(
          ("cement",["gross_margin","ebitda_margin","net_debt_to_ebitda","capacity_utilization"]),
          ("fertilizer",["gross_margin","ebitda_margin","capacity_utilization"]),
          (("oil","gas","exploration","refin"),["production_growth_5y","reserve_replacement_ratio","lifting_cost","gross_margin","net_debt_to_ebitda"]),
          (("power","electricity"),["receivable_days","plant_availability","net_debt_to_ebitda"]),
          (("textile","weaving","composite"),["gross_margin","inventory_days","receivable_days"]),
          (("technology","software","it"),["recurring_revenue_pct","export_revenue_pct","gross_margin"]))
        row["sector_context_metrics"]={"peer_group":sector or "Unclassified","metrics":{}}
        for match,keys in sector_keys:
            terms=[match] if isinstance(match,str) else match
            if any(t in sec for t in terms):
                row["sector_context_metrics"]["metrics"]={k:fundamentals.get(k) for k in keys}
                break
        # Price history is context only and never adds to the fundamental quality score.
        bars=price_bars(research) if research else []
        trend=trend_from_bars(bars)
        if trend.get("ema200") is None:
            provider_ema=provider_ema200(research)
            if provider_ema is not None:
                trend["ema200"]=round(provider_ema,4)
                trend["price_vs_ema200_pct"]=round((current_price/provider_ema-1)*100,2) if current_price and provider_ema else None
                trend["ema200_source"]="Provider technicals; local price bars are shorter than 200 sessions"
        trend["trend_context"]="Historical price context; not a buy/sell signal"
        row["long_term_trend"]=trend
        stocks.append(row);time.sleep(0.7)
    symbols=[x["symbol"] for x in stocks]
    secondary_data=load_secondary_financials(symbols)
    open_doors_names={str(sym).upper():name for sym,name in FALLBACK}
    open_doors_names.update({x["symbol"]:x["name"] for x in stocks if not open_doors_names.get(x["symbol"])})
    open_doors_data=load_open_doors_financials(symbols,open_doors_names)
    superx_data=load_superx_financials(symbols)
    psxdata_market=load_psxdata_market(symbols)
    psxlens_symbols=set(symbols)
    psxdata_symbols=set(psxdata_market.get("kmi30_symbols",[]))
    official_membership={
        "source":"Pakistan Stock Exchange notice PSX/N-1489, 2026-12-01",
        "source_url":OFFICIAL_KMI30_NOTICE_URL,
        "effective_date":OFFICIAL_KMI30_EFFECTIVE_DATE,
        "review_period":OFFICIAL_KMI30_REVIEW_PERIOD,
        "official_count":len(OFFICIAL_KMI30_SYMBOLS),
        "psx_lens_match":psxlens_symbols==OFFICIAL_KMI30_SYMBOLS,
        "psxdata_match":psxdata_symbols==OFFICIAL_KMI30_SYMBOLS,
        "psx_lens_missing":sorted(OFFICIAL_KMI30_SYMBOLS-psxlens_symbols),
        "psx_lens_unexpected":sorted(psxlens_symbols-OFFICIAL_KMI30_SYMBOLS),
        "psxdata_missing":sorted(OFFICIAL_KMI30_SYMBOLS-psxdata_symbols),
        "psxdata_unexpected":sorted(psxdata_symbols-OFFICIAL_KMI30_SYMBOLS)
    }
    official_membership["status"]="MATCH" if official_membership["psx_lens_match"] and official_membership["psxdata_match"] else "MISMATCH_OR_SOURCE_UNAVAILABLE"
    pypsx_data=load_pypsx_financials(symbols)
    for row in stocks:
        sym=row["symbol"]
        row["secondary_financials"]=secondary_data.get("companies",{}).get(sym,{"status":"no_data","basis":None,"years_available":[],"latest_period":None,"record_count":0,"records":[]})
        derived = derive_fundamentals_from_secondary(row["secondary_financials"], symbol=sym)
        row["secondary_derived_fundamentals"] = derived
        # Display all source-linked derived metrics, but only admitted_checked
        # observations may fill a missing scoring input.
        for metric, derived_value in derived.get("scoring_values", {}).items():
            if row["fundamentals"].get(metric) is None:
                row["fundamentals"][metric] = derived_value
        row["open_doors_financials"]=open_doors_data.get("companies",{}).get(sym,[])
        row["superx_financials"]=superx_data.get("companies",{}).get(sym,{"status":"no_data","record_count":0,"records":[]})
        row["psxdata_crosscheck"]=psxdata_market.get("companies",{}).get(sym,{"status":"no_data","screener":None,"reports":[],"price_history":[]})
        # Prefer the full five-year daily PSX history for long-term price context when present.
        psx_history=row["psxdata_crosscheck"].get("price_history") or []
        if len(psx_history)>=30:
            psx_trend=trend_from_bars(psx_history)
            psx_trend["trend_context"]="Five-year daily PSX history from psxdata; raw unadjusted prices, corporate actions may distort returns; context only, not a buy/sell signal"
            psx_trend["history_source"]="psxdata public REST API"
            psx_trend["price_basis"]="raw_unadjusted"
            row["long_term_trend"]=psx_trend
        row["market_history_source"]={"name":"psxdata public REST API","status":row["psxdata_crosscheck"].get("history_status","not_fetched"),"observations":row["psxdata_crosscheck"].get("history_count",0),"first_date":row["psxdata_crosscheck"].get("history_first_date"),"last_date":row["psxdata_crosscheck"].get("history_last_date"),"price_basis":"raw unadjusted; not adjusted for dividends, bonuses or splits"}
        # Do not persist raw exchange history in a public repository snapshot.
        # Keep derived long-term context, but retain the full bars only in private repos.
        if not is_private_repo:
            row["psxdata_crosscheck"].pop("price_history",None)
        row["psxdata_crosscheck"]["kmi30_member"]=sym in set(psxdata_market.get("kmi30_symbols",[]))
        row["official_kmi30_member_2026_12_09"]=sym in OFFICIAL_KMI30_SYMBOLS
        row["pypsx_financials"]=pypsx_data.get("companies",{}).get(sym,{"status":"not_configured","record_count":0,"data":None})
        score(row)
        research_bars=row.pop("_research_price_bars",[])
        adjusted_research=(len(research_bars)>=252 and all(num(pick(b,"adjusted_close","adj_close")) is not None and num(pick(b,"adjusted_close","adj_close"))>0 for b in research_bars))
        technical_bars=research_bars if adjusted_research else (psx_history if len(psx_history)>=2 else research_bars)
        technical=technical_risk_analysis(technical_bars,current_price=row.get("price"),fundamental_signal=row.get("signal"))
        technical["history_source"]="PSX Lens adjusted research bars" if adjusted_research else ("psxdata public REST API" if len(psx_history)>=2 else "PSX Lens research package" if research_bars else None)
        row["technical_risk"]=technical
        status_text=str(row.get("source_status","")).lower()
        if any(flag in status_text for flag in ("stale","unverified","rejected","invalid")):
            row.update(score=None,ranking_eligible=False,signal="MANUAL REVIEW")
            row["data_confidence"]="NO SCORED METRICS"
            row["ranking_block_reason"]="Provider marks source data stale or unverified; refresh/verify before ranking."
    data_audit=build_data_audit(stocks)
    payload={"additional_sources":{
        "psxdata":{"source":psxdata_market.get("source"),"base_url":psxdata_market.get("base_url"),"docs":psxdata_market.get("docs"),"status":psxdata_market.get("status"),"retrieved_at":psxdata_market.get("retrieved_at"),"kmi30_count":len(psxdata_market.get("kmi30_symbols",[])),"screener_count":psxdata_market.get("screener_count",0),"report_link_companies":psxdata_market.get("report_link_companies",0),"history_companies":psxdata_market.get("history_companies",0),"history_rows":psxdata_market.get("history_rows",0),"history_years":psxdata_market.get("history_years",5),"price_basis":psxdata_market.get("price_basis"),"errors":psxdata_market.get("errors",[])},
        "superx":{"source":"SuperX","status":superx_data.get("status"),"retrieved_at":superx_data.get("retrieved_at"),"available_companies":superx_data.get("available_companies",0),"company_count":superx_data.get("company_count",len(stocks)),"record_count":superx_data.get("record_count",0),"errors":superx_data.get("errors",[])},
        "open_doors":{"source":"Open Doors for All","url":open_doors_data.get("url"),"status":open_doors_data.get("status"),"retrieved_at":open_doors_data.get("retrieved_at"),"available_companies":open_doors_data.get("available_companies",0),"company_count":open_doors_data.get("company_count",len(stocks)),"record_count":open_doors_data.get("record_count",0),"error":open_doors_data.get("error")},
        "pypsx":{"source":"pyPSX Trading API","docs":PYPSX_DOCS,"status":pypsx_data.get("status"),"retrieved_at":pypsx_data.get("retrieved_at"),"available_companies":pypsx_data.get("available_companies",0),"company_count":pypsx_data.get("company_count",len(stocks)),"record_count":pypsx_data.get("record_count",0),"errors":pypsx_data.get("errors",[])}
    },"secondary_financials":{"source":secondary_data.get("source"),"facts_url":secondary_data.get("facts_url"),"license_note":secondary_data.get("license_note"),"status":secondary_data.get("status"),"retrieved_at":secondary_data.get("retrieved_at"),"available_companies":secondary_data.get("available_companies",0),"company_count":secondary_data.get("company_count",len(stocks)),"record_count":secondary_data.get("record_count",0),"error":secondary_data.get("error")},"data_audit":data_audit,"updated_at":now,"market_date":dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),"source":"Data by PSX Lens (psxlens.com); delayed end-of-day data; validate material figures against PSX filings","universe_source":universe_source,"official_kmi30_membership_validation":official_membership,"shariah_note":"The provider KMI-30 universe is cross-checked against PSX notice PSX/N-1489 effective 2026-12-09. Index membership reflects the latest reviewed universe, not a permanent Shariah certification or an independent re-screen by this scanner.","provider_errors":errors[:30],"data_limitations":["The provider API does not expose all balance-sheet line items; ROE, debt/equity and P/B may remain unavailable unless filing-derived values are present.","Financial coverage is the share of model metric weights with sourced values, not an estimate of company quality.","Research package schemas and filing ingestion can change; missing values remain null and are never imputed.","Prices are delayed; historical price changes use adjusted_close only when complete, otherwise raw unadjusted close and are not total returns."],"model":"Long-term quality + sector-adjusted fundamentals v4","stocks":sorted(stocks,key=lambda x:(not x.get("ranking_eligible",False),-(x.get("score") or 0)))}
    OUT.parent.mkdir(exist_ok=True);OUT.write_text(json.dumps(payload,indent=2,allow_nan=False))
    coverage_values=[x.get("coverage_pct") for x in stocks if isinstance(x.get("coverage_pct"),(int,float))]
    avg=round(sum(coverage_values)/len(coverage_values),1) if coverage_values else 0
    prof=sum(bool(x.get("source_records",{}).get("profile")) for x in stocks)
    research_count=sum(bool(x.get("source_records",{}).get("research_package")) for x in stocks)
    ranked=sum(bool(x.get("ranking_eligible")) for x in stocks)
    screen=sum(bool(x.get("source_records",{}).get("screener")) for x in stocks)
    metric_keys=sorted({k for x in stocks for k in x.get("fundamentals",{})})
    metric_counts={k:sum(x.get("fundamentals",{}).get(k) is not None for x in stocks) for k in metric_keys}
    print(f"Wrote {len(stocks)} company rows; average metric coverage={avg}%; research packages={research_count}; profile records={prof}; ranking-eligible={ranked}; screener records={screen}; source warnings={len(errors)}")
    print("METRIC AVAILABILITY:",json.dumps(metric_counts,sort_keys=True))
    for warning in errors[:12]:print("SOURCE WARNING:",warning)
if __name__=="__main__":main()
