"""Read one isolated incident and evaluate model proposals; never submit A19."""

def main():
    import argparse
    import io
    import json
    import os
    from pathlib import Path
    import time
    from urllib.request import urlopen

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--incident-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--isolated-db", action="store_true", help="Confirm service DB points to a disposable DB")
    parser.add_argument("--model", default="gpt-4o-mini")
    args = parser.parse_args()
    report = {"mode": "live" if args.live else "preflight", "model": args.model,
              "incident_id": args.incident_id, "scope": "proposal only; no A19 submission"}
    if args.live:
        if not args.isolated_db or not os.environ.get("OPENAI_API_KEY"):
            parser.error("isolated DB confirmation and OPENAI_API_KEY are required; notify team before running")
        from api.services import healing
        from agents.healing_model import generate_diagnosis, generate_recovery
        from agents.healing_service_adapter import prepare_a2_with_internal_service

        observation = healing.build_diagnosis_input(args.incident_id)
        if not observation or observation.get("is_mock") is not True:
            parser.error("only stored mock incidents are accepted")
        calls = []

        def transport(req, timeout):
            start = time.monotonic()
            try:
                with urlopen(req, timeout=timeout) as response:
                    raw = response.read()
                body = json.loads(raw)
                calls.append({"elapsed_s": time.monotonic() - start,
                              "usage": body.get("usage"), "status": body.get("status")})
                return io.BytesIO(raw)
            except Exception as error:
                calls.append({"elapsed_s": time.monotonic() - start,
                              "error_type": type(error).__name__})
                raise

        key = os.environ["OPENAI_API_KEY"]
        start = time.monotonic()
        result = prepare_a2_with_internal_service(
            args.incident_id, service=healing,
            diagnosis_judge=lambda c: generate_diagnosis(c, api_key=key, model=args.model, urlopen=transport),
            recovery_judge=lambda c: generate_recovery(c, api_key=key, model=args.model, urlopen=transport),
        )
        report.update(result=result, calls=calls, elapsed_s=time.monotonic() - start)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("A-2 evaluation saved; mode=" + report["mode"])


if __name__ == "__main__":
    main()
