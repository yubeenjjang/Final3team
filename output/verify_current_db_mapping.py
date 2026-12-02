"""Read-only PostgreSQL snapshot and current-DB mapping eligibility.

Only the two existing, user-authorized containers are queried. No starts,
migrations, source API requests, or database writes are performed here.
"""
import csv
import hashlib
import io
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"output/current_db_mapping_evidence"
OUT.mkdir(exist_ok=True)
KST=timezone(timedelta(hours=9))
TARGETS={"noldaga_verify_20261125-db-1":"noldaga_verify",
         "noldaga_async_verify_20261125-db-1":"noldaga_async_verify"}
FILTER="region_code='SEOUL' AND category='festival' AND source_class_level2='EV01' AND review_status='approved' AND published_at IS NOT NULL"
QUERY="""BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT jsonb_build_object(
 'database', current_database(), 'role', current_user,
 'transaction_read_only',current_setting('transaction_read_only'),
 'is_superuser',(SELECT rolsuper FROM pg_roles WHERE rolname=current_user),
 'queried_at',clock_timestamp(),
 'public_seoul_festivals',COALESCE((SELECT jsonb_agg(to_jsonb(f) ORDER BY f.festival_id)
 FROM (SELECT festival_id,title AS name,latitude,longitude,event_status,coords_source,published_at
 FROM public.festivals WHERE """+FILTER+""") f),'[]'::jsonb),
 'facility_rows',(SELECT count(*) FROM public.facilities));
ROLLBACK;"""
FINGERPRINT="""BEGIN READ ONLY;
SELECT jsonb_build_object(
 'database',current_database(),
 'festivals', (SELECT jsonb_build_object('count',count(*),'md5',md5(COALESCE(string_agg(to_jsonb(f)::text, E'\\n' ORDER BY festival_id),''))) FROM public.festivals f),
 'facilities', (SELECT jsonb_build_object('count',count(*),'md5',md5(COALESCE(string_agg(to_jsonb(f)::text, E'\\n' ORDER BY facility_id),''))) FROM public.facilities f),
 'festival_sources', (SELECT jsonb_build_object('count',count(*),'md5',md5(COALESCE(string_agg(to_jsonb(f)::text, E'\\n' ORDER BY id),''))) FROM public.festival_sources f));
ROLLBACK;"""


def run_sql(container,sql,role):
    assert container in TARGETS
    cmd=["docker","exec","-e","PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=10000",
         container,"psql","-X","-q","-t","-A","-v","ON_ERROR_STOP=1",
         "-U",role,"-d",TARGETS[container],"-c",sql]
    result=subprocess.run(cmd,capture_output=True,text=True,encoding="utf-8",timeout=30)
    if result.returncode:
        raise RuntimeError("Read-only SQL failed; no credentials were printed")
    return json.loads(result.stdout.strip())


def save(name,obj):
    (OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


preserved={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
           for folder in (ROOT/"output/followup_crowd_evidence",ROOT/"output/final_crowd_evidence")
           for p in folder.glob("*") if p.is_file()}
for filename in ("통합_혼잡지도_API_후속검증결과.md","통합_혼잡지도_추가API_최종검증결과.md"):
    p=ROOT/"output"/filename
    preserved[str(p.relative_to(ROOT))]=hashlib.sha256(p.read_bytes()).hexdigest()
save("prior_artifacts_sha256.json",preserved)

snapshots=[]
for container in TARGETS:
    before=run_sql(container,FINGERPRINT,"postgres")
    snapshot=run_sql(container,QUERY,"noldaga_app")
    after=run_sql(container,FINGERPRINT,"postgres")
    assert snapshot["transaction_read_only"]=="on" and not snapshot["is_superuser"]
    assert before==after
    save(TARGETS[container]+"_before.json",before)
    save(TARGETS[container]+"_snapshot.json",snapshot)
    save(TARGETS[container]+"_after.json",after)
    snapshots.append({"container":container,**snapshot,"data_fingerprint_unchanged":True})

areas=json.loads((ROOT/"backend/api/data/seoul_areas.json").read_text(encoding="utf-8"))["areas"]
reference=json.loads((ROOT/"output/final_crowd_evidence/analysis.json").read_text(encoding="utf-8"))
bus=json.loads((ROOT/"output/followup_crowd_evidence/analysis.json").read_text(encoding="utf-8"))["bus"]
station_master=list(csv.DictReader(io.StringIO((ROOT/"output/final_crowd_evidence/subway_master_csv.bin").read_text(encoding="utf-8-sig"),newline=None)))
resources={
    "citydata_areas":{"records":len(areas),"source":"backend/api/data/seoul_areas.json","unit":"area polygon"},
    "bus_stop_positions":{"records":reference["masters"]["bus_rows"],"source":"output/bus3_reference/서울시버스정류소위치정보_20261102.xlsx","unit":"facility reference row","count_basis":"prior validated workbook extraction"},
    "bus_platform_observations":{"records":len(bus["valid_station_ids"]),"source":"output/followup_crowd_evidence/bus_page_[1-4].txt","unit":"observed station ID","live_current_state_verified":False,"observed_date":"2026-11-29"},
    "subway_station_positions":{"records":len(station_master),"source":"output/final_crowd_evidence/subway_master_csv.bin","unit":"station/line reference row"},
    "subway_internal_live_observations":{"records":None,"source":None,"status":"DIRECT_STATION_OR_PLATFORM_API_NOT_VERIFIED"},
}
results=[]
for snapshot in snapshots:
    mapped=[]
    rows=snapshot["public_seoul_festivals"]
    for f in rows:
        valid=f["latitude"] is not None and f["longitude"] is not None
        if valid:
            # This dataset currently has no coordinates. Do not silently replace
            # a DB location with a previous investigation coordinate.
            raise RuntimeError("Coordinates appeared; geographic mapping needs a new verified run")
        mapped.append({**f,"known_test_fixture":f["festival_id"]=="fst_VERIFY20261125",
                       "coordinate_status":"MISSING_FESTIVAL_COORDINATES",
                       "mapping_500m":{source:{"status":"NOT_EVALUABLE_MISSING_FESTIVAL_COORDINATES",
                                                "distance_m":None,"within_500m":None} for source in resources}})
    results.append({"database":snapshot["database"],"container":snapshot["container"],
                    "public_seoul_count":len(rows),"valid_coordinate_count":0,
                    "missing_coordinate_count":len(rows),"known_test_fixture_count":sum(r["known_test_fixture"] for r in mapped),
                    "public_coordinate_evaluable_percent":0.0 if rows else None,
                    "mapping_rates_500m":{s:None for s in resources},
                    "mapping_status":"NOT_EVALUABLE_MISSING_COORDINATES" if rows else "NOT_APPLICABLE_NO_PUBLIC_SEOUL_FESTIVALS",
                    "festivals":mapped})
save("read_only_queries.json",{"public_filter":FILTER,"application_query":QUERY,"fingerprint_query":FINGERPRINT,"all_transactions_read_only":True})
summary={"checked_kst":datetime.now(KST).isoformat(),"radius_m":500,"read_only_application_role":"noldaga_app",
         "snapshots":snapshots,"resources":resources,"results":results,
         "source_api_calls":0,"database_mutation_statements":0,"prior_snapshot_substituted":False}
save("mapping_result.json",summary)
print(json.dumps({"checked_kst":summary["checked_kst"],"results":results},ensure_ascii=False,indent=2))
