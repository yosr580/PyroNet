#!/usr/bin/env bash
# Author: Oussama Ben Henia — 2026
# Improvement round on pyronet_v3, all sources, same model and test set.
#   base-sN      current setup (seed s0 = 20261114 is run 20261114-200517-fasdd-figlib)
#   improved-sN  --camera-aug --balance-sources
# Seeds: s0 = 20261114 (train.py default), s1 = 1, s2 = 2.
# Resumable: an arm whose run folder already holds metrics.json is skipped,
# so the script can be restarted after an interruption.
#
# Run inside WSL from the repository root, normally through
# ml/fire_classifier/improve_round.cmd (Windows; copies code and results).
# PYRONET_ROUND_SMOKE=1 runs every arm with --smoke (pipeline check, minutes).
set -uo pipefail
cd "$(dirname "$0")/../.."
export PYRONET_DATA=pyronet_v3
RUNS=ml/fire_classifier/runs
SMOKE=()
[[ "${PYRONET_ROUND_SMOKE:-0}" == 1 ]] && SMOKE=(--smoke)
declare -A SEEDS=([s0]=20261114 [s1]=1 [s2]=2)
arms=("base s1" "base s2" "improved s0" "improved s1" "improved s2")
failed=0

done_already() {  # $1 = tag; true if a finished run with this tag exists (smoke and real runs kept apart)
  local d
  for d in "$RUNS"/*-"$1"; do
    [[ -f "$d/metrics.json" ]] || continue
    if [[ "$d" == *-smoke-* ]]; then [[ ${#SMOKE[@]} -eq 1 ]] && return 0
    else [[ ${#SMOKE[@]} -eq 0 ]] && return 0; fi
  done
  return 1
}

for arm in "${arms[@]}"; do
  set -- $arm
  kind="$1"; s="$2"; tag="${kind}-${s}"
  if done_already "$tag"; then echo "=== ${tag} already done, skipped"; continue; fi
  extra=()
  [[ "$kind" == improved ]] && extra=(--camera-aug --balance-sources)
  log="$HOME/improve_${tag}.log"
  echo "=== ${tag} start $(date +%H:%M) seed=${SEEDS[$s]} ${extra[*]}"
  bash ml/fire_classifier/run_wsl_gpu.sh ml/fire_classifier/train.py --seed "${SEEDS[$s]}" --tag "$tag" \
    "${extra[@]}" "${SMOKE[@]}" > "$log" 2>&1
  rc=$?
  echo "=== ${tag} exit ${rc} $(date +%H:%M) $(grep 'run dir' "$log")"
  if [[ $rc -ne 0 ]]; then failed=$((failed + 1)); grep -E "Error|Traceback" "$log" | tail -n 3; fi
done
if [[ $failed -gt 0 ]]; then echo "=== ${failed} run(s) failed; logs: ~/improve_*.log"; exit 1; fi
