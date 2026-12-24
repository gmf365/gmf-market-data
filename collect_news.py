# -*- coding: utf-8 -*-
"""
GMF 뉴스 헤드라인 수집기 v3 (2026-12-24) — 네이버 검색 API(뉴스)
  · 2027-01-25 16시 NAVER API HUB 검색 API 한도 변경 반영
      display 최대 20 · start 최대 181 · sort=date 미제공 · total 최대 200 · 일 5,000건 · 초당 20건
      → 질의당 20건씩 최대 10쪽(=200건) 나눠 받음, 정렬 파라미터 없이 호출(정확도순), 호출 간 0.15초 간격
      → 호출 수: 질의 3개 × 최대 10쪽 = 최대 30회/실행, 하루 3회 실행 = 최대 90회 (한도 5,000의 2%)
  · 2026-07-31부터 신규 키는 네이버 클라우드 플랫폼 「NAVER API HUB」에서만 발급 → 기본 호출 경로 API HUB
      호스트  https://naverapihub.apigw.ntruss.com/search/v1/news
      헤더    X-NCP-APIGW-API-KEY-ID / X-NCP-APIGW-API-KEY      (환경변수 NAVER_APIHUB_KEY_ID / NAVER_APIHUB_KEY)
    구 개발자센터 키(NAVER_ID / NAVER_SECRET)는 2027-06-30까지만 동작 — 둘 다 있으면 API HUB 우선
  · 질의 해운 · 선사 · 조선소 → 당일(KST 0시 이후) 기사 → 제목 유사도로 묶음 → 화제성 순 상위 20건
  · 요약은 API가 주는 발췌문(description)만 사용, 기사 본문은 수집하지 않음(출처 표시 의무 준수)
  · 출력 news.json — 홈페이지가 열릴 때 읽음.  예약: 매일 12:00 · 18:00 KST (.github/workflows/collect.yml)
"""
import os, re, json, html, time, difflib, datetime as dt, urllib.request, urllib.parse, traceback
from email.utils import parsedate_to_datetime

HUB_ID = os.environ.get("NAVER_APIHUB_KEY_ID", "").strip(); HUB_KEY = os.environ.get("NAVER_APIHUB_KEY", "").strip()
DEV_ID = os.environ.get("NAVER_ID", "").strip();            DEV_SECRET = os.environ.get("NAVER_SECRET", "").strip()
KST = dt.timezone(dt.timedelta(hours=9))
NOW = dt.datetime.now(KST)
DAY_START = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
QUERIES = ["해운", "선사", "조선소"]
TOP_N = 20
PAGE = 20          # 2027-01-25부터 display 최대 20
MAX_PAGES = 10     # start 1·21·…·181 (최대 181) → 질의당 최대 200건
GAP = 0.15         # 호출 간격(초) — 초당 20건 한도 대비 여유
KEYWORDS = ["해운", "선사", "조선소", "조선", "선박", "컨테이너", "벌크", "탱커", "LNG선", "용선", "운임", "수주", "신조", "중고선",
            "HMM", "팬오션", "대한해운", "KSS해운", "흥아해운", "장금상선", "고려해운", "SM상선", "해진공", "해양진흥공사", "선박금융", "항만", "해수부", "해양수산부",
            "HD현대", "한화오션", "삼성중공업", "현대미포", "HJ중공업", "대선조선", "케이조선", "머스크", "MSC", "CMA", "하파크", "ONE", "에버그린"]
EXCLUDE = ["조선일보", "조선시대", "조선왕조", "북한 조선", "조선중앙"]
MEDIA = {
    "haesanews": ("해사신문", 1.3), "shippingnewsnet": ("쉬핑뉴스넷", 1.3), "maritimepress": ("한국해운신문", 1.3), "ksg.co.kr": ("코리아쉬핑가제트", 1.3),
    "monthlymaritimekorea": ("해양한국", 1.2), "hdhy.co.kr": ("현대해양", 1.2), "logistics": ("물류신문", 1.1),
    "yna.co.kr": ("연합뉴스", 1.2), "newsis.com": ("뉴시스", 1.1), "news1.kr": ("뉴스1", 1.1), "yonhapnewstv": ("연합뉴스TV", 1.0),
    "hankyung.com": ("한국경제", 1.1), "mk.co.kr": ("매일경제", 1.1), "sedaily.com": ("서울경제", 1.1), "mt.co.kr": ("머니투데이", 1.0),
    "edaily.co.kr": ("이데일리", 1.0), "etoday.co.kr": ("이투데이", 1.0), "fnnews.com": ("파이낸셜뉴스", 1.0), "asiae.co.kr": ("아시아경제", 1.0),
    "busan.com": ("부산일보", 1.1), "kookje.co.kr": ("국제신문", 1.1), "chosun.com": ("조선일보", 1.0), "joongang.co.kr": ("중앙일보", 1.0), "donga.com": ("동아일보", 1.0),
}
OUT = "news.json"; STATUS = "status_news.json"

def naver(query, start=1, display=PAGE):
    params = {"query": query, "display": display, "start": start}          # sort 미지정(정확도순) — 2027-01-25부터 sort=date 미제공
    if HUB_ID and HUB_KEY:
        url = "https://naverapihub.apigw.ntruss.com/search/v1/news?" + urllib.parse.urlencode(dict(params, format="json"))
        headers = {"X-NCP-APIGW-API-KEY-ID": HUB_ID, "X-NCP-APIGW-API-KEY": HUB_KEY}; via = "API HUB"
    elif DEV_ID and DEV_SECRET:
        url = "https://openapi.naver.com/v1/search/news.json?" + urllib.parse.urlencode(params)
        headers = {"X-Naver-Client-Id": DEV_ID, "X-Naver-Client-Secret": DEV_SECRET}; via = "개발자센터(2027-06-30 종료)"
    else:
        raise RuntimeError("네이버 키 없음: NAVER_APIHUB_KEY_ID / NAVER_APIHUB_KEY 를 등록하세요")
    req = urllib.request.Request(url, headers=dict(headers, **{"User-Agent": "GMF-news/3.0 (corporate website; project@globalmarifin.com)"}))
    with urllib.request.urlopen(req, timeout=30) as r:
        body = json.loads(r.read().decode("utf-8"))
    if "errorCode" in body: raise RuntimeError(f"네이버 {body.get('errorCode')}: {body.get('errorMessage')}")
    return body.get("items", []), via

def naver_all(query):
    """질의 1개를 20건씩 최대 10쪽 받아 합침. 첫 쪽 실패는 오류, 2쪽째부터 실패하면 거기까지만 사용"""
    items, via, calls = [], "", 0
    for p in range(MAX_PAGES):
        start = 1 + p * PAGE
        if start > 181: break
        if p: time.sleep(GAP)
        try:
            got, via = naver(query, start=start); calls += 1
        except Exception:
            if p == 0: raise
            break
        items.extend(got)
        if len(got) < PAGE: break                                            # 마지막 쪽
    return items, via, calls

def clean(s): return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()
def norm_title(t):
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)|【[^】]*】", " ", t); t = re.sub(r"[^0-9A-Za-z가-힣 ]", " ", t)
    return re.sub(r"\s+", " ", t).strip().lower()
def media_of(url):
    host = urllib.parse.urlparse(url).netloc.lower()
    for k, v in MEDIA.items():
        if k in host: return v
    return (host.replace("www.", "").split(".")[0], 0.9)

def collect():
    seen, items, via, calls = set(), [], "", 0
    for q in QUERIES:
        got, via, n = naver_all(q); calls += n
        for it in got:
            link = it.get("originallink") or it.get("link"); title = clean(it.get("title")); desc = clean(it.get("description"))
            if not link or link in seen: continue
            try: pub = parsedate_to_datetime(it.get("pubDate")).astimezone(KST)
            except Exception: continue
            if pub < DAY_START or pub > NOW: continue
            text = title + " " + desc
            if any(x in text for x in EXCLUDE) and not any(k in text for k in KEYWORDS if k != "조선"): continue
            if not any(k in text for k in KEYWORDS): continue
            seen.add(link); name, w = media_of(link)
            items.append({"title": title, "summary": desc, "link": link, "source": name, "weight": w, "time": pub.isoformat(timespec="minutes"), "q": q, "key": norm_title(title)})
    return items, via, calls

def cluster(items):
    groups = []
    for it in sorted(items, key=lambda x: x["time"], reverse=True):
        for g in groups:
            if any(difflib.SequenceMatcher(None, it["key"], m["key"]).ratio() >= 0.62 for m in g): g.append(it); break
        else: groups.append([it])
    out = []
    for g in groups:
        rep = max(g, key=lambda x: (x["weight"], x["time"]))
        out.append({"title": rep["title"], "summary": rep["summary"], "link": rep["link"], "source": rep["source"], "time": rep["time"],
                    "also": sorted({m["source"] for m in g if m["link"] != rep["link"]})[:6], "n": len(g), "score": round(len(g) + sum(m["weight"] for m in g) * 0.3, 2)})
    out.sort(key=lambda x: (-x["score"], x["time"])); return out

def main():
    items, via, calls = collect(); ranked = cluster(items)
    for r in ranked: r.pop("score", None)
    news = {"asof": NOW.strftime("%Y-%m-%dT%H:%M"), "window": f"{DAY_START.strftime('%H:%M')}~{NOW.strftime('%H:%M')}",
            "total_today": len(items), "clusters": len(ranked), "items": ranked[:TOP_N],
            "attribution": "뉴스 검색: NAVER 검색 API · 제목·발췌문의 저작권은 각 언론사에 있음"}
    if not items:
        try:
            prev = json.load(open(OUT, encoding="utf-8"))
            if prev.get("items") and prev.get("asof", "")[:10] == NOW.strftime("%Y-%m-%d"): news = prev; news["note"] = "이번 호출 0건 → 같은 날 직전 결과 유지"
        except Exception: pass
    json.dump(news, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    st = {"run_at": NOW.strftime("%Y-%m-%dT%H:%M+09:00"), "via": via, "calls": calls, "articles_today": len(items), "stories": len(ranked), "shown": min(TOP_N, len(ranked)), "ok": True}
    json.dump(st, open(STATUS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    msg = f"## 뉴스 수집 결과 — {st['run_at']}\n\n- 경로 {via} · 호출 {calls}회 · 당일 기사 {len(items)}건 → 사건 {len(ranked)}건 → 표시 {st['shown']}건\n"
    print(msg)
    if os.environ.get("GITHUB_STEP_SUMMARY"): open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(msg + "\n")

if __name__ == "__main__":
    try: main()
    except Exception:
        traceback.print_exc()
        json.dump({"run_at": NOW.strftime("%Y-%m-%dT%H:%M+09:00"), "ok": False, "fatal": traceback.format_exc()[-1500:]}, open(STATUS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        if os.environ.get("GITHUB_STEP_SUMMARY"): open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write("## 뉴스 수집 실패\n\n```\n" + traceback.format_exc()[-800:] + "\n```\n")
        raise
