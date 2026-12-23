#!/usr/bin/env python3
"""Adds one day of closing prices to prices.json (Foxwise practice portfolio).

Uses only the Python standard library. Data comes from Yahoo Finance's public
daily-bar endpoint. Run by the GitHub workflow in .github/workflows/prices.yml.

Environment:
  TARGET_DATE  optional YYYY-MM-DD to build (default: the latest finished weekday)
  PRICES_FILE  optional path (default: prices.json next to this script)
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.environ.get("PRICES_FILE") or os.path.join(HERE, "prices.json")
KEEP = 60
HOSTS = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]

# Foxwise key -> Yahoo symbols to try, in order
SHARES = {
    "TEVA": ["TEVA.TA"], "LUMI": ["LUMI.TA"], "POLI": ["POLI.TA"],
    "NICE": ["NICE.TA"], "ESLT": ["ESLT.TA"], "ICL": ["ICL.TA"],
    "AAPL": ["AAPL"], "MSFT": ["MSFT"], "NVDA": ["NVDA"], "AMZN": ["AMZN"], "GOOGL": ["GOOGL"],
    "SHEL": ["SHEL.L"], "AZN": ["AZN.L"], "HSBA": ["HSBA.L"],
    "SAP": ["SAP.DE"], "SIE": ["SIE.DE"], "ALV": ["ALV.DE"],
    "TOYOTA": ["7203.T"], "SONY": ["6758.T"], "NINTENDO": ["7974.T"],
    "TENCENT": ["0700.HK"], "BABA": ["9988.HK"], "AIA": ["1299.HK"],
    "RELIANCE": ["RELIANCE.NS"], "INFY": ["INFY.NS"], "HDFCBANK": ["HDFCBANK.NS"],
    "SAMSUNG": ["005930.KS"], "HYNIX": ["000660.KS"], "HYUNDAI": ["005380.KS"],
}
CRYPTO = {"BTC": ["BTC-USD"], "ETH": ["ETH-USD"], "BNB": ["BNB-USD"], "XRP": ["XRP-USD"], "SOL": ["SOL-USD"]}
INDICES = {
    "ta35": ["^TA35.TA", "TA35.TA"], "spx": ["^GSPC"], "ftse": ["^FTSE"], "dax": ["^GDAXI"],
    "nikkei": ["^N225"], "hsi": ["^HSI"], "nifty": ["^NSEI"], "kospi": ["^KS11"],
}
FX = ["USD", "GBP", "EUR", "JPY", "HKD", "INR", "KRW"]  # shekels per one unit
MAX_MOVE = {"share": 12.0, "crypto": 40.0, "index": 15.0}  # bigger daily moves are held back (carried forward) as suspect, as a possible split or bad data


def log(*a):
    print(*a, flush=True)


def fetch_series(symbol, tries=3):
    """-> (list of (local_date, close), currency) or None"""
    last = None
    for n in range(tries):
        host = HOSTS[n % len(HOSTS)]
        url = "https://%s/v8/finance/chart/%s?range=3mo&interval=1d&includePrePost=false" % (
            host, urllib.parse.quote(symbol, safe=""))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (foxwise-prices)", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=25) as r:
                j = json.load(r)
            res = j["chart"]["result"][0]
            off = res["meta"].get("gmtoffset", 0) or 0
            cur = res["meta"].get("currency", "")
            out = []
            for ts, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
                if c is None or c <= 0:
                    continue
                d = (dt.datetime.utcfromtimestamp(ts + off)).date().isoformat()
                out.append((d, float(c)))
            if out:
                # one bar per date (keep the last)
                byday = {}
                for d, c in out:
                    byday[d] = c
                return sorted(byday.items()), cur
            last = "empty"
        except Exception as e:  # noqa
            last = repr(e)
        time.sleep(2 + 3 * n)
    log("  fetch failed:", symbol, last)
    return None


def unit_scale(cur):
    # Tel Aviv quotes agorot (ILA), London pence (GBp / GBX)
    return 0.01 if cur in ("ILA", "GBp", "GBX") else 1.0


def pick(series, scale, target):
    """close on target date and % change vs previous bar; None if no bar for that day"""
    days = [(d, c * scale) for d, c in series if d <= target]
    if not days or days[-1][0] != target:
        return None
    price = days[-1][1]
    pct = None
    if len(days) > 1 and days[-2][1] > 0:
        pct = (price / days[-2][1] - 1) * 100
    return price, pct


def rnd(x):
    return round(x, 2) if x >= 10 else round(x, 4)


def default_target(now=None):
    now = now or dt.datetime.utcnow()
    d = (now - dt.timedelta(hours=22)).date()  # run at ~22:30 UTC -> today; next morning -> yesterday
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d.isoformat()


def build(target, prev):
    p, c, idx, fx = {}, {}, {}, {}
    carried, ok_shares = [], 0

    def take(key, syms, kind, store, divide=1.0):
        nonlocal ok_shares
        for s in syms:
            got = fetch_series(s)
            if not got:
                continue
            series, cur = got
            r = pick(series, unit_scale(cur), target)
            if not r:
                log("  no bar for %s on %s; latest bars: %s (%s)" % (s, target, series[-3:], cur))
                continue
            price, pct = r
            if pct is not None and abs(pct) > MAX_MOVE[kind]:
                log("  suspect move, held back:", key, round(pct, 1), "%")
                break
            store[key] = rnd(price)
            if pct is not None:
                c[key] = round(pct, 2)
            if kind == "share":
                ok_shares += 1
            return True
        return False

    for k, s in SHARES.items():
        if not take(k, s, "share", p):
            carried.append(k)
    for k, s in CRYPTO.items():
        if not take(k, s, "crypto", p):
            carried.append(k)
    for k, s in INDICES.items():
        if not take(k, s, "index", idx):
            carried.append(k)

    # bitcoin index mirrors the coin
    if "BTC" in p:
        idx["btc"] = p["BTC"]
        if "BTC" in c:
            c["btc"] = c["BTC"]
    else:
        carried.append("btc")

    # exchange rates: shekels per one unit, direct pair or cross through the dollar
    usd_ils = None
    for cur in FX:
        got = fetch_series("%sILS=X" % cur)
        r = pick(got[0], 1.0, target) if got else None
        if not r and got:  # use the latest bar on or before the target if the FX bar is missing that day
            days = [x for x in got[0] if x[0] <= target]
            r = (days[-1][1], None) if days else None
        if r:
            fx[cur] = float("%.6g" % r[0])
            if cur == "USD":
                usd_ils = fx[cur]
    for cur in FX:
        if cur in fx or cur == "USD":
            continue
        got = fetch_series("USD%s=X" % cur)  # units of cur per dollar
        days = [x for x in got[0] if x[0] <= target] if got else []
        if days and usd_ils:
            fx[cur] = float("%.6g" % (usd_ils / days[-1][1]))

    for k in list(prev["p"]):
        if k not in p:
            p[k] = prev["p"][k]
            if k not in carried:
                carried.append(k)
    for k in list(prev["idx"]):
        if k not in idx:
            idx[k] = prev["idx"][k]
            if k not in carried:
                carried.append(k)
    for k in list(prev["fx"]):
        if k not in fx:
            fx[k] = prev["fx"][k]
            carried.append("fx:" + k)

    doc = {"d": target, "fx": fx, "idx": idx, "p": p, "c": c, "sources": ["https://finance.yahoo.com/"]}
    return doc, ok_shares, carried


def main():
    target = os.environ.get("TARGET_DATE") or default_target()
    log("target date:", target)
    if dt.date.fromisoformat(target).weekday() >= 5:
        log("weekend, nothing to do")
        return 0
    with open(FILE, encoding="utf-8") as f:
        docs = json.load(f)
    docs = sorted([x for x in docs if x.get("d")], key=lambda x: x["d"], reverse=True)
    older = [x for x in docs if x["d"] < target]
    if not older:
        log("no earlier day to use as a template")
        return 1
    have = next((x for x in docs if x["d"] == target), None)
    # A retry for a day already saved starts from that day, so it can only add figures, never lose them.
    doc, ok_shares, carried = build(target, have or older[0])
    if have:
        for k, v in have.get("c", {}).items():
            doc["c"].setdefault(k, v)
    log("shares confirmed: %d of %d" % (ok_shares, len(SHARES)))
    log("carried forward:", ", ".join(carried) or "none")
    if have and ok_shares * 2 < len(SHARES):
        log("retry found little new data; keeping the day already saved")
        return 0
    if ok_shares * 2 < len(SHARES):
        log("FAILED: fewer than half of the shares could be confirmed; nothing written")
        return 1
    if any(not isinstance(v, (int, float)) or v <= 0 for part in ("p", "idx", "fx") for v in doc[part].values()):
        log("FAILED: a figure is missing or not positive; nothing written")
        return 1
    docs = [x for x in docs if x["d"] != target]
    docs.append(doc)
    docs = sorted(docs, key=lambda x: x["d"], reverse=True)[:KEEP]
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(docs, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    os.replace(tmp, FILE)
    log("prices.json now starts at", docs[0]["d"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
