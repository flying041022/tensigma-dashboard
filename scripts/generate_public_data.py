#!/usr/bin/env python3
"""產生 winwinwin 公開版資料 JSON（stdlib only）。

資料來源皆為證交所公開資料：
- etfs.json          STOCK_DAY_ALL + mis all_etf.txt（預估淨值/折溢價）
- dividends.json     ETF e添富配息清單（上市 ETF）
- sector.json        STOCK_DAY_ALL 依產業別彙總成交值占比（歷史存檔算流向）
- institutional.json 三大法人買賣超日報 T86
- margin.json        融資融券 MI_MARGN（歷史存檔算連續增加）
- candidates.json    融資榜/連增/ETF折溢價異常彙整（格式相容 TenSigma fetch_candidates）

抓不到的項目保留舊檔不覆寫；整支永遠 exit 0，避免排程因單一來源失敗而紅燈。
用法：python3 scripts/generate_public_data.py [--only etfs,dividends] [--out .]
"""
import argparse, json, os, re, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

TAIPEI = timezone(timedelta(hours=8))
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
           "Referer": "https://www.twse.com.tw/"}
_last_call = [0.0]

INDUSTRY_NAMES = {'01': '水泥工業', '02': '食品工業', '03': '塑膠工業', '04': '紡織纖維', '05': '電機機械', '06': '電器電纜', '07': '化學工業', '08': '玻璃陶瓷', '09': '造紙工業', '10': '鋼鐵工業', '11': '橡膠工業', '12': '汽車工業', '13': '電子工業', '14': '建材營造', '15': '航運業', '16': '觀光餐旅', '17': '金融保險', '18': '貿易百貨', '19': '綜合', '20': '其他', '21': '化學工業', '22': '生技醫療', '23': '油電燃氣', '24': '半導體', '25': '電腦及週邊設備', '26': '光電業', '27': '通信網路', '28': '電子零組件', '29': '電子通路', '30': '資訊服務', '31': '其他電子', '32': '文化創意', '33': '農業科技', '34': '電子商務', '35': '綠能環保', '36': '數位雲端', '37': '運動休閒', '38': '居家生活', '91': '存託憑證'}


def fetch(url, timeout=30):
    wait = 1.2 - (time.time() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    err = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                _last_call[0] = time.time()
                return r.read().decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"fetch failed {url}: {err}")

def fetch_json(url):
    return json.loads(fetch(url))

def num(v):
    if v is None:
        return None
    s = str(v).replace(",", "").replace("+", "").strip()
    if s in ("", "--", "-", "X", "除權息"):
        return None
    try:
        return float(s)
    except ValueError:
        return None

def roc_date(s):
    """1151215 / 115年12月15日 -> 2026-12-15"""
    s = str(s or "").strip()
    m = re.match(r"^(\d{3})(\d{2})(\d{2})$", s)
    if m:
        return f"{int(m.group(1)) + 1911}-{m.group(2)}-{m.group(3)}"
    m = re.match(r"^(\d{2,3})年(\d{1,2})月(\d{1,2})日$", s)
    if m:
        return f"{int(m.group(1)) + 1911}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    if re.match(r"^\d{8}$", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return None

def now_iso():
    return datetime.now(TAIPEI).isoformat(timespec="seconds")

def write_json(out, name, payload):
    path = os.path.join(out, name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    print(f"[ok] {name}")

def read_old(out, name):
    try:
        with open(os.path.join(out, name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

# ---------- 共用基礎資料 ----------
_cache = {}

def stock_day_all():
    if "sda" not in _cache:
        rows = fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL")
        _cache["sda"] = {r["Code"]: r for r in rows if r.get("Code")}
        _cache["sda_date"] = roc_date(rows[0].get("Date")) if rows else None
    return _cache["sda"], _cache["sda_date"]

def industry_map():
    if "ind" not in _cache:
        m = {}
        try:
            rows = fetch_json("https://openapi.twse.com.tw/v1/opendata/t187ap03_L")
            for r in rows:
                code = r.get("公司代號") or r.get("Code")
                ind = r.get("產業別") or r.get("Industry")
                ind = INDUSTRY_NAMES.get(str(ind).strip().zfill(2), ind)
                if code and ind:
                    m[str(code).strip()] = str(ind).strip()
        except Exception as e:
            print(f"[warn] industry map: {e}")
        _cache["ind"] = m
    return _cache["ind"]

def change_pct(row):
    close, chg = num(row.get("ClosingPrice")), num(row.get("Change"))
    if close is None or chg is None or close - chg == 0:
        return None
    return round(chg / (close - chg) * 100, 2)

ETF_TAGS = [("高息", ["高息", "高股息", "優息", "股息"]), ("主動式", ["主動"]),
            ("債券", ["債"]), ("美國", ["美國", "標普", "那斯達克", "費城", "道瓊"]),
            ("槓桿", ["正2", "槓桿"]), ("反向", ["反1", "反向"]),
            ("貴金屬", ["黃金", "白銀"]), ("REITs", ["REIT", "不動產"])]

def etf_tags(name):
    return [t for t, kws in ETF_TAGS if any(k in name for k in kws)]

# ---------- etfs.json ----------
def gen_etfs(out):
    sda, data_date = stock_day_all()
    nav = {}
    nav_time = None
    try:
        raw = fetch_json("https://mis.twse.com.tw/stock/data/all_etf.txt")
        for group in raw.get("a1", []):
            for x in group.get("msgArray", []):
                nav[x.get("a")] = x
                if x.get("i") and x.get("j"):
                    nav_time = f"{roc_date(x['i'])} {x['j']}"
    except Exception as e:
        print(f"[warn] all_etf.txt: {e}（折溢價將缺值）")
    codes = set(nav) or {c for c in sda if c.startswith("00")}
    etfs = []
    for code in sorted(codes):
        n = nav.get(code, {})
        row = sda.get(code, {})
        name = n.get("b") or row.get("Name") or ""
        close = num(row.get("ClosingPrice")) or num(n.get("e"))
        est_nav = num(n.get("f"))
        premium_pct = num(n.get("g"))
        if premium_pct is None and close and est_nav:
            premium_pct = round((close - est_nav) / est_nav * 100, 2)
        etfs.append({
            "code": code, "name": name, "close": close,
            "change": num(row.get("Change")), "change_percent": change_pct(row),
            "nav": est_nav, "premium_percent": premium_pct,
            "volume_lots": round(num(row.get("TradeVolume")) / 1000, 1) if num(row.get("TradeVolume")) else None,
            "value_yi": round(num(row.get("TradeValue")) / 1e8, 2) if num(row.get("TradeValue")) else None,
            "tags": etf_tags(name),
        })
    if len(etfs) < 50:
        raise RuntimeError(f"ETF 筆數異常 {len(etfs)}")
    write_json(out, "etfs.json", {
        "generated_at": now_iso(), "data_date": data_date, "nav_time": nav_time,
        "source": "證交所 STOCK_DAY_ALL＋ETF 預估淨值揭露（all_etf.txt）",
        "note": "收盤/量/值為最近交易日；預估淨值為投信估算值。非投資建議。",
        "etfs": etfs})
    return etfs

# ---------- dividends.json ----------
def prev_weekday(d):
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d

def gen_dividends(out):
    today = datetime.now(TAIPEI).date()
    rows = []
    for year in (today.year - 1, today.year, today.year + 1):
        html = fetch(f"https://www.twse.com.tw/zh/ETFortune/dividendList?startDate={year}&endDate={year}")
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
            cells = [re.sub(r"<[^>]+>", " ", c).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
            cells = [re.sub(r"\s+", " ", c) for c in cells]
            if len(cells) >= 6 and re.match(r"^[0-9A-Z]{4,6}$", cells[0]):
                ex, pay, amt = roc_date(cells[2]), roc_date(cells[4]), num(cells[5])
                if ex and amt is not None:
                    rows.append({"code": cells[0], "name": cells[1], "ex_date": ex,
                                 "pay_date": pay, "amount": amt})
    if not rows:
        raise RuntimeError("e添富配息清單解析不到資料")
    # 頻率：以近一年除息次數推估
    from collections import Counter
    cnt = Counter(r["code"] for r in rows
                  if today - timedelta(days=370) <= datetime.fromisoformat(r["ex_date"]).date() <= today)
    def freq(code):
        n = cnt.get(code, 0)
        return ("月配" if n >= 10 else "雙月配" if n >= 5 else "季配" if n >= 3
                else "半年配" if n == 2 else "年配" if n == 1 else "未定")
    sda, _ = stock_day_all()
    upcoming = []
    for r in rows:
        ex = datetime.fromisoformat(r["ex_date"]).date()
        if today - timedelta(days=3) <= ex <= today + timedelta(days=60):
            close = num((sda.get(r["code"]) or {}).get("ClosingPrice"))
            upcoming.append({**r,
                "last_buy_date": prev_weekday(ex).isoformat(),
                "frequency": freq(r["code"]),
                "close": close,
                "yield_percent": round(r["amount"] / close * 100, 2) if close else None,
                "amount_status": "實際（e添富公告）"})
    upcoming.sort(key=lambda x: (x["ex_date"], x["code"]))
    # 去重
    seen, dedup = set(), []
    for r in upcoming:
        k = (r["code"], r["ex_date"])
        if k not in seen:
            seen.add(k); dedup.append(r)
    write_json(out, "dividends.json", {
        "generated_at": now_iso(), "data_date": today.isoformat(),
        "source": "證交所 ETF e添富配息清單（僅上市 ETF）",
        "note": "最後買進日為除息日前一平日推算，遇休市請以證交所公告為準；金額以投信公告為準。非投資建議。",
        "dividends": dedup})
    return dedup

# ---------- margin.json（sector/candidates 共用） ----------
def margin_rows():
    if "margin" in _cache:
        return _cache["margin"]
    j = fetch_json("https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?selectType=ALL&response=json")
    table = None
    for t in j.get("tables", []):
        if any(f in ("證券代號","代號") for f in t.get("fields", [])):
            table = t; break
    if not table:
        raise RuntimeError("MI_MARGN 找不到個股表")
    fields = table["fields"]
    def idx(*keys):
        for i, f in enumerate(fields):
            if all(k in f for k in keys):
                return i
        return None
    # 欄位可能帶融資/融券前綴，也可能只有買進/賣出…以出現順序推斷
    i_code = idx("證券代號") if idx("證券代號") is not None else idx("代號")
    i_name = idx("證券名稱") if idx("證券名稱") is not None else idx("名稱")
    i_m_prev, i_m_today = idx("融資", "前日餘額"), idx("融資", "今日餘額")
    i_s_prev, i_s_today = idx("融券", "前日餘額"), idx("融券", "今日餘額")
    if i_m_today is None:  # 無前綴版：前日/今日餘額各出現兩次，先融資後融券
        prevs = [i for i, f in enumerate(fields) if "前日餘額" in f]
        todays = [i for i, f in enumerate(fields) if "今日餘額" in f]
        if len(prevs) >= 2 and len(todays) >= 2:
            i_m_prev, i_s_prev = prevs[0], prevs[1]
            i_m_today, i_s_today = todays[0], todays[1]
    rows = []
    for r in table.get("data", []):
        code = str(r[i_code]).strip()
        if not re.match(r"^\d{4}$", code):
            continue
        rows.append({"code": code, "name": str(r[i_name]).strip(),
                     "margin_prev": num(r[i_m_prev]), "margin_balance": num(r[i_m_today]),
                     "short_prev": num(r[i_s_prev]), "short_balance": num(r[i_s_today])})
    _cache["margin"] = (rows, roc_date(j.get("date")))
    return _cache["margin"]

def gen_margin(out):
    rows, data_date = margin_rows()
    sda, _ = stock_day_all()
    old = read_old(out, "margin.json") or {}
    history = old.get("history") or {}
    history[data_date] = {r["code"]: r["margin_balance"] for r in rows}
    for d in sorted(history)[:-10]:
        del history[d]
    dates = sorted(history)
    def streak(code):
        n = 0
        for i in range(len(dates) - 1, 0, -1):
            a, b = history[dates[i]].get(code), history[dates[i - 1]].get(code)
            if a is not None and b is not None and a > b:
                n += 1
            else:
                break
        return n
    enriched = []
    for r in rows:
        row = sda.get(r["code"], {})
        enriched.append({**r,
            "margin_change": (r["margin_balance"] - r["margin_prev"])
                if None not in (r["margin_balance"], r["margin_prev"]) else None,
            "short_change": (r["short_balance"] - r["short_prev"])
                if None not in (r["short_balance"], r["short_prev"]) else None,
            "close": num(row.get("ClosingPrice")), "change_percent": change_pct(row),
            "margin_streak_up": streak(r["code"])})
    def top(key, reverse=True, n=20):
        return sorted([r for r in enriched if r[key] is not None],
                      key=lambda r: r[key], reverse=reverse)[:n]
    write_json(out, "margin.json", {
        "generated_at": now_iso(), "data_date": data_date,
        "source": "證交所融資融券 MI_MARGN（上市）",
        "note": "單位：張。連續增加天數由本檔歷史快照計算，累積越多天越準。非投資建議。",
        "margin_increase_top": top("margin_change"), "margin_decrease_top": top("margin_change", False),
        "short_increase_top": top("short_change"), "short_decrease_top": top("short_change", False),
        "streak_5d": sorted([r for r in enriched if r["margin_streak_up"] >= 5],
                             key=lambda r: -r["margin_streak_up"]),
        "history": history})
    return enriched, data_date

# ---------- sector.json ----------
def gen_sector(out):
    sda, data_date = stock_day_all()
    ind = industry_map()
    agg = {}
    total = 0.0
    for code, row in sda.items():
        if not re.match(r"^\d{4}$", code):
            continue
        value = num(row.get("TradeValue")) or 0
        if value <= 0:
            continue
        sector = ind.get(code, "其他")
        a = agg.setdefault(sector, {"sector": sector, "value": 0.0, "weighted": 0.0, "stocks": 0})
        pct = change_pct(row)
        a["value"] += value; a["stocks"] += 1
        if pct is not None:
            a["weighted"] += value * pct
        total += value
    if not agg or total <= 0:
        raise RuntimeError("類股彙總失敗")
    # 融資增減（有就加）
    margin_by_sector = {}
    try:
        mrows, _ = margin_rows()
        for r in mrows:
            if None not in (r["margin_balance"], r["margin_prev"]):
                s = ind.get(r["code"], "其他")
                margin_by_sector[s] = margin_by_sector.get(s, 0) + (r["margin_balance"] - r["margin_prev"])
    except Exception as e:
        print(f"[warn] sector margin: {e}")
    old = read_old(out, "sector.json") or {}
    history = old.get("history") or {}
    sectors = []
    for a in agg.values():
        share = round(a["value"] / total * 100, 2)
        sectors.append({"sector": a["sector"], "share_percent": share,
                        "value_yi": round(a["value"] / 1e8, 1),
                        "change_percent": round(a["weighted"] / a["value"], 2) if a["value"] else None,
                        "margin_change_lots": margin_by_sector.get(a["sector"]),
                        "stocks": a["stocks"]})
    history[data_date] = {s["sector"]: s["share_percent"] for s in sectors}
    for d in sorted(history)[:-10]:
        del history[d]
    dates = sorted(history)
    prev = history[dates[-2]] if len(dates) >= 2 else {}
    for s in sectors:
        s["share_change_pt"] = round(s["share_percent"] - prev[s["sector"]], 2) if s["sector"] in prev else None
        s["share_history"] = [history[d].get(s["sector"]) for d in dates]
    sectors.sort(key=lambda s: -s["share_percent"])
    write_json(out, "sector.json", {
        "generated_at": now_iso(), "data_date": data_date,
        "source": "證交所 STOCK_DAY_ALL 依產業別彙總",
        "note": "流向＝成交值占比變化（百分點），非法人淨買賣；歷史由本檔累積。非投資建議。",
        "sectors": sectors, "history": history})
    return sectors

# ---------- institutional.json ----------
def gen_institutional(out):
    j = fetch_json("https://www.twse.com.tw/rwd/zh/fund/T86?selectType=ALL&response=json")
    fields, data = j.get("fields", []), j.get("data", [])
    if not data:
        raise RuntimeError("T86 無資料")
    def find(*keys, exclude=()):
        for i, f in enumerate(fields):
            if all(k in f for k in keys) and not any(x in f for x in exclude):
                return i
        return None
    i_code, i_name = find("證券代號"), find("證券名稱")
    i_foreign = next((i for i, f in enumerate(fields) if f.startswith("外陸資買賣超")), None)
    if i_foreign is None:
        i_foreign = next((i for i, f in enumerate(fields) if f.startswith("外資買賣超")), None)
    i_trust = find("投信", "買賣超")
    i_dealer_self = find("自營商", "買賣超", "自行")
    i_dealer_hedge = find("自營商", "買賣超", "避險")
    i_total = find("三大法人", "買賣超")
    sda, _ = stock_day_all()
    ind = industry_map()
    rows = []
    for r in data:
        code = str(r[i_code]).strip()
        if not re.match(r"^[0-9A-Z]{4,6}$", code):
            continue
        def lots(i):
            v = num(r[i]) if i is not None else None
            return round(v / 1000) if v is not None else None
        i_dealer_total = next((i for i, f in enumerate(fields) if f == "自營商買賣超股數"), None)
        dealer = lots(i_dealer_total)
        if dealer is None:
            ds, dh = lots(i_dealer_self), lots(i_dealer_hedge)
            if ds is not None or dh is not None:
                dealer = (ds or 0) + (dh or 0)
        row = sda.get(code, {})
        rows.append({"code": code, "name": str(r[i_name]).strip(),
                     "foreign_lots": lots(i_foreign), "trust_lots": lots(i_trust),
                     "dealer_lots": dealer, "total_lots": lots(i_total),
                     "close": num(row.get("ClosingPrice")), "change_percent": change_pct(row),
                     "sector": ind.get(code)})
    def top(key, reverse=True, n=20):
        return sorted([r for r in rows if r[key] is not None], key=lambda r: r[key], reverse=reverse)[:n]
    sector_net = {}
    for r in rows:
        if r["sector"] and r["total_lots"] is not None:
            sector_net[r["sector"]] = sector_net.get(r["sector"], 0) + r["total_lots"]
    write_json(out, "institutional.json", {
        "generated_at": now_iso(), "data_date": roc_date(j.get("date")),
        "source": "證交所三大法人買賣超日報 T86（上市）",
        "note": "單位：張。非投資建議。",
        "foreign_buy_top": top("foreign_lots"), "foreign_sell_top": top("foreign_lots", False),
        "trust_buy_top": top("trust_lots"), "trust_sell_top": top("trust_lots", False),
        "dealer_buy_top": top("dealer_lots"), "dealer_sell_top": top("dealer_lots", False),
        "total_buy_top": top("total_lots"), "total_sell_top": top("total_lots", False),
        "sector_net_lots": sorted(
            [{"sector": k, "total_lots": v} for k, v in sector_net.items()],
            key=lambda x: -x["total_lots"])})
    return rows

# ---------- candidates.json（相容 TenSigma 格式） ----------
def gen_candidates(out, margin_enriched=None, margin_date=None, etfs=None):
    if margin_enriched is None:
        margin_enriched, margin_date = gen_margin(out)
    if etfs is None:
        old = read_old(out, "etfs.json")
        etfs = (old or {}).get("etfs") or []
    cands = {}
    def add(code, name, source, signal, strength):
        key = (code, source)
        cands[key] = {"code": code, "name": name, "source": source, "signal": signal,
                      "strength": round(min(strength, 1.0), 2), "as_of": margin_date}
    for r in sorted([x for x in margin_enriched if x["margin_streak_up"] >= 5],
                    key=lambda x: -x["margin_streak_up"])[:30]:
        add(r["code"], r["name"], "margin_streak_5d",
            f"融資連續增加 {r['margin_streak_up']} 日，今日增 {r['margin_change']:.0f} 張",
            0.5 + r["margin_streak_up"] * 0.05)
    for r in sorted([x for x in margin_enriched if x["margin_change"]],
                    key=lambda x: -x["margin_change"])[:20]:
        add(r["code"], r["name"], "margin_top20",
            f"融資單日增加 {r['margin_change']:.0f} 張（前20）", 0.6)
    for e in etfs:
        if e.get("premium_percent") is not None and abs(e["premium_percent"]) >= 2:
            add(e["code"], e["name"], "etf_premium",
                f"ETF 折溢價 {e['premium_percent']:+.2f}%", 0.5)
    lst = sorted(cands.values(), key=lambda x: -x["strength"])[:60]
    write_json(out, "candidates.json", {
        "version": 1, "as_of": margin_date, "generated_at": now_iso(),
        "source_space": "winwinwin 公開版排程",
        "note": "公開市場訊號候選池，僅供 TenSigma 觀察評分與回測記錄，非推薦、非投資建議",
        "candidates": lst})
    return lst

GENERATORS = {"etfs": gen_etfs, "dividends": gen_dividends, "sector": gen_sector,
              "institutional": gen_institutional, "margin": gen_margin}

def gen_news(out):
    """中央社財經 RSS 新聞標題。"""
    import xml.etree.ElementTree as ET
    items = []
    for url, src in [("https://feeds.feedburner.com/rsscna/finance", "中央社財經"),
                     ("https://feeds.feedburner.com/rsscna/technology", "中央社科技")]:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            root = ET.fromstring(urllib.request.urlopen(req, timeout=20).read())
            for it in root.iter("item"):
                t = (it.findtext("title") or "").strip()
                if t:
                    items.append({"title": t, "link": (it.findtext("link") or "").strip(),
                                  "source": src, "published_at": (it.findtext("pubDate") or "").strip()})
        except Exception as e:
            print("news fetch fail", url, e)
    seen, uniq = set(), []
    for i in items:
        if i["title"] not in seen:
            seen.add(i["title"]); uniq.append(i)
    if not uniq:
        return False
    write_json(out, "news.json", {"generated_at": now_iso(), "source": "中央社 RSS",
                                  "note": "標題連結至原文。非投資建議。", "items": uniq[:40]})
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="逗號分隔：etfs,dividends,sector,institutional,margin,candidates,news")
    ap.add_argument("--out", default=".")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    only = [s.strip() for s in args.only.split(",") if s.strip()] or \
        ["etfs", "dividends", "sector", "institutional", "margin", "candidates", "news"]
    results = {}
    for name in only:
        if name in ("candidates", "news"):
            continue
        try:
            results[name] = GENERATORS[name](args.out)
        except Exception as e:  # noqa: BLE001
            print(f"[keep-old] {name}: {e}")
    if "news" in only:
        gen_news(args.out)
    if "candidates" in only:
        try:
            margin_enriched = margin_date = None
            if isinstance(results.get("margin"), tuple):
                margin_enriched, margin_date = results["margin"]
            gen_candidates(args.out, margin_enriched, margin_date, results.get("etfs"))
        except Exception as e:  # noqa: BLE001
            print(f"[keep-old] candidates: {e}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
