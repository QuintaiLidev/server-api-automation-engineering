#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
current=reports/agenteval.json
mkdir -p reports
rm -f -- "$current"
run_id=$(python3 -c 'import uuid; print(uuid.uuid4())')
dir=reports/agenteval/$run_id
mkdir -p "$dir"
publish_failure() {
    printf '{"status":"failed","harness_pass":false,"run_id":"%s"}\n' "$run_id" > "$dir/failure.json"
    cp "$dir/failure.json" "$dir/current.tmp"
    mv "$dir/current.tmp" "$current"
}
work=
trap 'code=$?; if ((code)); then publish_failure; fi; if [[ -n "$work" ]]; then rm -rf -- "$work"; fi; exit "$code"' EXIT
work=$(mktemp -d)
: "${SKILLLOOP_CHECKOUT:?Set SKILLLOOP_CHECKOUT to a clean pinned SkillLoop repository}"
pin=e39080ea5326a591d97a204f9a15f168d87fd8a9
test "$(git -C "$SKILLLOOP_CHECKOUT" rev-parse HEAD)" = "$pin" || { echo "Wrong SkillLoop revision"; exit 1; }
test -z "$(git -C "$SKILLLOOP_CHECKOUT" status --porcelain)" || { echo "Dirty SkillLoop checkout"; exit 1; }
test -f "$SKILLLOOP_CHECKOUT/app/main.py"
# Export tracked pinned bytes only, excluding ignored local settings and bytecode.
mkdir "$work/skillloop"
git -C "$SKILLLOOP_CHECKOUT" archive "$pin" | tar -x -C "$work/skillloop"
export SKILLLOOP_CHECKOUT="$work/skillloop"
uv venv "$work/venv" --python 3.12
uv pip install --python "$work/venv/bin/python" -r requirements-dev.txt -r "$SKILLLOOP_CHECKOUT/requirements.txt"
"$work/venv/bin/python" -m autofw.agenteval.gate "$run_id" "$pin"
