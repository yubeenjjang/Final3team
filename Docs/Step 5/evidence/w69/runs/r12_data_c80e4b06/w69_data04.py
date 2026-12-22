"""W69 DATA-TC-04: 축제 소개·입장료와 지도 시설이 실제 원본·좌표만 쓰는지 확인(외부 호출 0회, 카카오 키 비움)."""
import hashlib, json, subprocess, sys, urllib.request
from datetime import datetime
OUT = sys.argv[1]; LOG = sys.argv[2]; API = "http://127.0.0.1:18002/api/v1"
def say(m):
    line = f"[{datetime.now():%H:%M:%S}] {m}"; print(line); open(LOG, "a").write(line + "\n")
def sql(q):
    r = subprocess.run(["docker", "exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-AtF", "\x1f"],
                       input=q, capture_output=True, text=True, check=True)
    return [l.split("\x1f") for l in r.stdout.splitlines() if l]
def get(path):
    try:
        with urllib.request.urlopen(API + path, timeout=30) as r: return r.status, json.load(r)
    except urllib.error.HTTPError as e: return e.code, json.load(e)
res = {"detail": [], "facilities": []}
# ① 소개·입장료: 무작위 60개 축제(입장료 있는 30 + 없는 30) API 값 = DB 원본 값
rows = sql("(select festival_id, md5(coalesce(summary,'')), md5(coalesce(admission_fee_text,'')) from festivals where admission_fee_text is not null and admission_fee_text<>'' order by md5(festival_id) limit 30)"
           " union all (select festival_id, md5(coalesce(summary,'')), md5('') from festivals where admission_fee_text is null or admission_fee_text='' order by md5(festival_id) limit 30);")
bad = 0
for fid, summary, fee in rows:
    st, d = get(f"/festivals/{fid}")
    h = lambda v: hashlib.md5((v or "").encode()).hexdigest()
    ov, fe = h(d.get("overview")) == summary, h(d.get("fee_text")) == fee
    ok = st == 200 and ov and fe
    bad += not ok
    res["detail"].append({"festival_id": fid, "status": st, "overview_same": ov, "fee_same": fe,
                          "fee_db_empty": fee == h(""), "fee_api": d.get("fee_text"), "ok": ok})
say(f"① 소개·입장료 원본 일치: {len(rows)-bad}/{len(rows)} (입장료 있는 축제 30, 없는 축제 30 — 없는 축제에 문구를 지어내지 않는지)")
# ② 지도 시설: 시설이 많은 서울 축제 3개 + 시설 DB가 없는 지역 축제 2개
cats = "toilet,parking,hospital,emergency,subway_station,bus_stop,bike_zone,taxi_stand,locker,pharmacy"
seoul = sql("select f.festival_id, f.title from festivals f where f.region_code='SEOUL' and f.latitude is not null "
            "order by (select count(*) from facilities x where abs(x.lat-f.latitude)<0.01 and abs(x.lng-f.longitude)<0.012) desc limit 3;")
other = sql("select festival_id, title from festivals where region_code not in ('SEOUL') and latitude is not null order by md5(festival_id) limit 2;")
for fid, title in seoul + other:
    st, d = get(f"/festivals/{fid}/facilities?categories={cats}&radius_m=1000&limit_per_category=50")
    items = d.get("items", [])
    ids = [i["facility_id"] for i in items]
    db = {r[0]: r for r in sql("select facility_id, category, lat, lng, source_id from facilities where facility_id in (%s);" %
                                ",".join("'" + i.replace("'", "") + "'" for i in ids))} if ids else {}
    mism = [i["facility_id"] for i in items if i["facility_id"] not in db or db[i["facility_id"]][1] != i["category"]
            or abs(float(db[i["facility_id"]][2]) - i["lat"]) > 1e-6 or abs(float(db[i["facility_id"]][3]) - i["lng"]) > 1e-6]
    far = [i["facility_id"] for i in items if (i.get("distance_m") or 0) > 1000]
    cnt = {}
    for i in items: cnt[i["category"]] = cnt.get(i["category"], 0) + 1
    rec = {"festival_id": fid, "title": title, "http": st, "status": d.get("status"), "is_mock": d.get("is_mock"),
           "source": d.get("source"), "categories_status": d.get("categories_status"), "counts": cnt,
           "items": len(items), "not_in_db_or_moved": mism, "beyond_radius": far, "notices": d.get("notices")}
    res["facilities"].append(rec)
    cs = d.get("categories_status", {})
    say(f"② {title[:22]} ({fid}): 상태 {d.get('status')}, 항목 {len(items)}, DB 원본과 다름 {len(mism)}, 1km 밖 {len(far)}")
    say(f"   분류별: {cnt} | 자전거 {cs.get('bike_zone')} · 택시 {cs.get('taxi_stand')} · 물품보관함 {cs.get('locker')} · 약국 {cs.get('pharmacy')}")
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)
