"""
腾讯股票 API（GBK编码）+ 东方财富行情 API
"""
import asyncio
import json
import math
import os
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import aiohttp

from services.codes import normalize_stock_code
from services.http_client import TTLCache, coalesce_requests, get_http_session, read_market_cache, write_market_cache
from services.market_analysis import (
    _EASTMONEY_HEADERS,
    _moving_avg,
    _screen_cache,
    analyze_stock,
    get_eastmoney_stocks,
)
from services.quote_dates import SHANGHAI, stock_status

_quote_cache = TTLCache(default_ttl=5.0, max_size=1024)
_kline_cache = TTLCache(default_ttl=60.0, max_size=256)

_TENCENT_HEADERS = {
    "Referer": "https://finance.qq.com/",
}

__all__ = [
    "_quote_cache",
    "_kline_cache",
    "_screen_cache",
    "_EASTMONEY_HEADERS",
    "_TENCENT_HEADERS",
    "_safe_float",
    "_parse_one",
    "_moving_avg",
    "fetch_stocks",
    "_fetch_stocks_legacy",
    "_fetch_stock_batch",
    "fetch_stock",
    "search_stock",
    "get_stock_kline",
    "fetch_market_indices",
    "analyze_stock",
    "get_eastmoney_stocks",
]


def _safe_float(parts: List[str], idx: int, positive_only: bool = True) -> Optional[float]:
    try:
        if len(parts) <= idx or not parts[idx]:
            return None
        v = float(parts[idx])
        if positive_only and v <= 0:
            return None
        return v
    except (TypeError, ValueError):
        return None


def _parse_one(code: str, payload: str) -> Optional[Dict[str, Any]]:
    parts = payload.split("~")
    if len(parts) < 35 or parts[2].strip() != code[2:]:
        return None
    try:
        price = float(parts[3])
        prev_close = float(parts[4])
        if not all(math.isfinite(v) and v >= 0 for v in (price, prev_close)):
            return None
        quote_time = None
        for stamp, fmt in ((parts[30], "%Y%m%d%H%M%S"), (f"{parts[30]} {parts[31]}", "%Y-%m-%d %H:%M:%S")):
            try:
                quote_time = datetime.strptime(stamp, fmt).replace(tzinfo=SHANGHAI).isoformat()
                break
            except ValueError:
                continue
        change = round(price - prev_close, 3)
        change_pct = round((price - prev_close) / prev_close * 100, 2) if prev_close else None
        total_cap = _safe_float(parts, 45)
        circ_cap = _safe_float(parts, 44)
        result = {
            "code": code,
            "quote_time": quote_time,
            "trading_date": quote_time[:10] if quote_time else None,
            "source": "tencent", "currency": "USD" if code.startswith("sh900") else "HKD" if code.startswith("sz200") else "CNY",
            "price_basis": "raw", "data_type": "realtime_quote",
            "name": parts[1].strip(),
            "price": price,
            "prev_close": prev_close,
            "price_decimal": parts[3],
            "prev_close_decimal": parts[4],
            "open": float(parts[5]) if parts[5] else 0.0,
            "high": float(parts[33]) if len(parts) > 33 and parts[33] else 0.0,
            "low": float(parts[34]) if len(parts) > 34 and parts[34] else 0.0,
            "volume": int(float(parts[36])) if len(parts) > 36 and parts[36] else 0,
            "amount": float(parts[37]) if len(parts) > 37 and parts[37] else 0.0,
            "change": change,
            "change_pct": change_pct,
            "turnover": float(parts[38]) if len(parts) > 38 and parts[38] else 0.0,
            "pe": _safe_float(parts, 39),
            "pb": _safe_float(parts, 46),
            "market_cap": total_cap if total_cap is not None else circ_cap,
            "vol_ratio": _safe_float(parts, 49),
        }
        status = stock_status(result)
        result["quote_status"] = "stale" if status == "expired" else status
        return result
    except Exception:
        return None


async def fetch_stocks(codes: List[str], scope: Optional[str] = None, universe_codes=None) -> Dict[str, Dict]:
    from services.market_client import get_quote_batch, log_shadow_differences, read_mode, service_codes

    remote = await get_quote_batch("stock", codes, scope=scope, universe_codes=universe_codes)
    mode = read_mode()
    selected_codes = service_codes(codes, "stock")
    if remote is not None and mode == "service":
        return remote
    if remote is not None and mode == "selective":
        selected = set(selected_codes)
        legacy = await _fetch_stocks_legacy([code for code in codes if normalize_stock_code(code) not in selected])
        legacy.update(remote)
        return legacy
    legacy = await _fetch_stocks_legacy(codes)
    if remote is not None and mode == "shadow":
        log_shadow_differences("stock", legacy, remote)
    return legacy


async def _fetch_stocks_legacy(codes: List[str]) -> Dict[str, Dict]:
    if not codes:
        return {}

    norm_map: Dict[str, List[str]] = {}
    for raw_code in codes:
        norm = normalize_stock_code(raw_code)
        if norm:
            norm_map.setdefault(norm, []).append(raw_code)

    result: Dict[str, Dict] = {}
    to_fetch: List[str] = []
    for norm_code in norm_map:
        cached = _quote_cache.get(f"s:{norm_code}")
        if cached is not None:
            result[norm_code] = cached
            for orig in norm_map[norm_code]:
                result[orig] = cached
        else:
            to_fetch.append(norm_code)

    if not to_fetch:
        return result

    to_fetch.sort()
    for i in range(0, len(to_fetch), 200):
        quotes = await _fetch_stock_batch(tuple(to_fetch[i:i + 200]))
        for code, data in quotes.items():
            result[code] = data
            for orig in norm_map[code]:
                result[orig] = data

    return result


@coalesce_requests
async def _fetch_stock_batch(batch: tuple[str, ...]) -> Dict[str, Dict]:
    batch_set = set(batch)
    url = "http://qt.gtimg.cn/q=" + ",".join(batch)
    session = await get_http_session()
    for attempt in range(2):
        try:
            async with session.get(
                url, headers=_TENCENT_HEADERS, timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                raw = await resp.read()
            break
        except (aiohttp.ClientError, TimeoutError) as error:
            if attempt == 1:
                print(f"[market] fetch error {batch[:3]}...: {error}")
                return {}
            await asyncio.sleep(0.5)

    result = {}
    for line in raw.decode("gbk", errors="replace").strip().splitlines():
        match = re.match(r'\s*v_([a-zA-Z0-9_]+)="([^"]*)"', line)
        if match:
            code = match.group(1).lower()
            if code in batch_set:
                data = _parse_one(code, match.group(2))
                if data:
                    _quote_cache.set(f"s:{code}", data)
                    result[code] = data
    return result


async def fetch_stock(code: str) -> Optional[Dict]:
    norm = normalize_stock_code(code)
    if not norm:
        return None
    res = await fetch_stocks([norm])
    return res.get(norm)


async def search_stock(keyword: str) -> List[Dict]:
    """通过东方财富搜索股票（支持沪深北及场内ETF，自动转义查询参数）"""
    kw = (keyword or "").strip()
    if not kw:
        return []
    # HTTPS 会被东财按客户端指纹路由到错误的搜索服务，HTTP 明文接口返回正常 JSON
    url = "http://searchapi.eastmoney.com/api/suggest/get"
    search_token = os.getenv("EASTMONEY_SEARCH_TOKEN", "").strip()
    params = {
        "type": "14",
        "input": kw,
        "count": "12",
    }
    if search_token:
        params["token"] = search_token
    try:
        session = await get_http_session()
        async with session.get(
            url,
            params=params,
            headers=_EASTMONEY_HEADERS,
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            data = await resp.json(content_type=None)

        results = []
        seen = set()
        items = (data or {}).get("QuotationCodeTable", {}).get("Data") or []
        for item in items:
            market = str(item.get("MktNum", ""))
            code_raw = str(item.get("Code", "")).strip()
            name = str(item.get("Name", "")).strip()
            if not code_raw or not name:
                continue
            if market == "1":
                full_code = f"sh{code_raw}"
            elif market == "0":
                full_code = f"sz{code_raw}"
            elif market == "2" or code_raw.startswith(("4", "8", "92")):
                full_code = f"bj{code_raw}"
            else:
                full_code = normalize_stock_code(code_raw)
            if not full_code.startswith(("sh", "sz", "bj")) or full_code in seen:
                continue
            seen.add(full_code)
            results.append({"code": full_code, "name": name})
        return results
    except Exception as e:
        print(f"[market] search error: {e}")
        return []


@coalesce_requests
async def get_stock_kline(code: str, days: int = 65) -> List[Dict]:
    """获取股票近N日K线数据（腾讯前复权日K线API，volume单位：手）"""
    norm = normalize_stock_code(code)
    if not norm:
        return []

    cache_key = f"kline:{norm}:{days}"
    cached = await read_market_cache(_kline_cache, cache_key)
    if cached is not None:
        return cached

    end = date.today().strftime("%Y-%m-%d")
    start = (date.today() - timedelta(days=int(days * 2.2))).strftime("%Y-%m-%d")
    url = "http://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    params = {
        "_var": "kline_dayqfq",
        "param": f"{norm},day,{start},{end},{days},qfq",
    }
    try:
        session = await get_http_session()
        async with session.get(
            url,
            params=params,
            headers=_TENCENT_HEADERS,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            text = await resp.text(encoding="utf-8", errors="replace")

        idx = text.find("=")
        if idx < 0:
            return []
        obj = json.loads(text[idx + 1:])
        top = obj.get("data", obj)
        if not isinstance(top, dict):
            return []
        raw = top.get(norm, {})
        if not isinstance(raw, dict):
            return []
        bars = raw.get("qfqday") or raw.get("day") or []
        result = []
        for b in bars[-days:]:
            if len(b) >= 6:
                result.append({
                    "date": b[0],
                    "open": float(b[1]),
                    "close": float(b[2]),
                    "high": float(b[3]),
                    "low": float(b[4]),
                    "volume": float(b[5]),
                })
        await write_market_cache(_kline_cache, cache_key, result)
        return result
    except Exception as e:
        print(f"[market] kline error {norm}: {e}")
        return []


async def fetch_market_indices() -> List[Dict]:
    """获取沪深四大核心指数实时行情（上证、深成、创业板、沪深300）"""
    index_codes = ["sh000001", "sz399001", "sz399006", "sh000300"]
    quotes = await fetch_stocks(index_codes)
    out = []
    for c in index_codes:
        q = quotes.get(c)
        if q:
            out.append({
                "code": c,
                "name": q.get("name", c),
                "price": q.get("price", 0),
                "change": q.get("change", 0),
                "change_pct": q.get("change_pct", 0),
                "amount": q.get("amount", 0),
                "high": q.get("high", 0),
                "low": q.get("low", 0),
                "prev_close": q.get("prev_close", 0),
            })
    return out
