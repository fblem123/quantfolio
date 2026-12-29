"""Stock technical analysis (MA/flow scoring) and Eastmoney screener."""
from __future__ import annotations

import asyncio
import os
from typing import Dict, List, Optional

import aiohttp

from services.codes import normalize_stock_code
from services.http_client import TTLCache, coalesce_requests, get_http_session, read_market_cache, write_market_cache

_screen_cache = TTLCache(default_ttl=15.0, max_size=64)

_EASTMONEY_HEADERS = {
    "Referer": "https://quote.eastmoney.com/",
}


def _moving_avg(values: List[float], window: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    for i in range(len(values)):
        if i + 1 < window:
            out.append(None)
        else:
            out.append(round(sum(values[i - window + 1 : i + 1]) / window, 3))
    return out


async def analyze_stock(code: str, days: int = 60) -> Dict:
    """股票深度分析：行情 + 多周期K线(含MA5/10/20与成交量) + 信号指标 + 操作建议"""
    from services import market as market_svc

    norm = normalize_stock_code(code)
    window_len = max(20, min(200, int(days or 60)))
    fetch_len = window_len + 25
    stock, kline = await asyncio.gather(
        market_svc.fetch_stock(norm),
        market_svc.get_stock_kline(norm, fetch_len),
    )
    if not stock:
        return {}

    price = stock.get("price", 0) or 0
    change_pct = stock.get("change_pct", 0) or 0
    turnover = stock.get("turnover", 0) or 0
    pe = stock.get("pe")
    pb = stock.get("pb")
    vol_ratio = stock.get("vol_ratio")
    amount = stock.get("amount", 0) or 0  # 万元
    volume = stock.get("volume", 0) or 0  # 手

    # 估算今日主力净流入（amount 单位万元，按涨跌方向及量能估算）
    sign = 1 if change_pct >= 0 else -1
    intensity = min(0.35, max(0.12, abs(change_pct) * 0.06 + 0.12))
    today_flow_wan = amount * intensity * sign
    today_flow_yi = round(today_flow_wan / 10000, 2)

    # 近5日K线 主力净流入累计估算（注意 K 线 volume 单位为“手=100股”）
    five_day_flow_yi = 0.0
    if len(kline) >= 5:
        for i in range(len(kline) - 5, len(kline)):
            bar = kline[i]
            prev_c = kline[i - 1]["close"] if i > 0 else bar["open"]
            bar_chg = (bar["close"] - prev_c) / prev_c * 100 if prev_c else 0
            bar_sign = 1 if bar_chg >= 0 else -1
            bar_intensity = min(0.35, max(0.12, abs(bar_chg) * 0.06 + 0.12))
            bar_amount_yuan = bar["volume"] * 100.0 * bar["close"]
            five_day_flow_yi += bar_amount_yuan * bar_sign * bar_intensity / 1e8
        five_day_flow_yi = round(five_day_flow_yi, 2)

    # 计算 MA5 / MA10 / MA20 均线并按请求周期截取
    closes = [b["close"] for b in kline]
    ma5_all = _moving_avg(closes, 5)
    ma10_all = _moving_avg(closes, 10)
    ma20_all = _moving_avg(closes, 20)

    # 综合评分（0-100）
    score = 50
    if pe and pe > 0:
        if pe < 15:
            score += 18
        elif pe < 25:
            score += 10
        elif pe < 40:
            score += 4
        elif pe > 80:
            score -= 12
    if pb and pb > 0:
        if pb < 1.5:
            score += 12
        elif pb < 3:
            score += 6
        elif pb > 6:
            score -= 8
    if 0 < change_pct <= 3:
        score += 8
    elif change_pct > 3:
        score += 4
    elif change_pct < -3:
        score -= 8
    elif change_pct < 0:
        score -= 3
    if 1 <= turnover <= 5:
        score += 6
    elif turnover > 10:
        score -= 5
    if today_flow_yi > 0:
        score += 5
    elif today_flow_yi < -0.5:
        score -= 5
    if ma5_all and ma20_all and ma5_all[-1] and ma20_all[-1]:
        if price >= ma5_all[-1] >= ma20_all[-1]:
            score += 5
        elif price < ma20_all[-1]:
            score -= 4
    score = max(0, min(100, round(score)))

    # 建议仓位
    if score >= 75:
        position = 70
        suggestion = "估值与趋势共振良好，建议积极配置，止损位可设于 MA20 或近期支撑位下方 2-3%。"
    elif score >= 60:
        position = 50
        suggestion = "基本面稳健、量价配合尚可，可建立标准仓位，结合 5 日均线跟踪趋势。"
    elif score >= 45:
        position = 30
        suggestion = "多空博弈震荡阶段，建议轻仓观察，等待放量突破均线压制后再行加仓。"
    else:
        position = 0
        suggestion = "短期趋势或估值指标偏弱，建议暂缓介入，耐心等待企稳信号。"

    # 信号指标（严格遵循 A 股红涨/净流入为红、绿跌/净流出为绿语义）
    signals = []
    flow_color = "red" if today_flow_yi >= 0 else "green"
    flow_label = "净流入" if today_flow_yi >= 0 else "净流出"
    signals.append({
        "label": f"主力今日{flow_label}",
        "value": f"{'+' if today_flow_yi >= 0 else '-'}{abs(today_flow_yi):.2f}亿",
        "color": flow_color,
    })
    flow5_color = "red" if five_day_flow_yi >= 0 else "green"
    flow5_label = "净流入" if five_day_flow_yi >= 0 else "净流出"
    signals.append({
        "label": f"近5日主力{flow5_label}",
        "value": f"{'+' if five_day_flow_yi >= 0 else '-'}{abs(five_day_flow_yi):.2f}亿",
        "color": flow5_color,
    })
    if abs(change_pct) <= 0.5:
        signals.append({"label": "价格走势", "value": f"横盘震荡 ({change_pct:+.2f}%)", "color": "gray"})
    elif change_pct > 0:
        signals.append({"label": "价格走势", "value": f"多头走强 (+{change_pct:.2f}%)", "color": "red"})
    else:
        signals.append({"label": "价格走势", "value": f"回调走弱 ({change_pct:.2f}%)", "color": "green"})

    if turnover < 1:
        signals.append({"label": "换手活跃度", "value": f"{turnover:.2f}% · 缩量低迷", "color": "gray"})
    elif turnover <= 5:
        signals.append({"label": "换手活跃度", "value": f"{turnover:.2f}% · 温和健康", "color": "blue"})
    else:
        signals.append({"label": "换手活跃度", "value": f"{turnover:.2f}% · 交投活跃", "color": "orange"})

    if pe:
        if pe < 15:
            signals.append({"label": "PE 估值分位", "value": f"{pe:.1f}x · 偏低估", "color": "red"})
        elif pe < 30:
            signals.append({"label": "PE 估值分位", "value": f"{pe:.1f}x · 合理区间", "color": "blue"})
        else:
            signals.append({"label": "PE 估值分位", "value": f"{pe:.1f}x · 估值偏高", "color": "orange"})

    return {
        "code": norm,
        "name": stock.get("name", ""),
        "price": price,
        "prev_close": stock.get("prev_close", 0),
        "open": stock.get("open", 0),
        "high": stock.get("high", 0),
        "low": stock.get("low", 0),
        "change": stock.get("change", 0),
        "change_pct": change_pct,
        "turnover": turnover,
        "vol_ratio": vol_ratio,
        "pe": pe,
        "pb": pb,
        "market_cap": stock.get("market_cap"),
        "amount": amount,
        "volume": volume,
        "score": score,
        "position": position,
        "today_flow": today_flow_yi,
        "five_day_flow": five_day_flow_yi,
        "suggestion": suggestion,
        "signals": signals,
        "kline": kline[-window_len:],
        "ma5": ma5_all[-window_len:],
        "ma10": ma10_all[-window_len:],
        "ma20": ma20_all[-window_len:],
    }


@coalesce_requests
async def get_eastmoney_stocks(
    pe_max: Optional[float] = None,
    pb_max: Optional[float] = None,
    roe_min: Optional[float] = None,
    change_min: Optional[float] = None,
    change_max: Optional[float] = None,
    market_cap_min: Optional[float] = None,
    market_cap_max: Optional[float] = None,
    turnover_min: Optional[float] = None,
    turnover_max: Optional[float] = None,
    page: int = 1,
    page_size: int = 200,
) -> List[Dict]:
    """东方财富沪深京行情筛选接口（含真实 ROE、量比、主力净流入）"""
    cache_key = f"em:p{page}:s{page_size}"
    items = await read_market_cache(_screen_cache, cache_key)
    if items is None:
        fields = "f2,f3,f5,f6,f8,f9,f10,f12,f14,f20,f23,f37,f62"
        url = "https://push2.eastmoney.com/api/qt/clist/get"
        clist_ut = os.getenv("EASTMONEY_CLIST_UT", "").strip()
        params = {
            "pn": str(page),
            "pz": str(page_size),
            "po": "1",
            "np": "1",
            "fltt": "2",
            "invt": "2",
            "fid": "f20",  # 按总市值降序优先覆盖核心标的
            "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
            "fields": fields,
        }
        if clist_ut:
            params["ut"] = clist_ut
        try:
            session = await get_http_session()
            data = None
            # 上游偶发断连，重试一次再降级
            for attempt in range(2):
                try:
                    async with session.get(
                        url,
                        params=params,
                        headers=_EASTMONEY_HEADERS,
                        timeout=aiohttp.ClientTimeout(total=5),
                    ) as resp:
                        data = await resp.json(content_type=None)
                    break
                except Exception:
                    if attempt == 1:
                        raise
            raw_diff = ((data or {}).get("data") or {}).get("diff") or []
            items = list(raw_diff.values()) if isinstance(raw_diff, dict) else list(raw_diff)
            if items:
                await write_market_cache(_screen_cache, cache_key, items)
        except Exception as e:
            print(f"[market] eastmoney clist fallback trigger: {e}")
            return []

    result = []
    for item in items:
        price = item.get("f2")
        change_pct = item.get("f3")
        volume = item.get("f5")
        amount = item.get("f6")
        turnover = item.get("f8")
        pe = item.get("f9")
        vol_ratio = item.get("f10")
        code = str(item.get("f12", "")).strip()
        name = str(item.get("f14", "")).strip()
        total_cap = item.get("f20")
        pb = item.get("f23")
        roe = item.get("f37")
        net_inflow_raw = item.get("f62")

        if not code or not name or not isinstance(price, (int, float)) or price <= 0:
            continue

        pe_val = pe if isinstance(pe, (int, float)) and pe > 0 else None
        pb_val = pb if isinstance(pb, (int, float)) and pb > 0 else None
        roe_val = round(float(roe), 2) if isinstance(roe, (int, float)) else None
        cp_val = float(change_pct) if isinstance(change_pct, (int, float)) else 0.0
        to_val = float(turnover) if isinstance(turnover, (int, float)) else 0.0
        vr_val = round(float(vol_ratio), 2) if isinstance(vol_ratio, (int, float)) and vol_ratio > 0 else None
        cap_yi = round(float(total_cap) / 1e8, 2) if isinstance(total_cap, (int, float)) and total_cap > 0 else 0.0
        inflow_yi = round(float(net_inflow_raw) / 1e8, 2) if isinstance(net_inflow_raw, (int, float)) else None

        if pe_max is not None and (pe_val is None or pe_val > pe_max):
            continue
        if pb_max is not None and (pb_val is None or pb_val > pb_max):
            continue
        if roe_min is not None and (roe_val is None or roe_val < roe_min):
            continue
        if change_min is not None and cp_val < change_min:
            continue
        if change_max is not None and cp_val > change_max:
            continue
        if market_cap_min is not None and cap_yi < market_cap_min:
            continue
        if market_cap_max is not None and cap_yi > market_cap_max:
            continue
        if turnover_min is not None and to_val < turnover_min:
            continue
        if turnover_max is not None and to_val > turnover_max:
            continue

        result.append({
            "code": normalize_stock_code(code),
            "name": name,
            "price": price,
            "change_pct": cp_val,
            "pe": pe_val,
            "pb": pb_val,
            "roe": roe_val,
            "market_cap": cap_yi or None,
            "turnover": to_val,
            "vol_ratio": vr_val,
            "net_inflow": inflow_yi,
            "volume": volume if isinstance(volume, (int, float)) else 0,
            "amount": round(float(amount) / 1e4, 2) if isinstance(amount, (int, float)) else 0,
        })
    return result
