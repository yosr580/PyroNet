#!/usr/bin/env bash
# Author: Oussama Ben Henia — 2026
# Run a PyroNet Python script on the GPU through WSL2 (Ubuntu 24.04).
#
# Native Windows TensorFlow has no GPU support after 2.10, so GPU training uses
# a separate venv inside WSL: ~/pyronet-venv with tensorflow[and-cuda]==2.21.0.
# TensorFlow loads libcusolver.so.11 by name and does not find the copy that pip
# installs under site-packages/nvidia/, so every nvidia/*/lib folder is added to
# LD_LIBRARY_PATH here (diagnosed 2026-11-14: "Could not load dynamic library
# 'libcusolver.so.11'", which made TensorFlow skip the GPU).
#
# This WSL instance does not mount C: (/etc/wsl.conf: automount disabled, a
# deliberate isolation setting), so the code and data/processed/ are copied into
# ~/PyroNet with a tar stream, and run results are copied back the same way.
#
# Usage, from Git Bash on Windows (repository root):
#   tar -cf - ml/fire_classifier data/processed/pyronet_v1 | wsl.exe -d Ubuntu-24.04 -- bash -c 'mkdir -p ~/PyroNet && tar -xf - -C ~/PyroNet'
#   MSYS_NO_PATHCONV=1 wsl.exe -d Ubuntu-24.04 -- bash -c 'cd ~/PyroNet && bash ml/fire_classifier/run_wsl_gpu.sh ml/fire_classifier/train.py [args]'
#   MSYS_NO_PATHCONV=1 wsl.exe -d Ubuntu-24.04 -- bash -c 'cd ~/PyroNet && tar -cf - ml/fire_classifier/runs' | tar -xf -
set -euo pipefail
VENV="${PYRONET_VENV:-$HOME/pyronet-venv}"
NV="$VENV/lib/python3.12/site-packages/nvidia"
libs=""
for d in "$NV"/*/lib; do libs="$libs:$d"; done
export LD_LIBRARY_PATH="${libs#:}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export TF_CPP_MIN_LOG_LEVEL="${TF_CPP_MIN_LOG_LEVEL:-2}"
cd "$(dirname "$0")/../.."   # repository root
exec "$VENV/bin/python" -u "$@"
