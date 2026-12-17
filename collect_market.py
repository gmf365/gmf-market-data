# -*- coding: utf-8 -*-
"""
GMF 해운금융정보 수집기 v3  (2026-12-17)
  출력: market.json  — 홈페이지 해운금융정보 화면이 그대로 읽는 파일 (화면 데이터 형식 ind{} 로 바로 기록)
        status.json  — 지표별 성공/실패·건수·최신일 (연동 상태 확인용, status.html 이 읽음)
  실행: ECOS_KEY=… FRED_KEY=… EXIM_KEY=… python collect_market.py   (GitHub Actions: 매 영업일 07:30 KST)

  지표(15)  bok 한국 기준금리 · kdb1y 산금채 1년 · usdkrw 원/달러 · fed 미국 기준금리(상단/하단) · sofr · sofr30/90/180
            kcci · kdci · nb_bulk · nb_tank · sh_bulk · sh_tank · brent
  출처      한국은행 ECOS Open API(인증키) · 한국수출입은행 환율 Open API(인증키, 2025-06-25부터 oapi.koreaexim.go.kr)
            FRED API(인증키) · 뉴욕연준 Markets Data API(키 불필요) · 한국해양진흥공사 해운정보서비스(키 불필요, 출처 표시)
  원칙      ① 어떤 지표가 실패해도 나머지는 기록 ② 실패한 지표는 직전 market.json 값을 유지(stale 표시) ③ 하루 1회 호출
"""
import os, re, json, datetime as dt, urllib.request, urllib.parse, traceback

ECOS_KEY = os.environ.get("ECOS_KEY", "").strip()
FRED_KEY = os.environ.get("FRED_KEY", "").strip()
EXIM_KEY = os.environ.get("EXIM_KEY", "").strip()
KST = dt.timezone(dt.timedelta(hours=9))
NOW = dt.datetime.now(KST)
TODAY = NOW.date()
START = "20000101"
END = TODAY.strftime("%Y%m%d")
UA = {"User-Agent": "GMF-market-collector/3.0 (corporate website; project@globalmarifin.com)"}
OUT = "market.json"; STATUS = "status.json"; MANUAL = "manual.json"

STATUS_ROWS = {}        # key -> {ok, n, last, note, error}
RAW_SNIPPETS = {}       # 첫 연동 시 응답 형식 확인용 (KOBC)

def get(url, as_json=True, headers=None):
    req = urllib.request.Request(url, headers=dict(UA, **(headers or {})))
    with urllib.request.urlopen(req, timeout=40) as r:
        raw = r.read().decode("utf-8", "replace")
    return json.loads(raw) if as_json else raw

def mark(key, series=None, error=None, note=None):
    if error:
        STATUS_ROWS[key] = {"ok": False, "n": 0, "last": None, "error": str(error)[:300], "note": note}
    else:
        STATUS_ROWS[key] = {"ok": True, "n": len(series), "last": series[-1][0] if series else None, "error": None, "note": note}

# ---------------------------------------------------------------- 한국은행 ECOS
def ecos_items(stat):
    url = f"https://ecos.bok.or.kr/api/StatisticItemList/{ECOS_KEY}/json/kr/1/1000/{stat}"
    d = get(url)
    if "RESULT" in d: raise RuntimeError(f"ECOS {d['RESULT'].get('CODE')}: {d['RESULT'].get('MESSAGE')}")
    rows = d.get("StatisticItemList", {}).get("row", [])
    return {r["ITEM_NAME"].replace(" ", ""): r["ITEM_CODE"] for r in rows}

def ecos_find(items, *keywords):
    for name, code in items.items():
        if all(k in name for k in keywords): return code
    raise KeyError(f"ECOS 항목 없음: {keywords} (목록 {list(items)[:8]} …)")

def ecos_series(stat, item, cycle="D"):
    url = f"https://ecos.bok.or.kr/api/StatisticSearch/{ECOS_KEY}/json/kr/1/100000/{stat}/{cycle}/{START}/{END}/{item}"
    d = get(url)
    if "RESULT" in d: raise RuntimeError(f"ECOS {d['RESULT'].get('CODE')}: {d['RESULT'].get('MESSAGE')}")
    out = []
    for r in d.get("StatisticSearch", {}).get("row", []):
        t = r["TIME"]; day = f"{t[:4]}-{t[4:6]}-{t[6:8]}" if len(t) == 8 else t
        try: out.append([day, float(r["DATA_VALUE"])])
        except (ValueError, TypeError): pass
    out.sort(); return out

# ---------------------------------------------------------------- 한국수출입은행 환율 (당일 고시 · 영업일 11시 이후 · 하루 1,000회 제한)
EXIM_URL = "https://oapi.koreaexim.go.kr/site/program/financial/exchangeJSON"   # 2025-06-25 도메인 변경(구 www.* 는 2026-04-30 종료)
def exim_usd(date=None):
    d = (date or TODAY).strftime("%Y%m%d")
    rows = get(EXIM_URL + "?" + urllib.parse.urlencode({"authkey": EXIM_KEY, "searchdate": d, "data": "AP01"}))
    if isinstance(rows, dict) and rows.get("RESULT") not in (None, 1):
        raise RuntimeError(f"수출입은행 RESULT {rows.get('RESULT')} (2 요청오류 · 3 인증키 오류 · 4 호출 한도)")
    for row in rows or []:
        if row.get("result") not in (None, 1): raise RuntimeError(f"수출입은행 result {row.get('result')}")
        if row.get("cur_unit") == "USD":
            f = lambda s: float(str(s).replace(",", ""))
            return {"deal": f(row["deal_bas_r"]), "send": f(row["tts"]), "recv": f(row["ttb"]), "date": (date or TODAY).isoformat()}
    return None   # 휴일·11시 이전: 빈 목록 → 전 영업일 값 유지

# ---------------------------------------------------------------- FRED
def fred(series):
    url = "https://api.stlouisfed.org/fred/series/observations?" + urllib.parse.urlencode(
        {"series_id": series, "api_key": FRED_KEY, "file_type": "json", "observation_start": "2000-01-01"})
    d = get(url)
    if "error_message" in d: raise RuntimeError(f"FRED: {d['error_message']}")
    return [[o["date"], float(o["value"])] for o in d["observations"] if o["value"] not in (".", "")]

# ---------------------------------------------------------------- 뉴욕연준 (키 불필요)
def nyfed_sofr(n=3000):
    d = get(f"https://markets.newyorkfed.org/api/rates/secured/sofr/last/{n}.json")["refRates"]
    return sorted([[x["effectiveDate"], float(x["percentRate"])] for x in d])

def nyfed_sofr_avg(n=3000):
    d = sorted(get(f"https://markets.newyorkfed.org/api/rates/secured/sofrai/last/{n}.json")["refRates"], key=lambda x: x["effectiveDate"])
    pick = lambda k: [[x["effectiveDate"], float(x[k])] for x in d if x.get(k) not in (None, "")]
    return pick("average30day"), pick("average90day"), pick("average180day")

# ---------------------------------------------------------------- 한국해양진흥공사 해운정보서비스 (공공데이터포털 15131881·15131503 등록 제공 URL)
KOBC_KCCI = "https://www.kobc.or.kr/ebz/shippinginfo/timeseries/gridList.do?mId=0304000000"
KOBC_KDCI = "https://www.kobc.or.kr/ebz/shippinginfo/kdci/gridList.do?mId=0301000000"
KOBC_PRICE = {   # 신조선가 mId=0401000000 · 중고선가 mId=0402000000, 건화물선 sln/ · 유조선 stn/ (2026-12-09 확인)
    ("nb", "건화물선"): "https://www.kobc.or.kr/ebz/shippinginfo/sln/gridList.do?mId=0401000000",
    ("nb", "유조선"):   "https://www.kobc.or.kr/ebz/shippinginfo/stn/gridList.do?mId=0401000000",
    ("sh", "건화물선"): "https://www.kobc.or.kr/ebz/shippinginfo/sln/gridList.do?mId=0402000000",
    ("sh", "유조선"):   "https://www.kobc.or.kr/ebz/shippinginfo/stn/gridList.do?mId=0402000000",
}
DATE_RE = re.compile(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})")

def _num(s):
    s = re.sub(r"[^\d.\-]", "", str(s))
    return float(s) if s not in ("", "-", ".") else None

def _walk_json(obj, found):
    """JSON 어딘가에 [{날짜, 값…}, …] 형태의 목록이 있으면 모두 수집"""
    if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
        found.append(obj)
    if isinstance(obj, dict):
        for v in obj.values(): _walk_json(v, found)
    elif isinstance(obj, list):
        for v in obj: _walk_json(v, found)

def parse_kobc(raw, tag):
    """응답이 JSON이든 HTML 표든 {'composite': [[date,v],…], 'sub': {열이름: [[date,v],…]}} 로 정규화.
       첫 연동 때 형식이 다르면 status.json 의 raw 조각을 보고 보정."""
    raw = raw.strip(); RAW_SNIPPETS[tag] = raw[:1200]
    out = {"composite": [], "sub": {}}
    if raw[:1] in "[{":
        found = []; _walk_json(json.loads(raw), found)
        rows = max(found, key=len) if found else []
        for r in rows:
            dkey = next((k for k, v in r.items() if isinstance(v, str) and DATE_RE.search(v)), None)
            if not dkey: continue
            m = DATE_RE.search(r[dkey]); day = f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}"
            nums = [(k, _num(v)) for k, v in r.items() if k != dkey and _num(v) is not None]
            if not nums: continue
            out["composite"].append([day, nums[0][1]])
            for k, v in nums: out["sub"].setdefault(k, []).append([day, v])
    else:
        trs = re.findall(r"<tr[^>]*>(.*?)</tr>", raw, re.S)
        table = [[re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)] for tr in trs]
        table = [r for r in table if r]
        head = next((r for r in table if len(r) >= 2 and not DATE_RE.search(r[0])), None) or []
        for r in table:
            if len(r) < 2 or not DATE_RE.search(r[0]): continue
            m = DATE_RE.search(r[0]); day = f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}"
            v = _num(r[1])
            if v is None: continue
            out["composite"].append([day, v])
            for h, c in zip(head[1:], r[1:]):
                vv = _num(c)
                if vv is not None and h: out["sub"].setdefault(h, []).append([day, vv])
    out["composite"] = sorted({d: v for d, v in out["composite"]}.items())
    out["composite"] = [list(x) for x in out["composite"]]
    for k in list(out["sub"]): out["sub"][k] = [list(x) for x in sorted({d: v for d, v in out["sub"][k]}.items())]
    return out

def kobc(url, tag):
    return parse_kobc(get(url, as_json=False), tag)

def routes(d):
    """운임지수: 첫 열(종합)을 뺀 항로·선형별 시계열"""
    keys = list(d["sub"]); return {k: d["sub"][k] for k in keys[1:]} or None

TANKER = ("vlcc", "suezmax", "aframax", "mr", "lr", "tank", "탱커", "유조")

# ---------------------------------------------------------------- 화면 형식
def ind(label, unit, freq, kind, series, src, nd, sub=None, note=None, short=None, mode="auto"):
    o = {"label": label, "unit": unit, "freq": freq, "kind": kind, "series": series, "src": src, "nd": nd, "short": short or label, "mode": mode}
    if sub: o["sub"] = sub
    if note: o["note"] = note
    return o

SECTIONS = [
  {"id": "fin", "name": "금융정보", "groups": [
      {"id": "kr", "name": "한국 금리 · 환율", "ids": ["bok", "kdb1y", "usdkrw"], "chart": ["bok", "kdb1y"], "chartTitle": "한국 기준금리 · 산금채 1년"},
      {"id": "us", "name": "미국 금리", "ids": ["fed", "sofr", "sofr30", "sofr90", "sofr180"], "chart": ["fed", "sofr"], "chartTitle": "미국 기준금리(상단) · Overnight SOFR"}]},
  {"id": "ship", "name": "해운시황정보", "groups": [
      {"id": "frt", "name": "운임", "ids": ["kcci", "kdci"], "chart": ["kcci"], "chartTitle": "KCCI 컨테이너선 운임지수"},
      {"id": "prc", "name": "선가", "ids": ["nb_bulk", "nb_tank", "sh_bulk", "sh_tank"], "chart": ["nb_bulk", "sh_bulk"], "chartTitle": "건화물선 신조선가 · 중고선가 (대표 선형)"},
      {"id": "fuel", "name": "연료", "ids": ["brent"], "chart": ["brent"], "chartTitle": "Brent 유가"}]},
]

def load_prev():
    try: return json.load(open(OUT, encoding="utf-8"))
    except Exception: return {}

def attempt(key, fn, build):
    """fn() 으로 자료를 받고 build(data) 로 화면 항목을 만든다. 실패하면 직전 값 유지(stale)."""
    try:
        data = fn(); item = build(data)
        if not item.get("series"): raise RuntimeError("수신 자료 없음(0건)")
        mark(key, item["series"]); return item
    except Exception as e:
        prev = (PREV.get("ind") or {}).get(key)
        if prev and prev.get("series"):
            prev = dict(prev); prev["mode"] = "stale"; prev["note"] = (prev.get("note") or "") + f" · 직전 수집값 유지({PREV.get('asof')})"
            mark(key, error=f"{type(e).__name__}: {e}", note="직전 값 유지"); return prev
        mark(key, error=f"{type(e).__name__}: {e}", note="표시 안 됨"); return None

def main():
    global PREV
    PREV = load_prev()
    manual = json.load(open(MANUAL, encoding="utf-8")) if os.path.exists(MANUAL) else {}
    I = {}

    # --- 한국 금리 · 환율
    I["bok"] = attempt("bok", lambda: ecos_series("722Y001", "0101000"),
                       lambda s: ind("한국 기준금리", "%", "D", "step", s, "한국은행 ECOS", 2, note="금융통화위원회 결정"))
    I["kdb1y"] = attempt("kdb1y", lambda: ecos_series("817Y002", ecos_find(ecos_items("817Y002"), "산금채", "1년")),
                         lambda s: ind("산금채 1년", "%", "D", "line", s, "한국은행 ECOS 시장금리(일별)", 3))
    def usd():
        s = ecos_series("731Y001", "0000001")
        try:
            ex = exim_usd()
            if ex and (not s or s[-1][0] < ex["date"]): s.append([ex["date"], ex["deal"]])
            STATUS_ROWS["usdkrw_today"] = {"ok": bool(ex), "n": 1 if ex else 0, "last": ex and ex["date"], "error": None if ex else "당일 고시 전(11시 이전) 또는 휴일", "note": "수출입은행 당일 고시"}
        except Exception as e:
            STATUS_ROWS["usdkrw_today"] = {"ok": False, "n": 0, "last": None, "error": f"{type(e).__name__}: {e}"[:300], "note": "수출입은행 당일 고시 실패 → ECOS 시계열만 사용"}
        return s
    I["usdkrw"] = attempt("usdkrw", usd, lambda s: ind("원/달러 환율", "원", "D", "line", s, "한국수출입은행 고시 · 한국은행 ECOS", 1, note="매매기준율"))

    # --- 미국 금리
    def fedpair(): return fred("DFEDTARU"), fred("DFEDTARL")
    I["fed"] = attempt("fed", fedpair, lambda p: ind("미국 기준금리", "%", "D", "step", p[0], "FRED DFEDTARU · DFEDTARL", 2, sub={"상단": p[0], "하단": p[1]}, note="연방기금 목표범위 상단 기준"))
    I["sofr"] = attempt("sofr", nyfed_sofr, lambda s: ind("Overnight SOFR", "%", "D", "line", s, "Federal Reserve Bank of New York", 2))
    AVG = {}
    try: a = nyfed_sofr_avg(); AVG = {"sofr30": a[0], "sofr90": a[1], "sofr180": a[2]}
    except Exception as e: globals()["AVG_ERR"] = f"{type(e).__name__}: {e}"
    def avg_of(k):
        if k not in AVG: raise RuntimeError("평균 SOFR 수신 실패: " + globals().get("AVG_ERR", "") if not AVG else "자료 없음")
        return AVG[k]
    for k, lbl, note in (("sofr30", "30일 평균 SOFR", "과거 30일 복리평균 · CME Term SOFR 1M과 다름"), ("sofr90", "90일 평균 SOFR", "과거 90일 복리평균 · CME Term SOFR 3M과 다름"), ("sofr180", "180일 평균 SOFR", "과거 180일 복리평균 · CME Term SOFR 6M과 다름")):
        I[k] = attempt(k, (lambda k=k: avg_of(k)), (lambda s, lbl=lbl, note=note: ind(lbl, "%", "D", "line", s, "Federal Reserve Bank of New York", 3, note=note)))

    # --- 운임지수
    I["kcci"] = attempt("kcci", lambda: kobc(KOBC_KCCI, "kcci"),
                        lambda d: ind("KCCI 컨테이너선 운임지수", "pt", "W", "line", d["composite"], "한국해양진흥공사 · 매주 월요일 14시", 0, sub=routes(d), short="KCCI"))
    I["kdci"] = attempt("kdci", lambda: kobc(KOBC_KDCI, "kdci"),
                        lambda d: ind("KDCI 건화물선 운임지수", "pt", "D", "line", d["composite"], "한국해양진흥공사 · 매일 16시", 0, sub=routes(d), short="KDCI"))

    # --- 선가 (대표 = 첫 열: Capesize / VLCC)
    def price(kind, typ, key, label, short):
        def fn():
            d = kobc(KOBC_PRICE[(kind, typ)], key)
            subs = d["sub"] or ({"대표": d["composite"]} if d["composite"] else {})
            m = manual.get(key) or {}
            if not subs and m.get("series"): subs = {m.get("lead", "대표"): m["series"]}
            if not subs: raise RuntimeError("선가 표 파싱 결과 0건 — status.json raw 조각 확인")
            return subs
        def build(subs):
            lead = next(iter(subs))
            return ind(label, "USD M", "W", "line", subs[lead], "한국해양진흥공사 선가정보", 2, sub=subs, note=f"대표: {lead}", short=short)
        return attempt(key, fn, build)
    I["nb_bulk"] = price("nb", "건화물선", "nb_bulk", "건화물선 신조선가", "신조 건화물선")
    I["nb_tank"] = price("nb", "유조선", "nb_tank", "유조선 신조선가", "신조 유조선")
    I["sh_bulk"] = price("sh", "건화물선", "sh_bulk", "건화물선 중고선가", "중고 건화물선")
    I["sh_tank"] = price("sh", "유조선", "sh_tank", "유조선 중고선가", "중고 유조선")

    # --- 연료
    I["brent"] = attempt("brent", lambda: fred("DCOILBRENTEU"), lambda s: ind("Brent 유가", "USD/bbl", "D", "line", s, "FRED DCOILBRENTEU (EIA)", 2))

    I = {k: v for k, v in I.items() if v}
    # 화면에 없는 지표가 빠지면 해당 그룹에서도 제외
    sections = []
    for sec in SECTIONS:
        gs = []
        for g in sec["groups"]:
            ids = [i for i in g["ids"] if i in I]
            if ids: gs.append(dict(g, ids=ids, chart=[c for c in g["chart"] if c in I] or ids[:1]))
        if gs: sections.append(dict(sec, groups=gs))

    lasts = [v["series"][-1][0] for v in I.values() if v.get("series")]
    out = {"sample": False, "asof": max(lasts) if lasts else TODAY.isoformat(), "updated": NOW.strftime("%Y-%m-%dT%H:%M"),
           "ind": I, "sections": sections, "attribution": "한국은행 ECOS · 한국수출입은행 · FRED(세인트루이스 연준) · Federal Reserve Bank of New York · 한국해양진흥공사 해운정보서비스"}
    if I:
        json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    ok = sum(1 for r in STATUS_ROWS.values() if r["ok"]); total = len(STATUS_ROWS)
    status = {"run_at": NOW.strftime("%Y-%m-%dT%H:%M+09:00"), "written": bool(I), "indicators": len(I), "ok": ok, "total": total,
              "rows": STATUS_ROWS, "raw": RAW_SNIPPETS, "keys_present": {"ECOS_KEY": bool(ECOS_KEY), "FRED_KEY": bool(FRED_KEY), "EXIM_KEY": bool(EXIM_KEY)}}
    json.dump(status, open(STATUS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # GitHub Actions 요약(Actions 화면에서 바로 보임)
    lines = [f"## 해운금융정보 수집 결과 — {status['run_at']}", "", f"- 지표 {len(I)}개 기록 · 항목 성공 {ok}/{total}", "", "| 항목 | 결과 | 건수 | 최신일 | 비고 |", "|---|---|---|---|---|"]
    for k, r in STATUS_ROWS.items():
        lines.append(f"| {k} | {'성공' if r['ok'] else '실패'} | {r['n']} | {r['last'] or ''} | {(r['error'] or r['note'] or '').replace('|', '/')} |")
    summ = "\n".join(lines); print(summ)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(summ + "\n")

if __name__ == "__main__":
    PREV = {}
    try: main()
    except Exception:
        traceback.print_exc()
        json.dump({"run_at": NOW.strftime("%Y-%m-%dT%H:%M+09:00"), "written": False, "fatal": traceback.format_exc()[-1500:]}, open(STATUS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        raise
