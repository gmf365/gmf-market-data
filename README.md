# GMF 해운금융정보 데이터 저장소

홈페이지 「해운금융정보」 화면이 읽는 데이터(`market.json`, `news.json`)를 GitHub Actions가 매일 자동으로 만들어 두는 곳입니다.

| 파일 | 내용 | 갱신 |
|---|---|---|
| `collect_market.py` | 지표 15개 수집기 (한국은행 ECOS · 수출입은행 · FRED · 뉴욕연준 · 한국해양진흥공사) | 매 영업일 07:30 KST |
| `collect_news.py` | 해운·선사·조선소 뉴스 헤드라인 수집기 (네이버 검색 API, API HUB) | 매일 12:00 · 18:00 KST |
| `market.json` / `news.json` | 수집 결과 — 홈페이지가 읽는 파일 | 자동 |
| `status.json` / `status_news.json` | 지표별 성공·실패 기록 | 자동 |
| `status.html` | 연동 상태 확인 페이지 (GitHub Pages 주소로 열람) | — |
| `manual.json` | 자동 수집 실패 시 수기 대체값 | 담당자 |
| `.github/workflows/collect.yml` | 예약 실행 정의 | — |

설정 절차와 인증키 발급 방법은 「GMF 홈페이지 연결 매뉴얼」 참조.
