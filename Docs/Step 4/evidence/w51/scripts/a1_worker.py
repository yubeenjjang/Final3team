"""A1 시범용 워커 실행기: 모델 호출마다 모델·토큰을 기록하고, 호출 수 상한을 넘으면 더 부르지 않는다.
키는 환경변수(OPENAI_API_KEY)로만 받고 어디에도 쓰지 않는다."""
import functools, io, json, os, sys, time
from urllib import request as urllib_request
from api.jobs import healing_worker as hw

LEDGER = os.environ["A1_LEDGER"]
MAX_CALLS = int(os.environ.get("A1_MAX_CALLS", "30"))
calls = []

def _save():
    with open(LEDGER, "w") as f:
        json.dump({"max_calls": MAX_CALLS, "calls": calls}, f, ensure_ascii=False, indent=1)

def logging_urlopen(req, timeout=None):
    if len(calls) >= MAX_CALLS:
        raise RuntimeError(f"A1 호출 상한 {MAX_CALLS}회 도달")
    started = time.time()
    entry = {"t": started, "stage": json.loads(req.data).get("text", {}).get("format", {}).get("name")}
    try:
        with urllib_request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        body = json.loads(raw)
        entry.update(model=body.get("model"), status=body.get("status"), usage=body.get("usage"),
                     seconds=round(time.time() - started, 2))
        return io.BytesIO(raw)
    except Exception as exc:
        entry.update(error=type(exc).__name__, http_status=getattr(exc, "code", None), seconds=round(time.time() - started, 2))
        try:  # OpenAI 오류 본문에서 종류·코드만 남긴다(메시지는 키 일부가 섞일 수 있어 버림)
            err = json.loads(exc.read()).get("error", {})
            entry.update(error_type=err.get("type"), error_code=err.get("code"), error_param=err.get("param"))
        except Exception:
            pass
        raise
    finally:
        calls.append(entry); _save()

for name in ("generate_diagnosis", "generate_recovery"):
    setattr(hw, name, functools.partial(getattr(hw, name), urlopen=logging_urlopen))
_save()
import asyncio
asyncio.run(hw.run_worker_forever())
