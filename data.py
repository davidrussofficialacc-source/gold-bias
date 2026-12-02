"""Free market data: prices (Yahoo), GLD options -> gold levels, economic calendar, headlines."""
from __future__ import annotations

import datetime as dt
import json
import math
import threading
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser
import requests
import yfinance as yf

ET = ZoneInfo("America/New_York")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"}

TICKERS = {
    "gold": "GC=F",
    "silver": "SI=F",
    "dxy": "DX-Y.NYB",
    "tnx": "^TNX",
    "vix": "^VIX",
    "tip": "TIP",
    "es": "ES=F",
    "btc": "BTC-USD",
    "gld": "GLD",
    "tasi": "^TASI.SR",
}

_cache: dict = {}
_lock = threading.Lock()


def now_et() -> dt.datetime:
    return dt.datetime.now(ET)


def cached(key, ttl: float, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (time.time(), val)
    return val


# ---------------------------------------------------------------- prices

BAR_ISSUES: dict = {}       # (ticker, interval) -> what clean_bars() removed on the last download


def clean_bars(h):
    """Drop price bars that can't be right, and say how many (AUDIT_REPORT D3): out-of-order or duplicate
    timestamps, missing / infinite / zero / negative prices, a high below the low, or an open/close outside
    the bar's own high-low range. Nothing is invented or filled in; bad bars are simply left out."""
    import numpy as np
    report = {"rows": int(len(h))}
    if not h.index.is_monotonic_increasing:
        report["out_of_order"] = True
        h = h.sort_index()
    dup = h.index.duplicated(keep="last")
    report["duplicates"] = int(dup.sum())
    h = h[~dup]
    cols = [c for c in ("Open", "High", "Low", "Close") if c in h.columns]
    vals = h[cols].astype(float)
    bad = ~np.isfinite(vals).all(axis=1) | (vals <= 0).any(axis=1)
    if {"High", "Low"} <= set(cols):
        hi, lo, tol = vals["High"], vals["Low"], vals["High"].abs() * 1e-6
        bad |= hi < lo - tol
        for c in ("Open", "Close"):
            if c in cols:
                bad |= (vals[c] > hi + tol) | (vals[c] < lo - tol)
    report["invalid"] = int(bad.sum())
    return h[~bad], report


def history(ticker: str, period: str, interval: str, ttl: float = 180):
    def fetch():
        h = yf.Ticker(ticker).history(period=period, interval=interval, auto_adjust=False)
        if h is None or h.empty:
            return h
        h = h.dropna(subset=["Close"])
        h.index = h.index.tz_convert(ET) if h.index.tz is not None else h.index.tz_localize(ET)
        h, report = clean_bars(h)
        BAR_ISSUES[(ticker, interval)] = report
        return h
    return cached(("h", ticker, period, interval), ttl, fetch)


def snapshot() -> dict:
    """Last price, last-session change, 5-day change and averages for every tracked ticker."""
    def build():
        out = {}
        for key, t in TICKERS.items():
            try:
                daily = history(t, "1y", "1d", ttl=900)
                intra = history(t, "5d", "15m", ttl=120)
                closes = daily["Close"]
                last = float(intra["Close"].iloc[-1]) if intra is not None and len(intra) else float(closes.iloc[-1])
                last_time = intra.index[-1] if intra is not None and len(intra) else closes.index[-1]
                prev = float(closes.iloc[-2])
                # If today's daily bar has not printed yet, the last daily close is the previous session.
                if closes.index[-1].date() < last_time.date():
                    prev = float(closes.iloc[-1])
                out[key] = {
                    "ticker": t,
                    "last": last,
                    "time": last_time.isoformat(),
                    "prev_close": prev,
                    "chg1": last / prev - 1,
                    "chg5": last / float(closes.iloc[-6]) - 1 if len(closes) > 6 else 0.0,
                    "sma20": float(closes.iloc[-20:].mean()),
                    "sma50": float(closes.iloc[-50:].mean()),
                    "sma200": float(closes.iloc[-200:].mean()) if len(closes) >= 200 else None,
                    "hi20": float(daily["High"].iloc[-20:].max()),
                    "lo20": float(daily["Low"].iloc[-20:].min()),
                }
            except Exception as e:  # one bad ticker should not break the dashboard
                out[key] = {"ticker": t, "error": str(e)[:200]}
        out["real10"] = _real10_snap()
        return out
    return cached("snapshot", 90, build)


def _real10_snap() -> dict:
    """Official 10y real yield: last two prints. 'fresh' means it covers the latest completed
    US session (same date as TIP's last daily bar); otherwise the engine falls back to TIP."""
    try:
        s = real_yields(now_et().year - 1)
        tip_last = history("TIP", "1y", "1d", ttl=900).index[-1].date()
        return {"last": float(s.iloc[-1]), "prev_close": float(s.iloc[-2]), "date": s.index[-1].date().isoformat(),
                "fresh": s.index[-1].date() >= tip_last, "source": "US Treasury"}
    except Exception as e:
        return {"error": str(e)[:200]}


def positioning() -> dict:
    """CFTC managed-money (hedge fund) positioning in COMEX gold. Shown as context only: it did not
    predict gold's next move in backtests, so it does not vote."""
    try:
        df = cot_gold()
        last = df.iloc[-1]
        hist = df["net_pct"].iloc[-157:-1]
        rank = float((hist < last["net_pct"]).mean())
        return {"date": last["date"].date().isoformat(), "net_contracts": int(last["net"]),
                "net_pct_oi": round(float(last["net_pct"]) * 100, 1),
                "week_change_pct_oi": round(float(last["net_pct"] - df["net_pct"].iloc[-2]) * 100, 1),
                "rank_3y": round(rank * 100)}
    except Exception as e:
        return {"error": str(e)[:200]}


def price_at(ticker: str, when: dt.datetime, side: str = "after") -> tuple[float, dt.datetime] | None:
    """Open of the first 15m bar at/after `when` (side='after') or close of the last bar before it."""
    h = history(ticker, "1mo", "15m", ttl=300)
    if h is None or h.empty:
        return None
    if side == "after":
        sub = h[h.index >= when]
        if sub.empty:
            return None
        return float(sub["Open"].iloc[0]), sub.index[0].to_pydatetime()
    sub = h[h.index < when]
    if sub.empty:
        return None
    return float(sub["Close"].iloc[-1]), sub.index[-1].to_pydatetime()


def session_bars(ticker: str, start: dt.datetime, end: dt.datetime):
    """The 15-minute bars in [start, end), or None."""
    h = history(ticker, "1mo", "15m", ttl=300)
    if h is None or h.empty:
        return None
    seg = h[(h.index >= start) & (h.index < end)]
    return seg if len(seg) else None


def bar_count(ticker: str, start: dt.datetime, end: dt.datetime) -> int | None:
    """How many 15-minute bars exist in [start, end): used to spot holiday / early-close / gappy sessions."""
    h = history(ticker, "1mo", "15m", ttl=300)
    if h is None or h.empty:
        return None
    return int(((h.index >= start) & (h.index < end)).sum())


def move_since(ticker: str, start: dt.datetime) -> float | None:
    """Percent move from the first bar at/after `start` to the latest bar."""
    h = history(ticker, "5d", "15m", ttl=120)
    if h is None or h.empty:
        return None
    sub = h[h.index >= start]
    if len(sub) < 1:
        return None
    return float(sub["Close"].iloc[-1]) / float(sub["Open"].iloc[0]) - 1


def intraday_series(ticker: str = "GC=F", hours: int = 36) -> list[dict]:
    h = history(ticker, "5d", "15m", ttl=120)
    if h is None or h.empty:
        return []
    cutoff = h.index[-1] - dt.timedelta(hours=hours)
    sub = h[h.index >= cutoff]
    return [{"t": i.isoformat(), "c": round(float(c), 2)} for i, c in zip(sub.index, sub["Close"])]


# ---------------------------------------------------------------- official free macro data

CACHE_DIR = __import__("pathlib").Path(__file__).parent / "data" / "cache"
TREASURY_REAL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
                 "{y}/all?type=daily_treasury_real_yield_curve&field_tdr_date_value={y}&page&_format=csv")


def real_yields(start_year: int = 2010):
    """US Treasury 10-year real yield (TIPS par curve), daily, as a pandas Series in percent.
    Past years are cached on disk; the current year is refreshed every 6 hours."""
    import io
    import pandas as pd

    def year(y: int):
        path = CACHE_DIR / f"real_{y}.csv"
        if y < now_et().year and path.exists():
            text = path.read_text()
        else:
            r = requests.get(TREASURY_REAL.format(y=y), headers=UA, timeout=30)
            r.raise_for_status()
            text = r.text
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        df = pd.read_csv(io.StringIO(text))
        return pd.Series(df["10 YR"].values, index=pd.to_datetime(df["Date"], format="%m/%d/%Y"))

    def build():
        parts = [year(y) for y in range(start_year, now_et().year + 1)]
        s = pd.concat(parts).sort_index()
        return s[~s.index.duplicated(keep="last")].astype(float)
    return cached(("real", start_year), 6 * 3600, build)


CFTC_URL = ("https://publicreporting.cftc.gov/resource/72hh-3qpy.json?$select=report_date_as_yyyy_mm_dd,"
            "open_interest_all,m_money_positions_long_all,m_money_positions_short_all"
            "&$where=cftc_contract_market_code='088691'&$order=report_date_as_yyyy_mm_dd&$limit=5000")


def cot_gold():
    """CFTC Disaggregated COT for COMEX gold: managed-money (hedge fund) net position as % of open
    interest. Data is as of Tuesday and released Friday 15:30 ET, so 'available' is report date + 3 days."""
    import pandas as pd

    def build():
        r = requests.get(CFTC_URL, headers=UA, timeout=30)
        r.raise_for_status()
        df = pd.DataFrame(r.json())
        df["date"] = pd.to_datetime(df["report_date_as_yyyy_mm_dd"]).dt.tz_localize(None).dt.normalize()
        for c in ("open_interest_all", "m_money_positions_long_all", "m_money_positions_short_all"):
            df[c] = df[c].astype(float)
        df["net"] = df["m_money_positions_long_all"] - df["m_money_positions_short_all"]
        df["net_pct"] = df["net"] / df["open_interest_all"]
        df["available"] = df["date"] + pd.Timedelta(days=3)
        return df[["date", "available", "net", "net_pct", "open_interest_all"]].reset_index(drop=True)
    return cached("cot", 6 * 3600, build)


# ---------------------------------------------------------------- options -> gold levels

def _npdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _gamma(s: float, k: float, t: float, iv: float, r: float = 0.04) -> float:
    if s <= 0 or k <= 0 or t <= 0 or iv <= 0:
        return 0.0
    d1 = (math.log(s / k) + (r + 0.5 * iv * iv) * t) / (iv * math.sqrt(t))
    return _npdf(d1) / (s * iv * math.sqrt(t))


MIN_STRIKES_WITH_OI = 10      # GLD strikes within 10% of the price that need open interest to build levels


def gold_levels() -> dict:
    """Dealer-gamma style levels from GLD options (free, delayed), converted to GC futures prices.

    Uses the common simplifying assumption that dealers are long calls / short puts to customers,
    so call gamma counts positive and put gamma negative. Treat the result as a rough map, not truth.
    """
    def build():
        snap = snapshot()
        gld_spot = snap.get("gld", {}).get("last")
        gc_spot = snap.get("gold", {}).get("last")
        if not gld_spot or not gc_spot:
            return {"error": "no GLD or gold price"}
        ratio = gc_spot / gld_spot
        tk = yf.Ticker("GLD")
        now = now_et()
        exps = [e for e in tk.options if (dt.date.fromisoformat(e) - now.date()).days <= 35][:6]
        rows = []  # (strike, T, iv, oi, is_call, exp)
        nearest = None
        for e in exps:
            ch = tk.option_chain(e)
            exp_dt = dt.datetime.combine(dt.date.fromisoformat(e), dt.time(16, 0), ET)
            t_years = max((exp_dt - now).total_seconds() / (365 * 24 * 3600), 1 / (365 * 24))
            for df, is_call in ((ch.calls, True), (ch.puts, False)):
                for _, r in df.iterrows():
                    oi = r.get("openInterest") or 0
                    if not oi or math.isnan(oi):
                        continue
                    rows.append([float(r["strike"]), t_years, float(r.get("impliedVolatility") or 0), float(oi), is_call, e,
                                 float(r.get("bid") or 0), float(r.get("ask") or 0), float(r.get("lastPrice") or 0)])
            if nearest is None and t_years * 365 >= 0.7:
                nearest = (e, ch, t_years)
        # Yahoo sometimes blanks open interest (seen 2026-12-02 before the US open: every near strike showed 0).
        # Walls built from the few odd rows left were nonsense (both walls 6301 with gold at 3655), so require
        # open interest on enough strikes near the price before drawing anything.
        near = {r[0] for r in rows if abs(r[0] / gld_spot - 1) <= 0.10}
        if len(near) < MIN_STRIKES_WITH_OI:
            return {"error": "GLD options show almost no open interest right now (Yahoo often blanks it before "
                             "the US open), so the options levels are skipped", "gc_spot": round(gc_spot, 1)}

        # Replace junk IVs (yfinance returns ~0 when the market is closed) with the median of sane ones.
        sane = sorted(r[2] for r in rows if 0.04 < r[2] < 2.5)
        fallback_iv = sane[len(sane) // 2] if sane else 0.18
        for r in rows:
            if not (0.04 < r[2] < 2.5):
                r[2] = fallback_iv

        def total_gex(spot: float) -> float:
            g = 0.0
            for k, t, iv, oi, is_call, *_ in rows:
                v = _gamma(spot, k, t, iv) * oi * 100 * spot * spot * 0.01
                g += v if is_call else -v
            return g

        by_strike: dict[float, list[float]] = {}
        for k, t, iv, oi, is_call, *_ in rows:
            v = _gamma(gld_spot, k, t, iv) * oi * 100 * gld_spot * gld_spot * 0.01
            b = by_strike.setdefault(k, [0.0, 0.0])
            if is_call:
                b[0] += v
            else:
                b[1] -= v
        # Call wall: biggest call gamma at/above spot. Put wall: biggest put gamma at/below spot.
        above = {k: v for k, v in by_strike.items() if k >= gld_spot}
        below = {k: v for k, v in by_strike.items() if k <= gld_spot}
        if not above or not below:
            return {"error": "GLD options cover only one side of the price, so the walls are skipped",
                    "gc_spot": round(gc_spot, 1)}
        call_wall = max(above.items(), key=lambda kv: kv[1][0])[0]
        put_wall = min(below.items(), key=lambda kv: kv[1][1])[0]

        # Gamma flip: where total GEX crosses zero on a grid around spot.
        grid = [gld_spot * (0.90 + 0.0025 * i) for i in range(81)]
        vals = [total_gex(s) for s in grid]
        flip = None
        for i in range(1, len(grid)):
            if (vals[i - 1] < 0) != (vals[i] < 0):
                cand = grid[i - 1] + (grid[i] - grid[i - 1]) * (-vals[i - 1]) / (vals[i] - vals[i - 1])
                if flip is None or abs(cand - gld_spot) < abs(flip - gld_spot):
                    flip = cand
        net_now = total_gex(gld_spot)

        call_oi = sum(r[3] for r in rows if r[4])
        put_oi = sum(r[3] for r in rows if not r[4])

        # Expected move from nearest expiry ATM straddle; max pain for that expiry.
        em = None
        max_pain = None
        exp_label = None
        if nearest:
            exp_label, ch, t_years = nearest
            strikes = sorted(set(ch.calls["strike"]).intersection(ch.puts["strike"]))
            if strikes:
                atm = min(strikes, key=lambda k: abs(k - gld_spot))
                def mid(df, k):
                    r = df[df["strike"] == k].iloc[0]
                    b, a, l = float(r["bid"] or 0), float(r["ask"] or 0), float(r["lastPrice"] or 0)
                    return (b + a) / 2 if b > 0 and a > 0 else l
                straddle = mid(ch.calls, atm) + mid(ch.puts, atm)
                if straddle <= 0:
                    straddle = gld_spot * fallback_iv * math.sqrt(t_years) * 0.8
                em = straddle
                if not (ch.calls["openInterest"].fillna(0).sum() + ch.puts["openInterest"].fillna(0).sum()):
                    strikes = []                     # no open interest on this expiry: no max pain (was its lowest strike)
                pains = []
                for s in strikes:
                    pain = sum(max(0, s - k) * oi for k, oi in zip(ch.calls["strike"], ch.calls["openInterest"].fillna(0)))
                    pain += sum(max(0, k - s) * oi for k, oi in zip(ch.puts["strike"], ch.puts["openInterest"].fillna(0)))
                    pains.append((pain, s))
                max_pain = min(pains)[1] if pains else None

        to_gc = lambda x: round(x * ratio, 1) if x is not None else None
        return {
            "source": "GLD options (delayed, free) converted to GC",
            "ratio": round(ratio, 4),
            "gld_spot": round(gld_spot, 2),
            "gc_spot": round(gc_spot, 1),
            "call_wall": to_gc(call_wall),
            "put_wall": to_gc(put_wall),
            "gamma_flip": to_gc(flip),
            "max_pain": to_gc(max_pain),
            "max_pain_expiry": exp_label,
            "expected_move": to_gc(em),
            "expected_move_expiry": exp_label,
            "regime": "positive" if net_now > 0 else "negative",
            "net_gex_musd": round(net_now / 1e6, 1),
            "put_call_oi": round(put_oi / call_oi, 2) if call_oi else None,
            "atm_iv": round(fallback_iv * 100, 1),
            "expiries": exps,
        }
    try:
        lv = cached("levels", 900, build)
    except Exception as e:
        lv = {"error": str(e)[:200]}
    return _levels_fallback(lv, now_et())


LEVELS_GOOD = Path(__file__).resolve().parent / "data" / "levels_good.json"


def last_us_close(now: dt.datetime) -> dt.datetime:
    """The latest weekday 16:00 ET at or before `now` (when GLD open interest was last settled)."""
    t = now.replace(hour=16, minute=0, second=0, microsecond=0)
    if t > now:
        t -= dt.timedelta(days=1)
    while t.weekday() >= 5:
        t -= dt.timedelta(days=1)
    return t


def _levels_fallback(lv: dict, now: dt.datetime) -> dict:
    """Open interest is settled once a day after the US close, so levels built during the latest US session are
    as current as any. Save each good set; when Yahoo blanks the data (as it often does before the US open),
    carry the latest good set forward, labelled, if it was built during or after that session (from 09:00 ET)."""
    if not lv.get("error"):
        try:
            LEVELS_GOOD.parent.mkdir(exist_ok=True)
            LEVELS_GOOD.write_text(json.dumps({"saved_at": now.isoformat(), "levels": lv}))
        except OSError:
            pass
        return lv
    try:
        saved = json.loads(LEVELS_GOOD.read_text())
        at = dt.datetime.fromisoformat(saved["saved_at"])
    except (OSError, ValueError, KeyError):
        return lv
    if at < last_us_close(now) - dt.timedelta(hours=7):
        return lv                                     # older than the latest US session: too old to use
    out = dict(saved["levels"], carried_from=saved["saved_at"], carried_reason=lv["error"])
    if lv.get("gc_spot"):
        out["gc_spot"] = lv["gc_spot"]               # walls are kept; the gold price is today's
    return out


# ---------------------------------------------------------------- calendar

FF_URLS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]


def calendar() -> list[dict]:
    """USD high/medium impact events (the 'red folder' ones are impact == High)."""
    def build():
        events, seen = [], set()
        for url in FF_URLS:
            try:
                r = requests.get(url, headers=UA, timeout=15)
                if r.status_code != 200:
                    continue
                for e in r.json():
                    if e.get("country") != "USD" or e.get("impact") not in ("High", "Medium"):
                        continue
                    when = dt.datetime.fromisoformat(e["date"]).astimezone(ET)
                    key = (e["title"], when)
                    if key in seen:
                        continue
                    seen.add(key)
                    events.append({
                        "title": e["title"],
                        "time": when.isoformat(),
                        "impact": e["impact"],
                        "forecast": e.get("forecast") or "",
                        "previous": e.get("previous") or "",
                        "actual": e.get("actual") or "",
                    })
            except Exception:
                continue
        events.sort(key=lambda e: e["time"])
        return events
    return cached("calendar", 2 * 3600, build)


# ---------------------------------------------------------------- news

GNEWS = "https://news.google.com/rss/search?q={q}+when:{w}&hl=en-US&gl=US&ceid=US:en"
GNEWS_QUERIES = ["gold+price", "gold+futures+OR+XAUUSD+OR+bullion", "Federal+Reserve+rates", "dollar+treasury+yields"]
OTHER_FEEDS = ["https://www.fxstreet.com/rss/news", "https://www.investing.com/rss/news_11.rss", "https://www.mining.com/feed/"]
KEYWORDS = ("gold", "xau", "bullion", "precious", "fed", "fomc", "powell", "dollar", "yield", "treasur", "inflation",
            "cpi", "pce", "payroll", "jobs", "rate cut", "rate hike", "central bank", "tariff", "geopolit", "war", "silver")
SKIP = ("gold rate today in", "22k", "24k", "18k", "jewel")


def headlines(hours: int | None = None) -> list[dict]:
    def build():
        now = now_et()
        window = hours or (60 if now.weekday() >= 5 or now.weekday() == 0 and now.hour < 9 else 24)
        cutoff = now - dt.timedelta(hours=window)
        items, seen = [], set()
        feeds = [(GNEWS.format(q=q, w="2d" if window > 24 else "1d"), True) for q in GNEWS_QUERIES]
        feeds += [(u, False) for u in OTHER_FEEDS]
        for url, is_google in feeds:
            try:
                f = feedparser.parse(url, request_headers=UA)
            except Exception:
                continue
            for e in f.entries[:60]:
                title = (e.get("title") or "").strip()
                low = title.lower()
                if not title or any(s in low for s in SKIP):
                    continue
                if not is_google and not any(k in low for k in KEYWORDS):
                    continue
                source = ""
                if is_google and " - " in title:
                    title, source = title.rsplit(" - ", 1)
                elif not is_google:
                    source = (f.feed.get("title") or "").split(" ")[0]
                try:
                    pub = parsedate_to_datetime(e.get("published")).astimezone(ET)
                except Exception:
                    continue
                if pub < cutoff:
                    continue
                norm = "".join(ch for ch in title.lower() if ch.isalnum())[:70]
                if norm in seen:
                    continue
                seen.add(norm)
                items.append({"title": title, "source": source, "time": pub.isoformat(), "link": e.get("link", "")})
        items.sort(key=lambda x: x["time"], reverse=True)
        return items[:45]
    return cached(("news", hours), 15 * 60, build)
