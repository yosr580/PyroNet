@echo off
rem Author: Oussama Ben Henia - 2026
rem Runs the PyroNet improvement round end to end, offline:
rem   1. copy the training code (and pyronet_v3 if missing) into WSL
rem   2. train the 5 runs on the GPU (ml/fire_classifier/improve_round.sh; resumable)
rem   3. copy the run folders back to Windows
rem   4. write ml/fire_classifier/runs/improve_round_summary.md
rem Expected time: about 75-90 minutes. Keep the laptop plugged in and awake.
rem Set PYRONET_ROUND_SMOKE=1 before starting for a few-minute pipeline check.
setlocal
cd /d "%~dp0..\.."
set "DISTRO=Ubuntu-24.04"
title PyroNet improvement round
echo PyroNet improvement round - started %date% %time%
echo.

echo [1/4] Copying training code into WSL...
tar -cf - ml/fire_classifier/train.py ml/fire_classifier/run_wsl_gpu.sh ml/fire_classifier/improve_round.sh | wsl.exe -d %DISTRO% -- bash -c "mkdir -p ~/PyroNet && tar -xf - -C ~/PyroNet && sed -i 's/\r$//' ~/PyroNet/ml/fire_classifier/*.sh"
if errorlevel 1 goto fail
wsl.exe -d %DISTRO% -- bash -c "test -f ~/PyroNet/data/processed/pyronet_v3/labels.csv"
if errorlevel 1 (
  echo       pyronet_v3 missing in WSL, copying it ^(1.5 GB^)...
  tar -cf - data/processed/pyronet_v3 | wsl.exe -d %DISTRO% -- bash -c "tar -xf - -C ~/PyroNet"
  if errorlevel 1 goto fail
)

echo [2/4] Training on the GPU (5 runs; progress lines below)...
wsl.exe -d %DISTRO% -- bash -c "cd ~/PyroNet && PYRONET_ROUND_SMOKE=%PYRONET_ROUND_SMOKE% bash ml/fire_classifier/improve_round.sh"
if errorlevel 1 goto fail

echo [3/4] Copying results back...
wsl.exe -d %DISTRO% -- bash -c "cd ~/PyroNet && tar -cf - ml/fire_classifier/runs" | tar -xf -
if errorlevel 1 goto fail

echo [4/4] Summary...
if "%PYRONET_ROUND_SMOKE%"=="1" (
  ml\.venv\Scripts\python.exe -I -X utf8 ml\fire_classifier\summarize_runs.py --smoke
) else (
  ml\.venv\Scripts\python.exe -I -X utf8 ml\fire_classifier\summarize_runs.py
)
if errorlevel 1 goto fail
echo.
echo Done %date% %time%. Results: ml\fire_classifier\runs\improve_round_summary.md
pause
exit /b 0

:fail
echo.
echo FAILED at the step above. Run logs are in WSL: ~/improve_*.log
echo Restarting this script resumes: finished runs are skipped.
pause
exit /b 1
