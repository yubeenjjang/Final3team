"""Offline report builder using preserved follow-up evidence."""
import hashlib
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
E=ROOT/"output/followup_crowd_evidence"
A=json.loads((E/"analysis.json").read_text(encoding="utf-8"))
KST=timezone(timedelta(hours=9))
parts=[]


def add(s):
    parts.append(s.strip()+"\n")


def table(headers,rows):
    def clean(x):
        return str(x).replace("|","\\|").replace("\n"," ")
    add("| "+" | ".join(headers)+" |\n| "+" | ".join("---" for _ in headers)+" |\n"+
        "\n".join("| "+" | ".join(clean(x) for x in row)+" |" for row in rows))


add("""
# 통합 혼잡지도 API 후속 검증 결과

의뢰 기준일: 2026-11-29 KST. 보고서 작성일: 2026-11-30 KST. 실제 조회는11/29이며 시각은 각 표에 기록. 브랜치 `yubeen`, 기준 커밋 `75413a0`.
선행 자료: `output/통합_혼잡지도_추가API_최종검증결과.md` 및 기존 응답 증빙. 이전 확인을 반복하기보다 역 단위 자료의 의미와 버스 페이지 탐색의 미해결 사항을 검증했다.

**최종 구성:** 인파는 서울시 공식 구역 혼잡도, 도로는 공식 링크별 소통 정보, 통제·돌발은 유효기간/구간을 검증한 공식 사건 정보를 사용 후보로 확정한다. 지하철은 **‘역 주변 구역 인파’와 ‘역 내부 혼잡’을 별도 항목으로 둔다.** 이번 조사에서 무료 공개 명세와 실제 응답까지 확보한 역 내부/승강장 실시간 혼잡 API는 없다. 버스 승강장은 등록기록 표시 후보로 유지하며 실시간 경로 점수에는 아직 넣지 않는다.

인증 요청 **7회**, 공개 명세 HTTP 요청 **3회**, 모두 HTTP200. TMAP·카카오 길찾기·횡단보행자·주차장 빈자리 전용 API 호출은 각각 **0회**다. 기존 서비스 코드·DB·환경 파일은 변경하지 않았다. 도시데이터 종합 응답에 부수적으로 포함된 주차 항목은 분석하지 않았다.

## 1. 기존 검증 대비 추가 확인 사항
""")
table(["항목","기존 상태","이번 추가 확인","남은 한계"],[
    ["역 이름의 혼잡 API","전일 승하차는 참고용","subwConfusion 실제5행/전체1,671행 확인. 공식상 역을 지나는 열차의 과거 30분 평균","역 내부·승강장 실시간 혼잡으로 사용할 수 없음"],
    ["역 주변 실시간 인파","종합 citydata의 기능만 일부 확인","서울역 POI033·강남역 POI014 실제 조회, 공식 등급·시각·역/호선/좌표 확인","역 주변 구역이지 특정 출입구·역 내부가 아님"],
    ["최근 승하차","광화문 구역 집계와 전일 역별 통계 확인","두 역 주변 구역의 최근5/10/30분 최소·최대 확보","구역 집계, 개별 역 배분·관측시각 확정 불가"],
    ["버스 페이지","페이지1/2와 단기 반복 확인","1~4페이지400행, 모두 고유 행, 여전히4카메라/4ID, 끝에 도달 못함","전체 운영 수·최신순·필터·TTL·해소 의미 미확인"],
    ["버스 갱신","앞선 첫 페이지 재조회는 동일","앞선 조회 후의23:46·23:52 등록기록 추가 확인","새 등록을 실제 측정/혼잡 해소의 보장으로 해석하지 않음"],
    ["현재 DB","설정 부족으로 보류","설정 재점검·권한 있는 Docker 조회에서도 엔진 파이프 없음","현재 공개 축제 수/6종 매핑 지표 모두 미산출; 조사본 대체 안 함"],
])
add("""
이전 보고서와 증빙29개 파일의 SHA256을 `followup_crowd_evidence/preserved_hashes.json`에 기록했다. 이번 결과는 별도 폴더에 보존했다. ‘조회 성공’과 ‘서비스에서 실시간 혼잡으로 사용 가능’을 구분한다.

## 2. 지하철역 혼잡도 API 조사 및 실제 호출 결과

### 2-1. 조사 후보와 관측 대상의 구분
""")
table(["후보 / 공식 출처","실제 의미","이번 호출","판정"],[
    ["서울시 도시데이터 OA-21285·인구 OA-21778","역 이름이 붙은 주변 구역의 통신 기반 인파 추정·공식 등급","citydata2회","역 주변 지도 조건부 도입 가능; 내부/승강장 대체 불가"],
    ["서울교통공사 subwConfusion OA-12928","1~8호선 역·방향·요일·30분 시간대의 평균 열차 혼잡률; 분기별 자료","1회5행","참고용; 실시간 역 내부 혼잡 사용은 도입 제외"],
    ["서울시 9호선 혼잡도 OA-22197","각 역을 지나는 열차의30분 평균, 파일/연 단위 갱신","0회, 공식 설명만 확인","참고용; 실시간 역/승강장 대체 제외"],
    ["getStnPsgr OA-22723 / 15143845","일자·시간대별 승하차, 매일 갱신·최근 일주일","0회, 앞선 전일 응답 재사용","참고용 유지; 이번 동일 조회 반복 안 함"],
    ["KRIC stationCongestion","‘역사별’ 명칭이나 공식 설명은 평일 열차 탑승률(%)","0회, 명세/목록 확인","통계 참고 후보. KRIC키 별도·실응답 미검증; 실시간 역 내부 후보에서 제외"],
    ["행안부 AI 승강장 모델·현장 적용 발표","승강장 실시간 예측 모델/시범 적용의 존재","공개 명세·발급 절차·무료 호출 주소 미확보","검증 보류. 기술/앱 존재만으로 공개 API가 있다고 판단하지 않음"],
    ["SK 지하철 혼잡·출구 통행 상품","열차/칸 실시간·통계, 출구별 통행 상품은 별도","0회, 민간 상품 명세만 확인","이번 무료 공공 API 채택 범위에서 제외; 기존 TMAP앱키로 타 상품 호출 안 함"],
])
add("""
공식 링크:

- [도시데이터 OA-21285](https://data.seoul.go.kr/dataList/OA-21285/A/1/datasetView.do), [동적 필드 명세](https://data.seoul.go.kr/dataList/openApiView.do?infId=OA-21285&srvType=A), [인구 OA-21778](https://data.seoul.go.kr/dataList/OA-21778/A/1/datasetView.do), [공공데이터포털 무료 표기](https://www.data.go.kr/data/15146211/openapi.do). 포털 링크 설명의120장소와 서울 원천121장소는 버전 차이가 있어, 현재 원천 명세의121장소를 기준으로 한다.
- [subwConfusion 공식 설명](https://data.seoul.go.kr/dataList/OA-12928/A/1/datasetView.do), [동적 명세](https://data.seoul.go.kr/dataList/openApiView.do?infId=OA-12928&srvType=A), [9호선 혼잡 자료](https://data.seoul.go.kr/dataList/OA-22197/F/1/datasetView.do), [역별 승하차](https://www.data.go.kr/data/15143845/openapi.do).
- [KRIC 공식 목록·stationCongestion 설명](https://data.kric.go.kr/rips/M_01_02/intro.do?lcd=C&sort=Default&sortOrder=DESC), [행안부 2023년 모델 개발 완료·시범 적용 발표](https://www.mois.go.kr/frt/bbs/type010/commonSelectBoardArticle.do?bbsId=BBSMSTR_000000000008&nttId=104615), [SK 자체 상품 명세](https://openapi.sk.com/products/detail?linkMenuSeq=415).

서울 열린데이터광장·서울교통공사 도메인·공공데이터포털·T-DATA를 우선 검색했다. 검색에서 직접 사용 가능한 내부/승강장 API를 확보하지 못했다는 결과이며, 기관 내부에 데이터가 없다는 결론은 아니다. 활용사례 갤러리의 ‘실시간’ 홍보 문구는 API 원천 명세의 대체 근거로 쓰지 않았다.

### 2-2. 실제 요청 주소·인증·요금·한도

이번 도시데이터는 `http://openapi.seoul.go.kr:8088/{KEY}/xml/citydata/1/1/{POI코드}`, 혼잡 통계는 `http://openapi.seoul.go.kr:8088/{KEY}/xml/subwConfusion/1/5/`를 사용했다. `.env`의 기존 `SEOUL_OPEN_API_KEY`만 메모리에서 읽었다. 키 구간은 실행 기록에서 마스킹했다. 발급은 [서울시 일반 OpenAPI 인증키 안내](https://data.seoul.go.kr/together/guide/useGuide.do)를 따른다.

도시데이터는 무료·출처 표시 조건이며 한 번에1장소다. subwConfusion은 공공 개방 자료이고 별도 유료 가입·결제 없이 기존 키로 응답했다. 두 서비스의 실제 계정 일/월 한도·잔여량은 확인하지 못했다. 요청당1,000건 제한이나 ‘실시간 지하철’ 별도 일1,000회 안내를 모든 일반 통계 서비스의 확정 한도로 전용하지 않는다. 이번 최대3회 예산으로 제한했고 증량·결제는 하지 않았다.

KRIC는 별도 serviceKey가 필요하지만 의미가 과거 열차 혼잡이므로 이번 역 내부 실시간 확보를 위해 추가 키를 요청하지 않았다. T-DATA에서 발견한 역 좌표 마스터도 위치 정보이며 실시간 혼잡 값이 아니다.

### 2-3. 서울역·강남역 실제 응답과 최신성
""")
table(["구역","요청 시작 KST","HTTP/API","공식 인파 등급/범위","인구 갱신시각","요청−갱신 초","역·호선 시설 행 / 명칭 수"],[
    [d["name"]+" / "+d["area_code"],d["requested_kst"],"200 / "+str(d["code"]),
     f"{d['population']['AREA_CONGEST_LVL']} / {d['population']['AREA_PPLTN_MIN']}~{d['population']['AREA_PPLTN_MAX']}",
     d["population"]["PPLTN_TIME"],d["population_age_seconds"],f"{len(d['station_rows'])} / {len(d['unique_station_names'])}"] for d in A["citydata"].values()])
add("**두 구역 인구 갱신시각은23:25, 호출 대비 약29분22초 전이다.** 호출이 지금 이뤄졌다고 자료를 방금 측정한 것으로 표시하지 않는다. PPLTN_TIME은 공식상 인구 데이터 업데이트 시각이다. 실제 센서 관측·전송·등록 단계를 모두 분리한 시각은 아니다. 기존 신선도 기준을 확인해 초과하면 stale/확인 불가로 표시하고, 무조건 실시간 판정하지 않는다.")
table(["구역","최근5분 승차 최소~최대","최근5분 하차 최소~최대","최근30분 승차 최소~최대","명세상 장소 내 역 개수","별도 시설 응답 행"],[
    [d["name"],d["flows"]["SUB_5WTHN_GTON_PPLTN_MIN"]+"~"+d["flows"]["SUB_5WTHN_GTON_PPLTN_MAX"],
     d["flows"]["SUB_5WTHN_GTOFF_PPLTN_MIN"]+"~"+d["flows"]["SUB_5WTHN_GTOFF_PPLTN_MAX"],
     d["flows"]["SUB_30WTHN_GTON_PPLTN_MIN"]+"~"+d["flows"]["SUB_30WTHN_GTON_PPLTN_MAX"],d["flows"]["SUB_STN_CNT"],len(d["station_rows"])] for d in A["citydata"].values()])
add("""
`LIVE_SUB_PPLTN`에는 최근5·10·30분과 당일 누적 승하차 범위가 있다. 구역 내 여러 역의 집계이므로 각 역에 똑같이 복제하거나 나눠 현재 인원으로 만들지 않는다. `SUB_STN_TIME=20261129`지만 공식 정의는 **지하철역 개수 기준년월**이다. 이 값과 인구 PPLTN_TIME을 승하차 실제 측정시각으로 쓰지 않는다. 응답 형식과 ‘기준년월’ 설명의 불일치도 기관 확인이 필요하다.

서울역 구역에는 ‘서울’ 여러 호선 외에 회현도 포함된다. SUB_STN_CNT8과 시설 응답6행이 다르고, 강남역은 통계4와 시설4행이 같더라도 고유 역명은 강남·신논현2개다. 8/4를 고유 역 수나 개별 역별 관측 범위로 단정할 수 없다.

시설 필드는 `SUB_STN_NM/LINE/RADDR/X/Y`이며 주소·호선·좌표가 제공된다. 현재 역의 고유 ID를 직접 제공하는 동일 필드는 이번 시설 행에 없었다. `SUB_NT_STN`·`SUB_BF_STN`은 다음/이전 역의 도착정보 ID로, 현재 역 코드 대신 쓰면 안 된다. 열차 도착 초(`SUB_ARVTIME`)·상하행(`SUB_DIR`)은 혼잡도가 아니다.

### 2-4. 위치 마스터와 역 시설 연결 가능성
""")
table(["구역","응답 역/호선","기존 공식 좌표 마스터 대응 후보","좌표차 m"],[
    [d["name"],s["SUB_STN_NM"]+" / "+s["SUB_STN_LINE"],
     (s["master_candidate"]["code"]+" / "+s["master_candidate"]["name"]+" / "+s["master_candidate"]["line"]) if s["master_candidate"] else "연결 미확인",
     s["master_candidate"]["distance_m"] if s["master_candidate"] else "—"] for d in A["citydata"].values() for s in d["station_rows"]])
add("명칭/호선 표준화와 좌표를 함께 대조한 후보이며, 서울↔서울역 같은 별칭은 명시적으로 처리했다. GTX-A·공항철도·신논현 신분당선의 연결이 미확인이라 임의로 코드를 보충하지 않았다. 시설 위치 연결 가능성을 보인 것이며 현재 축제 DB 매핑이나 역 내부 혼잡 확보를 입증한 결과는 아니다.")
add(f"기존 공식 경계 파일은{A['area_inventory']['all_areas']}구역이고 이름에 ‘역’이 포함된 항목은{A['area_inventory']['station_named_area_count']}개다. 묶음 역·주변 상권이 포함된 **구역명 필터 결과**로, 고유 관측 역{A['area_inventory']['station_named_area_count']}개라는 뜻이 아니다. 전체 실시간 응답은2구역만 확인했다. 관측 구역 경계는 `backend/api/data/seoul_areas.json`에 있고 이번에 전체 가동 여부를121회 호출해 검증하지 않았다.")
add("### 2-5. subwConfusion 실제 응답의 한계")
c=A["subwConfusion"]
table(["HTTP/API","총 레코드","수신","첫 행","30분 값 예시","관측시각/좌표/실시간 등급"],[
    ["200 / "+c["code"],c["total_rows"],len(c["rows"]),
     f"{c['rows'][0]['DPTRE_STTN']} / {c['rows'][0]['LINE']} / {c['rows'][0]['DOW_SE']} / {c['rows'][0]['UP_DOWN_SE']}",
     f"08:30 {c['rows'][0]['TIME0830']}%", "이번 응답에 없음"]])
add("공식상1~8호선의30분간 지나가는 열차 평균이고2024년부터 분기별 제공한다. 서울시 페이지의 최신 첨부는2026-09-30 기준이나 API5행이 그 파일과 같은 개정본인지 확인하지 못했다. 1,671행은 역 수가 아니라 요일·노선·상하행 조합을 포함한 기록 수다. `STTN_NO=150`은 이 API의 표현이며 앞선 getStnPsgr의`0150`과 무조건 같은 문자열 체계로 취급하지 않는다.")
add("""
## 3. 버스 승강장 혼잡도 후속 검증 결과

### 3-1. 호출 예산과 페이지 결과

사전 예산: 페이지당100행,1~4페이지 **최대4회**, 동일 서비스 사이 최소30초. 오류/비배열 응답, 빈 페이지,100행보다 짧은 페이지, 완전히 같은 페이지를 만나면 중단한다. 끝에 못 가도4회에서 종료한다. 이는 이번 검증의 보수적 중단 규칙이며 공급원이 공식 보장한 전체 수집 종료 계약은 아니다. `call_plan.json`은 호출 전에 작성했다.

[공식 T-DATA 명세](https://t-data.seoul.go.kr/category/dataviewopenapi.do?data_id=10111)의 인증키·type·pageNo·numOfRows만 사용했다. HTTPS 주소는 `https://t-data.seoul.go.kr/apig/apiman-gateway/tapi/v2xBusStationCrowdedInformation/1.0/`. 기존 제공 키를 숨김 입력으로 재사용하고 저장하지 않았다. [일1,000회 안내](https://t-data.seoul.go.kr/userguide/guideopenapi.do)와 기존10초 반복 제한을 존중했다. 이번 추가4회이며 계정 전체 잔여량은 미확인이다.
""")
table(["페이지","요청 시작 KST","HTTP/행","카메라/정류장ID 수","등록시각 최소~최대(KST)","최신 등록 경과 초","등록 오름차순"],[
    [i+1,next(c["started_kst"] for c in A["requests"] if c["label"]==p["label"]),f"200 / {p['count']}",f"{len(p['camera_ids'])} / {len(p['station_ids'])}",
     p["min_registration_kst"]+" ~ "+p["max_registration_kst"],p["newest_registration_age_seconds"],p["registration_nondecreasing"]] for i,p in enumerate(A["bus"]["pages"])])
add(f"수신{A['bus']['received_rows']}행·완전 동일 행 제거 후{A['bus']['distinct_rows']}행, 카메라{len(A['bus']['camera_ids'])}개·유효 정류소ID{len(A['bus']['valid_station_ids'])}개, ID 결측{A['bus']['missing_station_rows']}행이다. 4페이지도100행이므로 전체 끝을 확인하지 못해 `BUDGET_REACHED`로 중단했다. 총건수/총페이지 메타데이터는 없으며 **400행을 전체 운영 지점 수로 해석하지 않는다.** 페이지2~4가 모두14062의 과거 기록이라 페이지 수 증가가 신규 정류장 증가로 이어지지 않았다.")
add("""
### 3-2. 전체 목록·특정 정류장·최신 조회

- **전체 운영 수/대장:** 이번4ID는 확인한 하한일 뿐이다. 공식 운영 지점 대장·카메라↔정류소↔가동 상태 목록을 확보하지 못했다. 공식 버스 위치11,223행은 전체 정류장 시설 대장이며 관측소 대장이 아니다.
- **전체 페이지 수집:** pageNo 증가는 작동했다. 그러나 총수·고정 스냅샷·종료 신호·날짜 경계가 공식 명세에 없어, 빈/짧은 페이지가 나와도 그 순간 전체 관측소를 포함했다고 확정할 수 없다. 이번은 예산에서 중단했고 전수 조회하지 않았다.
- **정류장 필터:** 공개 인자는 apiKey/type/pageNo/numOfRows뿐이며 sttnId·cameraId·날짜·최신순 인자는 확인되지 않았다. 문서에 없는 인자를 임의로 넣고 HTTP200만으로 필터가 작동한다고 판정하지 않았다. 서버 필터 지원 여부는 기관 문의 사항이다.
- **최신/정렬:** 페이지1은 등록 오름차순도 아니고, 페이지2~4보다 더 최근 기록이 섞였다. 첫/마지막 행·페이지 번호를 전체 최신으로 쓰면 안 된다. 수신 표본에서 ID별 최대 regDt를 고를 수 있을 뿐, 전체에서 해당 정류장의 최신 측정값인지 보장되지 않는다.

### 3-3. 등록 갱신·해소·시간·유효기간
""")
last_call=max(datetime.fromisoformat(c["finished_kst"]) for c in A["requests"] if c["label"].startswith("bus_page_"))
previous=[]
for p in (ROOT/"output/final_crowd_evidence").glob("bus_live_*.txt"):
    previous.extend(json.loads(p.read_text(encoding="utf-8")))
table(["sttnId","기존 공식 대응","앞선 표본 최대등록 KST","이번 표본 최대등록 KST","이번 마지막조회 대비 경과 분","최대등록 행 코드"],[
    [s["id"],s["prior_official_match"]["official"]["name"] if s["prior_official_match"] else "미확인",
     datetime.fromisoformat(max(r["regDt"] for r in previous if r.get("sttnId")==s["id"])).astimezone(KST).isoformat(),
     datetime.fromisoformat(s["latest_record"]["regDt"]).astimezone(KST).isoformat(),
     round((last_call-datetime.fromisoformat(s["latest_record"]["regDt"])).total_seconds()/60,2),s["latest_record"]["itisCd"]] for s in A["bus"]["stations"]])
add("""
13044·14068에는 앞선 실제 조회가 끝난 뒤의23:46·23:52 등록기록이 있으므로 공급원에서 새 등록이 생긴 근거가 추가됐다. 14062의 추가 과거 기록은 더 깊은 페이지를 읽은 효과도 포함하므로 독립적인 관측 갱신 증거로 세지 않는다. 같은 표본 안에서도 ID별 등록 나이가 달라 전체 최대시각만으로 모든 정류장이 신선하다고 판단할 수 없다.

이번400행 모두 epoch 전송시간과 분해값을 KST로 가정한 비교시간 사이에 **+9시간** 차이가 있다. 이는 재현 결과이며 시간대 이중 적용 등 원인은 공식 확인 전 가설이다. 임의−9시간 보정을 확정 관측시각으로 사용하지 않는다. 별도 실제 측정시각·상태 만료/유효기간·해소 이벤트 계약은 확보하지 못했다. 코드1545는 공식 ‘보통’이고1546은‘혼잡’이다.1545를‘대기자0/혼잡 완전 해소’로 번역하지 않는다.

### 3-4. 방향·축제·귀가 경로 연결

앞선4개 ARS 대응과 위치 오차를 그대로 재사용한다.13044/14068(아현역),14062(신촌오거리.현대백화점)은 기존 프로젝트30m 안의 위치 후보이고10017(우이교.한일병원입구)은약35.8m로 추가 검토다. 이30m는 공급원 공식 기준이 아니다. 같은 이름의 반대 승강장을 합치지 않는다.

현재 응답에는 정류소명·노선·진행 방향이 없다. ARS→NODE와 노선·정류장 순서·다음 정류장을 대조해야 기존 귀가 후보의 승차/환승 지점에 연결할 수 있다. 새 실제 길찾기·서울 버스 노선 API 호출은0회이며 방향 연결 완료로 판정하지 않았다. 기존 합성 경로 fixture는 실제 경로가 아니므로 실증 성공에 포함하지 않는다.

현재 DB가 없어 축제 주변 실제 승강장 데이터 확보율은 미산출이다. 앞선5개 조사 축제와 이4개 표본의500m 관계는 이전 보고서 결과를 유지하며, 새 축제/정류장 전수 조회를 한 것처럼 재기록하지 않는다. 시설 위치가 있거나 버스 차내 혼잡이 제공돼도 승강장 대기 혼잡 확보로 세지 않는다.

## 4. 현재 DB 기준 축제 매핑 결과

### 4-1. 접속 확인 결과

`.env`의 DB_HOST·DB_NAME·DB_USER_PASSWORD가 비어 있고 DB_MIGRATION_DSN도 없다. 실행 환경의 DB 접속 변수도 발견하지 못했다. 일반 Docker 조회는 설정 접근/파이프 오류였고, 권한 있는 읽기 전용 조회를 다시 수행해도 `dockerDesktopLinuxEngine` 파이프를 찾지 못했다. 따라서 이 환경에서 DB 접속·SQL 실행은0회다. Docker Desktop을 임의로 시작하거나 새 DB/시험 축제를 만들지 않았다. `.env.docker-verify`의 일회용 시험 비밀번호를 현재 축제 DB의 것으로 추정하지 않았다.

**이전188개 조사본이나5개 축제 좌표를 현재 DB 결과로 대체하지 않았다.** 현재 공개 축제 수가0개라는 뜻도 아니다.
""")
table(["요청 지표","이번 결과","추후 산식/확인 조건"],[
    ["전체 서울 공개 축제 수N","미산출 — DB접속 보류","공개정책·지역조건을 만족하는 전체 행; 좌표결측도 별도 집계"],
    ["관측 구역 매핑률","미산출","구역 내부/경계500m 근접을 구분하고 해당구역 실응답·시각을 별도 확인"],
    ["버스 정류장 위치 매핑률","미산출","500m 내 유효ARS/NODE 위치가1개 이상인 축제/N"],
    ["승강장 혼잡 데이터 확보율","미산출","시설에 대응하는 실제관측기록 확보와 신선도통과율을 분리; TTL미확정이면 현재혼잡 확보로 세지 않음"],
    ["지하철역 위치 매핑률","미산출","500m 내 실제역·호선 위치가1개 이상인 축제/N"],
    ["지하철역 혼잡 데이터 확보율","미산출 / 직접 내부API 미확보","역 주변구역 인파는 별도지표로 집계; 역 내부 혼잡으로 합산하지 않음"],
])
add("""
### 4-2. 필요한 설정과 읽기 전용 접속 절차

설정 경로는 저장소 `.env` 또는 사용자가 지정한 별도 파일이다. 필요한 항목은 DB_HOST, DB_PORT, DB_NAME, SELECT 권한 계정인 DB_USER_USERNAME/DB_USER_PASSWORD다. 값 원문을 채팅으로 요청하지 않았고 설정 파일 경로만 요청했다. 운영 DB는 마이그레이션/관리자 계정 대신 읽기 전용 계정을 사용한다. 로컬 DB인 경우 기존 Docker Desktop·기존 DB 컨테이너가 실행돼야 한다.

접속 가능해지면 `default_transaction_read_only=on`, 접속5초·쿼리10초 제한을 걸고 아래 SELECT만 수행한다. 이 SQL은 **이번에 실행하지 않은 재현 절차**다. 스키마018·공개 RLS 기준을 읽어 작성했으며, 실행 대상 DB가 다른 마이그레이션 상태인지 먼저 확인한다.

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10s';
SELECT festival_id, name, latitude, longitude
FROM public.festivals
WHERE region_code = 'SEOUL'
  AND category = 'festival'
  AND source_class_level2 = 'EV01'
  AND review_status = 'approved'
  AND published_at IS NOT NULL;
ROLLBACK;
```

서울 공개 대상 전체를 분모로 유지하며 좌표 결측을 조용히 제외해 매핑률을 부풀리지 않는다. 폐막 축제를 포함할지 현재 서비스의 공개 필터를 추가 확인한다. 구역 면/홀/경계를 반영한 점 포함과 경계거리, 시설점 Haversine≤500m를 구분한다. 기존 seoul_areas.json은 위도·경도 순이고 일반 GeoJSON의 경도·위도 순으로 무조건 읽으면 안 된다. 반경 근접만으로 축제장 전체 대표성을 주장하지 않는다.

## 5. 통합 혼잡도 지도 최종 사용 데이터
""")
table(["데이터","지도 판정","표시 단위·범위","남은 적용 조건"],[
    ["도시데이터 인파","도입 가능","공식 관측 구역 면·공식 등급·인구 범위·PPLTN_TIME","검증/승인된 구역, 신선도·미지원·정보없음 표시; 이번29분 자료 나이 표시"],
    ["도시데이터 도로 링크","도입 가능","링크별SPD·IDX·XYLIST, 도로 섹션 시각","차량 소통으로 명시; 구역 밖 미확보·개별링크 관측시각과 섹션시각 구분"],
    ["직접TrafficInfo/Vertex","조건부 도입 가능","구역 밖 도로 확장 후보","이전 검증의 실제측정시각·정확CRS/링크방향 미확인 해결 후"],
    ["교통통제·돌발 TOPIS AccInfo/UTIC","조건부 도입 가능","사건·유효기간·좌표/링크·출처","기존어댑터/fixture와 실응답 구분. 이번신규사건API0회, 최신성·범위 확인 후"],
    ["지하철역 주변 도시데이터","조건부 도입 가능","역과 연결된 주변 구역의 인파","역 내부/개별출입구로 명명 금지. 구역/역 매핑·시각·중복표시 검토"],
    ["역 내부·승강장 실시간 혼잡","검증 보류","직접 무료공개API 명세/실응답 미확보","기관 제공 가능성 확인. 빈칸을 주변 인파로 대체해 같은 의미로 표시하지 않음"],
    ["역별 전일승하차·평균열차혼잡","참고용","날짜·요일·시간대의 통계 레이어","실시간 레이어에서 분리"],
    ["버스 승강장 C-ITS","조건부 도입 가능","등록된승강장혼잡알림 기록","실시간 현재등급은 검증보류. 최신/TTL·시간·해소·ID/방향 통과 후 확대"],
    ["버스 차내 혼잡 보조","조건부 도입 가능","도착예정 버스/노선·방향별 차내 상태","승강장 대기와 별도. 기존정류장/노선방향 검증·실키/범위 확인"],
    ["주차 빈자리·횡단보행자","도입 제외 — 이번범위","추가조사/호출하지 않음","API 자체의 영구배제 판단은 아님"],
])
add("‘도입 가능’은 원천 데이터의 의미와 표시 적합성 판정이며 이번에 화면/서비스 구현을 했다는 뜻이 아니다. 통합 지도에서 인파·도로·역 주변·승강장/차내 상태는 서로 다른 범례와 관측 단위를 유지한다.")
add("도로 직접 소통·Vertex의 이전 실조회 근거는 `통합_혼잡지도_API_종합검증결과.md` STEP4와 [공식 TrafficInfo](https://data.seoul.go.kr/dataList/OA-13291/A/1/datasetView.do)다. 통제·차내·도착정보는 `backend/api/providers/traffic_incidents.py`·`bus_crowding.py`·`transit_arrivals.py` 및 기존 검증 자료를 읽어 상태를 유지했다. 미실행의 새 통제·차내 API 검증을 성공으로 추가하지 않았다.")
add("### 이번 도시데이터 응답에서 함께 확보한 도로 정보")
table(["구역","도로 섹션 기준시각","요청 대비 초","평균속도/공식단계","링크 행","첫 링크"],[
    [d["name"],d["road"]["time"],d["road"]["age_seconds"],d["road"]["speed"]+" / "+d["road"]["level"],d["road"]["link_rows"],d["road"]["example"]["LINK_ID"]] for d in A["citydata"].values()])
add("도로 응답에는 링크별 속도·공식 소통단계·경위도 선형이 있다. 도로 섹션 시각23:50은 인구시각23:25와 다르다. 이를 지하철 승하차시각에 전용하지 않는다. 별도 도로 API를 재호출한 것이 아니라 이번 역 구역 종합 조회에서 받은 항목이다.")
add("""
## 6. 혼잡 적음 귀가 안내 최종 사용 데이터

지도에 그릴 수 있는지와 후보 경로 점수에 바로 넣을 수 있는지는 다르다. 이번에는 신규 길찾기0회, 기존 합성 fixture/계약을 읽기만 했고 실제 후보 재정렬·점수 모델·효과 시험은 하지 않았다.
""")
table(["데이터","귀가 활용 판정","직접 혼잡 점수 반영","구간별 원칙"],[
    ["기존 길찾기 후보","조건부 도입 가능","비교할 실제 유효 후보가 선행","모의/만료/공급원 저장제약 구분. 이번합성fixture로 효과입증 불가"],
    ["인파 혼잡 구역","조건부 도입 가능","구역겹침·같은시각/등급·관측범위 검증 후","도보선분/승차접근 동선의 구역 노출. 미관측을0점으로 두지 않음"],
    ["도로 소통","조건부 도입 가능","차량구간 링크·방향·시각 대조 후","버스/택시 차량 정체용. 보행 인파나지하철 혼잡의 대체 아님"],
    ["교통 통제·돌발","조건부 도입 가능","효력 있는 구간 충돌 규칙 우선","좌표근접만으로 폐쇄단정 금지. 실제경로 링크/기간 대조 후 제외·안내"],
    ["역 주변 구역 인파","조건부 도입 가능","역 접근/외부 동선에만 제한","역 내부·승강장 점수와 혼합 금지. 같은구역 중복가중 방지"],
    ["역 내부/승강장 실시간","검증 보류","현재 반영 불가","직접 관측·시각·역/방향 매핑 근거 없음"],
    ["지하철 열차 과거혼잡·전일승하차","참고용","현재점수 제외","요일/시간대 통계 안내. 실시간객차 판단도 이번미확보"],
    ["버스 승강장 대기혼잡","검증 보류","현재 반영 불가","최신·TTL·해소·노선방향 미해결"],
    ["버스 차내혼잡","조건부 도입 가능","탑승예정 특정버스/방향 일치 때만","승차·환승 버스에 한정. 정류장대기 인파와 다름"],
    ["대중교통 도착정보","조건부 도입 가능","혼잡등급이 아닌 대기시간 보조","역/노선/방향·생성시각·막차/운행종료 확인. 도착초가 혼잡값은 아님"],
])
add("따라서 현재 확정할 수 있는 것은 **검증된 구역·차량구간의 근거를 분리 표시하는 안내**다. 모든 역과 정류장에 현재 혼잡 점수를 채워 최저점 경로를 보장하는 기능은 검증 보류다. 가중치·결측·동일구역 중복·관측시각을 정하지 않은 임의 종합점수는 만들지 않았다.")
add("""
## 7. 12/08 중간 발표 적용 범위

2026-12-08 시연은 기존 축제 탐색·기본 귀가 후보와, 승인된 서울 구역의 공식 혼잡도/도로 상태를 중심으로 한다. 역은 ‘서울역 주변 구역 인파’처럼 표시 단위를 명시하고 현재 데이터 나이도 함께 설명한다. 전일 승하차·평균 열차 혼잡은 별도 참고 표로 제시한다. 버스는4개 확인 지점과 한계를 검증 결과로 보여줄 수 있으나 실시간 혼잡 회피 추천 완료로 시연하지 않는다. 이번 작업은 구현이 아니므로 새 레이어가 자동으로 반영되지 않는다.

## 8. 01/04 최종 발표 확장 범위

2027-01-04까지의 확장은 다음 게이트를 통과한 범위로 제한한다. 현재 공개 축제 DB를 읽기 전용으로 조회해6종 지표를 계산하고, 역 주변 구역·역 내부·승강장·차내를 각각 분리한다. 버스는 운영 대장/최신조회/TTL/해소/시간 정의와 노선방향을 확보한 뒤 실제 경로 후보에 연결한다. 역 내부 API가 확보되지 않으면 ‘역 주변 인파+과거통계’ 구성을 유지하고 내부 실시간으로 명명하지 않는다. 동일한 실제 후보·시각·관측범위에서 안내/점수의 정확성과 결측 대응을 검증한 뒤에만 혼잡 적음 경로의 효과를 발표한다.

## 9. 미해결 사항 및 제공기관 문의 항목

아래는 **문의할 항목을 정리한 것**이며 기관에 메시지/메일을 보내지 않았다.

| 대상 | 필요한 확인 | 현재 처리 |
|---|---|---|
| 서울교통공사·행안부 | 역 내부/승강장 AI 실시간 자료의 외부 무료 API 제공 여부, 역/승강장/방향ID·전체가동역·시각·좌표·등급·SLA·인증/한도 | 공개명세/실응답 미확보로 보류. 시범모델 발표를 공개API로 오인하지 않음 |
| 도시데이터 | 구역 승하차의 관측시각·갱신주기, 시설행과SUB_STN_CNT 차이, SUB_STN_TIME 형식/의미, 시설 현재역ID 대응 | 최근5분창을 현재역 단독인원으로 사용하지 않음 |
| T-DATA / 미래첨단교통과 | 전체운영대장·전체페이지/고정스냅샷·종료신호·sttnId필터·최신순·시간대9h·측정시각·TTL·무발생/해소·방향·가동상태·한도합산/월한도 | 표본4지점의 등록기록만 유지; 전수/현재상태 점수 보류 |
| DB 관리 담당 | 현재DB호스트·포트·DB명·SELECT계정이 들어있는 설정파일 경로, 기존DB가동 여부, 공개필터/마이그레이션 버전 | 경로만 요청; 값원문 요청/출력 없음. 현재DB결과를 조사본으로 대체하지 않음 |

추가 인증정보가 필요한 경우 파일 경로는 저장소 `.env` 또는 별도 승인된 설정 파일이다. 필요한 종류는 현재 축제 DB의 읽기 전용 계정 설정이다. 기존 서울시 키와 제공받은 T-DATA 키는 이번 작업에 충분했다. KRIC·민간 상품 키는 이번 내부 실시간 후보 확정에 필요하지 않아 추가 발급/결제를 요청하지 않았다.

## 10. 실제 API 호출 횟수 및 검증 증빙
""")
table(["순서/구분","요청 시작 KST","HTTP","응답 바이트","소요ms"],[
    [r["label"],r["started_kst"],r.get("http"),r.get("bytes"),r["elapsed_ms"]] for r in A["requests"]])
add("""
합계: 데이터 인증7회(citydata2·subwConfusion1·버스4), 공개명세3회. 자동재시도/리디렉션0회. 버스4페이지까지 모두100행이었으므로 예산 종료이며 전수 성공이 아니다. TMAP·카카오 길찾기·횡단보행자·주차장 빈자리 전용·직접TrafficInfo·TOPIS/UTIC·기존전일승하차·기존도착정보 신규 호출은 각각0회다. 무료공공 API 조회만 수행했고 결제/증량 신청0회, DB접속/SQL0회다. 검색·공식웹문서 읽기는 인증API수와 구분해 도구실행기록에 남는다.

실행 명령(키·비밀번호는 명령문에 없음):

```powershell
python output/followup_crowd_verify.py inventory
python output/followup_crowd_verify.py seoul
python output/followup_crowd_verify.py documents
python output/followup_crowd_verify.py bus
python output/analyze_followup_crowd.py
python output/build_followup_crowd_report.py
```

bus 단계는 숨김 입력으로 기존 키를 재사용했다. 성공한 동일 요청 label의 재실행을 방지하며, 새 검증은 기존 증빙을 보존하고 별도 출력 폴더로 수행해야 한다.

증빙은 `output/followup_crowd_evidence/`에 보존했다.

- `call_plan.json`: 호출 전 예산·정지 조건.
- `requests.json`: 키를 마스킹한 주소/요청조건·시각·HTTP·바이트·SHA256.
- `citydata_POI014.txt`, `citydata_POI033.txt`, `subwConfusion.txt`, `bus_page_[1-4].txt`: 이번 실제 응답. 종합 응답의 비검증 항목을 따로 분석하지 않음.
- `bus_spec.bin`, `citydata_spec.bin`, `confusion_spec.bin`: 이번 확보한 공식 명세 본문.
- `analysis.json`: 필드·시각·페이지·정류장 최신등록·시설연결 후보·구역목록. 전수 관측목록/현재DB결과가 아님.
- `database_status.json`: 접속설정 부족·현재DB미접속·조사본대체없음.
- `preserved_hashes.json`: 이전29개 문서/증빙의 보존 검사용SHA256.

**실제 응답·공식 명세·기존 실적·가설을 분리했다.** 시간대9시간 차이의 원인, 전체 운영수, 역 내부 무료API는 미해결이다. 이를 추측으로 성공 처리하지 않았다. 이번 결과는 output/에만 작성했으며 기존 보고서/서비스/DB/환경설정/Git브랜치를 변경하지 않았다.
""")
report=ROOT/"output/통합_혼잡지도_API_후속검증결과.md"
report.write_text("\n".join(parts),encoding="utf-8")
print(report)
