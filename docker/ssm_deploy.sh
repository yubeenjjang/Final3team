#!/usr/bin/env bash
# Dispatch docker/deploy.sh to AWS EC2 via AWS SSM SendCommand, poll until completion,
# enforce timeout, print remote stdout/stderr, and propagate non-zero failure.
set -euo pipefail

if (( $# < 6 )); then
  echo "Usage: $0 <instance_id> <region> <deploy_dir> <full_sha> <services> <skip_db_backup> [script_path]" >&2
  exit 2
fi

INSTANCE_ID="$1"
AWS_REGION="$2"
DEPLOY_DIR="$3"
FULL_SHA="$4"
SERVICES="$5"
SKIP_DB_BACKUP="$6"
SCRIPT_PATH="${7:-docker/deploy.sh}"

AWS_BIN="${NOL_AWS_BIN:-aws}"
POLL_INTERVAL="${NOL_SSM_POLL_INTERVAL:-5}"
POLL_TIMEOUT="${NOL_SSM_POLL_TIMEOUT:-900}"

if [[ ! -f "${SCRIPT_PATH}" ]]; then
  echo "::error::Deploy script not found: ${SCRIPT_PATH}" >&2
  exit 2
fi

SCRIPT_B64="$(base64 < "${SCRIPT_PATH}" | tr -d '\n')"
PARAMS_JSON="$(python3 -c '
import json, os, shlex, sys
b64, deploy_dir, full_sha, services, skip_backup = sys.argv[1:6]
env_parts = []
if "NOL_COMPOSE_EXTRA_FILES" in os.environ:
    env_parts.append("NOL_COMPOSE_EXTRA_FILES=" + shlex.quote(os.environ["NOL_COMPOSE_EXTRA_FILES"]))
if "NOL_COMPOSE_EXTRA_FILE" in os.environ:
    env_parts.append("NOL_COMPOSE_EXTRA_FILE=" + shlex.quote(os.environ["NOL_COMPOSE_EXTRA_FILE"]))
env_prefix = (" ".join(env_parts) + " ") if env_parts else ""
cmd = (
    "set -euo pipefail; "
    "TMP_SCRIPT=$(mktemp /tmp/nol-deploy.XXXXXX.sh); "
    "trap \"rm -f \\\"$TMP_SCRIPT\\\"\" EXIT; "
    f"printf %s {shlex.quote(b64)} | base64 -d > \"$TMP_SCRIPT\"; "
    "chmod 700 \"$TMP_SCRIPT\"; "
    f"{env_prefix}bash \"$TMP_SCRIPT\" {shlex.quote(deploy_dir)} {shlex.quote(full_sha)} {shlex.quote(services)} {shlex.quote(skip_backup)}"
)
print(json.dumps({"commands": [cmd]}))
' "${SCRIPT_B64}" "${DEPLOY_DIR}" "${FULL_SHA}" "${SERVICES}" "${SKIP_DB_BACKUP}")"

COMMAND_ID="$("${AWS_BIN}" ssm send-command \
  --region "${AWS_REGION}" \
  --instance-ids "${INSTANCE_ID}" \
  --document-name "AWS-RunShellScript" \
  --comment "NOLDAGA prod deploy ${FULL_SHA:0:7} (${SERVICES})" \
  --timeout-seconds "${POLL_TIMEOUT}" \
  --parameters "${PARAMS_JSON}" \
  --query 'Command.CommandId' \
  --output text)"

if [[ -z "${COMMAND_ID}" || "${COMMAND_ID}" == "None" ]]; then
  echo "::error::Failed to obtain SSM CommandId." >&2
  exit 1
fi
echo "SSM Command dispatched: command_id=${COMMAND_ID} sha=${FULL_SHA:0:7} services=${SERVICES}"

DEADLINE=$(( $(date +%s) + POLL_TIMEOUT ))
STATUS="Pending"
INVOCATION_JSON=""

while true; do
  NOW="$(date +%s)"
  if (( NOW >= DEADLINE )); then
    echo "::error::SSM command timed out after ${POLL_TIMEOUT}s (command_id=${COMMAND_ID}, last_status=${STATUS})." >&2
    exit 124
  fi

  if INVOCATION_JSON="$("${AWS_BIN}" ssm get-command-invocation \
    --region "${AWS_REGION}" \
    --command-id "${COMMAND_ID}" \
    --instance-id "${INSTANCE_ID}" \
    --output json 2>/dev/null)"; then
    STATUS="$(printf '%s' "${INVOCATION_JSON}" | python3 -c 'import json, sys; print(json.load(sys.stdin).get("Status", "Pending"))')"
    case "${STATUS}" in
      Success|Failed|TimedOut|Cancelled|Undeliverable|Terminated|DeliveryTimedOut)
        break
        ;;
      Pending|InProgress|Delayed)
        ;;
      *)
        echo "::error::Unexpected SSM status: ${STATUS}" >&2
        exit 1
        ;;
    esac
  fi
  sleep "${POLL_INTERVAL}"
done

printf '%s' "${INVOCATION_JSON}" | python3 -c '
import json, sys
d = json.load(sys.stdin)
out = d.get("StandardOutputContent") or ""
err = d.get("StandardErrorContent") or ""
rc = d.get("ResponseCode")
status = d.get("Status")
print(f"SSM Status: {status} (ResponseCode={rc})")
if out:
    print("--- Remote STDOUT ---")
    print(out)
if err:
    print("--- Remote STDERR ---", file=sys.stderr)
    print(err, file=sys.stderr)
'

if [[ "${STATUS}" != "Success" ]]; then
  echo "::error::SSM deployment failed with status=${STATUS} (command_id=${COMMAND_ID})." >&2
  exit 1
fi

echo "SSM deployment succeeded (command_id=${COMMAND_ID})."
