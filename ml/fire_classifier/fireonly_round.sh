#!/usr/bin/env bash
# Author: Oussama Ben Henia — 2026
# Fire-only round on pyronet_v4 (TSYP paper-burn demo), same model and test set.
#   fireonly-sN   --fire-only --camera-aug --balance-sources
#                 (s0 = run 20261206-152142-v4-fireonly-improved-s0)
#   smokeneg-sN   the same plus --smoke-negatives (smoke-only images kept as fire = 0)
#                 (s0 = run *-v4-fireonly-smokeneg-s0)
# Seeds: s0 = 20261114 (train.py default), s1 = 1, s2 = 2, as in improve_round.sh.
# Resumable: an arm whose run folder already holds metrics.json is skipped.
# After training, compare_int8.py scores every run and the deployed model on the
# unfiltered v4 validation and test splits.
#
# Run inside WSL from ~/PyroNet (code and data/processed/pyronet_v4 copied in
# with tar, see run_wsl_gpu.sh). Runs are sequential: WSL has 7 GB of RAM and
# one run holds about 5 GB.
set -uo pipefail
cd "$(dirname "$0")/../.."
export PYRONET_DATA=pyronet_v4
RUNS=ml/fire_classifier/runs
declare -A SEEDS=([s0]=20261114 [s1]=1 [s2]=2)
arms=("smokeneg s1" "fireonly s1" "smokeneg s2" "fireonly s2")
failed=0

run_of() {  # $1 = tag; prints the finished run folder with this tag, if any
  local d
  for d in "$RUNS"/*-v4-"$1"; do [[ -f "$d/metrics.json" ]] && { echo "$d"; return 0; }; done
  return 1
}

for arm in "${arms[@]}"; do
  set -- $arm
  kind="$1"; s="$2"; tag="v4-${kind}-${s}"
  if run_of "${kind}-${s}" >/dev/null; then echo "=== ${tag} already done, skipped"; continue; fi
  extra=(--fire-only --camera-aug --balance-sources)
  [[ "$kind" == smokeneg ]] && extra+=(--smoke-negatives)
  log="$HOME/fireonly_${tag}.log"
  echo "=== ${tag} start $(date +%H:%M) seed=${SEEDS[$s]} ${extra[*]}"
  bash ml/fire_classifier/run_wsl_gpu.sh ml/fire_classifier/train.py --seed "${SEEDS[$s]}" --tag "$tag" \
    "${extra[@]}" > "$log" 2>&1
  rc=$?
  echo "=== ${tag} exit ${rc} $(date +%H:%M)"
  if [[ $rc -ne 0 ]]; then failed=$((failed + 1)); grep -E "Error|Traceback" "$log" | tail -n 3; fi
done

models=(deployed)
for d in "$RUNS"/*-v4-fireonly-improved-s0 "$RUNS"/*-v4-fireonly-s[12] "$RUNS"/*-v4-fireonly-smokeneg-s0 "$RUNS"/*-v4-smokeneg-s[12]; do
  [[ -f "$d/metrics.json" ]] && models+=("runs/$(basename "$d")")
done
for split in val test; do
  echo "=== compare ${split} $(date +%H:%M): ${models[*]}"
  bash ml/fire_classifier/run_wsl_gpu.sh ml/fire_classifier/compare_int8.py --split "$split" "${models[@]}" \
    > "$HOME/compare_v4_${split}.log" 2>&1 || { echo "compare ${split} failed"; failed=$((failed + 1)); }
done
echo "=== round finished $(date +%H:%M), ${failed} failure(s)"
[[ $failed -eq 0 ]]
