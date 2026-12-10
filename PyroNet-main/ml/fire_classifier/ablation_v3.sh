#!/usr/bin/env bash
# Author: Oussama Ben Henia — 2026
# Data ablation on pyronet_v3: same model, same test set, three training sets.
#   v2only        Pyro-SDIS + D-Fire (the pyronet_v2 sources)
#   fasdd         + FASDD_UAV
#   fasdd-figlib  + FASDD_UAV + FIgLib (all sources)
# train.py filters train and val with --sources and never filters the test set,
# so every arm is scored on the same test images, per source.
#
# Run inside WSL from the repository root (see run_wsl_gpu.sh for the copy steps):
#   bash ml/fire_classifier/ablation_v3.sh
# Logs: ~/ablation_<tag>.log. Run folders: ml/fire_classifier/runs/<time>-<tag>.
set -uo pipefail
cd "$(dirname "$0")/../.."
export PYRONET_DATA=pyronet_v3
arms=("v2only|pyro-sdis,d-fire" "fasdd|pyro-sdis,d-fire,fasdd-uav" "fasdd-figlib|")
for arm in "${arms[@]}"; do
  tag="${arm%%|*}"
  src="${arm#*|}"
  log="$HOME/ablation_${tag}.log"
  echo "=== ${tag} start $(date +%H:%M) sources=[${src:-all}]"
  bash ml/fire_classifier/run_wsl_gpu.sh ml/fire_classifier/train.py --sources "$src" --tag "$tag" > "$log" 2>&1
  rc=$?
  echo "=== ${tag} exit ${rc} $(date +%H:%M) $(grep 'run dir' "$log")"
done
