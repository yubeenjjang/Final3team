"""One-shot, sanitized public bus API probe. Run only after explicit approval."""
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = Path(r"C:\final_project_3team\.env")
ATTEMPT = HERE / ".step09_1d4a_bus_api_attempted"
RESULT = HERE / "step09_1d4a_bus_api_probe_result.json"
KST = timezone(timedelta(hours=9))


def config():
    result = {}
    for line in ENV.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            result[k.strip()] = v.strip().strip('"').strip("'")
    return result


def rows_from(body):
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict) and ("OpenAPI_ServiceResponse" in parsed or "error" in parsed):
            return "json", [], parsed
        node = parsed
        for k in ("response", "body", "items", "item"):
            if isinstance(node, dict) and k in node:
                node = node[k]
        if isinstance(node, list):
            rows = node
        elif isinstance(node, dict):
            rows = [node]
        else:
            rows = []
        return "json", [r for r in rows if isinstance(r, dict)], parsed
    except (ValueError, TypeError):
        try:
            root = ET.fromstring(body)
            items = root.findall(".//itemList") or root.findall(".//item")
            rows = [{child.tag: child.text for child in item} for item in items]
            return "xml", rows, root
        except ET.ParseError:
            return "unknown", [], None


def safe_probe(url, params, kind):
    # URL, key, raw body, coordinates and vehicle identifier never enter output.
    request = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers={"User-Agent": "noldaga-validation/1"})
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            status = response.status
            body = response.read(2_000_000)
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0]
    except urllib.error.HTTPError as error:
        status = error.code
        body = error.read(100_000)
        content_type = error.headers.get("Content-Type", "").split(";", 1)[0]
    except Exception as error:
        return {"status": "transport_failure", "error_type": type(error).__name__, "http_attempts": 1}
    fmt, rows, parsed = rows_from(body)
    fields = sorted({str(k) for row in rows for k in row})
    result = {"status": "received", "http_status": status, "http_attempts": 1, "content_type": content_type, "format": fmt, "row_count": len(rows), "fields": fields}
    if kind == "location":
        result["crowding_counts"] = {str(k): sum(str(r.get("congetion", "")).strip() == str(k) for r in rows) for k in (0, 3, 4, 5, 6)}
        result["gps_present_count"] = sum(bool(r.get("gpsX") and r.get("gpsY")) for r in rows)
        result["vehicle_id_present_count"] = sum(bool(r.get("vehId")) for r in rows)
        result["station_id_present_count"] = sum(bool(r.get("nextStId") or r.get("lastStnId")) for r in rows)
        result["source_time_present_count"] = sum(bool(r.get("dataTm")) for r in rows)
    if fmt == "json" and isinstance(parsed, dict):
        result["top_level_fields"] = sorted(parsed)
        response = parsed.get("response", {})
        header = response.get("header", {}) if isinstance(response, dict) else {}
        if isinstance(header, dict):
            result["result_code"] = str(header.get("resultCode", ""))[:30]
    elif fmt == "xml" and parsed is not None:
        result["root_tag"] = parsed.tag
        result["result_code"] = (parsed.findtext(".//resultCode") or parsed.findtext(".//returnReasonCode") or "")[:30]
    return result


def main():
    corrected = len(sys.argv) == 2 and sys.argv[1] == "--auth-corrected"
    if len(sys.argv) > 1 and not corrected:
        raise SystemExit("unsupported mode")
    attempt = HERE / ".step09_1d4a_bus_api_auth_corrected_attempted" if corrected else ATTEMPT
    result_path = HERE / "step09_1d4a_bus_api_auth_corrected_result.json" if corrected else RESULT
    if attempt.exists():
        raise SystemExit("one-shot probe already attempted")
    cfg = config()
    molit_key = cfg.get("MOLIT_BUS_CROWD_API_KEY") or cfg.get("DATA_GO_KR_SERVICE_KEY")
    seoul_key = cfg.get("SEOUL_BUS_LOCATION_API_KEY") or cfg.get("DATA_GO_KR_SERVICE_KEY")
    if not molit_key or not seoul_key:
        raise SystemExit("missing key")
    if corrected:
        # These .env values are already percent-encoded; urlencode would encode '%' again.
        molit_key = urllib.parse.unquote(molit_key)
        seoul_key = urllib.parse.unquote(seoul_key)
    bis = json.loads((HERE / "step09_1c1_bus_identity_probe_result.json").read_text(encoding="utf-8"))
    route_ids = sorted({str(row.get("bis_route_id")) for row in bis["legs"] if row.get("status") == "identified" and str(row.get("bis_route_id", "")).isdigit()})
    if not route_ids:
        raise SystemExit("no identified BIS route")
    # Create the guard before any HTTP attempt, preventing accidental repeated calls.
    attempt.write_text(datetime.now(KST).isoformat(), encoding="ascii")
    data = {"probe_at_kst": datetime.now(KST).isoformat(), "quota_verified": False, "route_id_source": "retained_identified_bis_leg", "molit": None, "seoul_location": None}
    data["molit"] = safe_probe(
        "https://apis.data.go.kr/1613000/RouteCongestionLevel",
        {"serviceKey": molit_key, "pageNo": 1, "numOfRows": 10, "opr_ymd": datetime.now(KST).strftime("%Y%m%d"), "ctpv_cd": "11", "sgg_cd": "11110", "dataType": "JSON"},
        "molit",
    )
    data["seoul_location"] = safe_probe(
        "http://ws.bus.go.kr/api/rest/buspos/getBusPosByRtid",
        {"serviceKey": seoul_key, "busRouteId": route_ids[0]},
        "location",
    )
    result_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
