# PyroNet handoff (state on 2026-11-14, 17:40)

Read this first when resuming. Nothing is committed yet (branch `feat/fire-classifier`, no commits). Never push without explicit approval.

## Goal

Fire/smoke classifier for the ESP32-CAM (TSYP14 NEXUS challenge): Keras MobileNetV2 alpha 0.35, 96x96 input, 2 sigmoid outputs [fire, smoke], full-int8 TFLite under 1 MB. Architecture must not change without explaining why.

## Done

- Dataset tooling in `ml/data_tools/`: `download_sources.py` (resumable, SHA-256 checked, pinned HF revisions), `build_dataset.py` (labels 1/0/-1, audit, near-duplicate groups, group split), `selftest_build.py` (17 checks, all pass), `box_size_analysis.py`, `error_sheets.py`, `download_figlib.py`.
- Datasets: `data/processed/pyronet_v1` (Pyro-SDIS grouped by camera; leaks sites across splits, kept only for old runs) and `pyronet_v2` (Pyro-SDIS grouped by site, 26 sites; current). Docs: `docs/DATASETS.md`, `docs/dataset_report.md`.
- Training: `ml/fire_classifier/train.py` (masked BCE, head then fine-tune, lr 1e-4, frozen BatchNorm, int8 export, int8 thresholds from val). `requantize.py` (calibration study: no gain).
- GPU: WSL Ubuntu-24.04, venv `~/pyronet-venv` (tensorflow[and-cuda] 2.21.0). C: is not mounted in WSL (`/etc/wsl.conf` automount disabled, deliberate), so code and data are copied into `~/PyroNet` with tar; see the header of `ml/fire_classifier/run_wsl_gpu.sh`.

## Best run so far: `ml/fire_classifier/runs/20261114-170337` (data v2, honest site split)

| Test AUC | float | int8 |
|---|---|---|
| fire | 0.970 | 0.954 |
| smoke, all | 0.892 | 0.858 |
| smoke, D-Fire | 0.934 | 0.891 |
| smoke, Pyro-SDIS (unseen sites) | 0.64 | 0.68 |

int8 file 630,760 bytes; ops CONV_2D, DEPTHWISE_CONV_2D, ADD, MEAN, FULLY_CONNECTED, LOGISTIC.

Findings: tower smoke on unseen sites is weak. Pyro-SDIS plumes are tiny (median 2.4 px at 96x96) but larger plumes do not score better; errors are dusk, haze, backlight and night frames, and false positives are plain tower landscapes (Pyro-SDIS is 87 % positive, a likely shortcut). More int8 calibration data does not reduce the int8 loss; quantization-aware training would be needed (tfmot needs tf_keras with Keras 3; untested).

## In progress at handoff

Two downloads, both resumable (rerun the same command to continue):

```bash
# FASDD_UAV, HF mirror hanvithSai/gavin-fasdd-uav-raw @4910724, 15.35 GB -> data/raw/fasdd/mirror/
ml/.venv/Scripts/python.exe -I -X utf8 -u ml/data_tools/download_sources.py fasdd-uav
# FIgLib subset, 40 colour cameras, one per site, cap 3 GB -> data/raw/figlib/ (CC BY-NC 4.0)
ml/.venv/Scripts/python.exe -I -X utf8 -u ml/data_tools/download_figlib.py --max 40 --max-gb 3
```

At 17:38: FASDD 5.97 of 15.1 GB; FIgLib 14 of 40 archives.

## Update 2026-11-14, 18:20

- Both downloads had stopped and were restarted with the commands above. At 18:17: FASDD 8.5 of 15.35 GB (about 2.4 MB/s), FIgLib 28 of 40 archives (2.0 of 3 GB). `20250123_GilmanFire_tdllns-mobo-c.tgz` is empty (0 jpg).
- FASDD annotations verified (annotations.tar, before images finish): 25,097 label files; split lists 12,551/8,365/4,181, disjoint, union 25,097; boxes class 0 = 36,308, class 1 = 17,222; file-name prefixes confirm 0 = fire, 1 = smoke (fire_ -> only 0, smoke_ -> only 1). 2 `bothFireAndSmoke_` files have fire boxes only. Licence on ScienceDB still unconfirmed.
- `build_dataset.py` now has `ingest_fasdd` (reads images lazily by tar offset), `ingest_figlib` (smoke = offset >= 0, fire = -1, group = camera site), VERSION `pyronet_v3`, and pinned splits: every pyronet_v2 image keeps its v2 split (`PYRONET_PIN_SPLITS`), so all ablation arms share the v2 test images. New images that would bridge pinned splits through near duplicates are excluded and counted in the report.
- `selftest_build.py`: 26 checks, all pass (FASDD class mapping, official split, prefix flag, macOS metadata, FIgLib labels and site groups, pinned-split rebuild).
## Update 2026-11-14, 20:25: pyronet_v3 and data ablation (done)

- Downloads complete: FASDD `images.tar` 15,120 MB (SHA-256 checked), FIgLib 40 archives 2.85 GB. FASDD licence on the ScienceDB record: CC BY-SA 4.0 (the mirror says CC BY 4.0); see `docs/DATASETS.md`.
- `pyronet_v3`: 61,480 images (Pyro-SDIS 12,219, D-Fire 21,527, FASDD 24,910, FIgLib 2,824 from 39 sites). Groups across splits 0; all 33,746 v2 images keep their v2 split; 160 new images excluded as bridges between pinned splits. A first build had 4 groups across splits (cross-source near-duplicate groups split per source); fixed in `greedy_split`, self-test now 27/27.
- `train.py`: `--sources` filters train/val only (test never filtered), `--tag` names the run; images are gathered by index from the numpy cache (from_tensor_slices copied ~3 GB into a second tensor; WSL has 7 GB). Model unchanged (412,770 params, int8 630,760 bytes).
- `ablation_v3.sh` runs the three arms in WSL. Runs: `20261114-194453-v2only`, `20261114-195321-fasdd`, `20261114-200517-fasdd-figlib`. Single seed each.

Test AUC, float / int8, same test images for every arm:

| output, source (n) | v2 only | +FASDD | +FASDD+FIgLib |
|---|---|---|---|
| fire, D-Fire (3226) | 0.970 / 0.962 | 0.962 / 0.947 | 0.972 / 0.960 |
| fire, FASDD (3734) | 0.942 / 0.915 | 0.990 / 0.981 | 0.992 / 0.985 |
| smoke, D-Fire (3226) | 0.937 / 0.903 | 0.909 / 0.852 | 0.942 / 0.896 |
| smoke, FASDD (3734) | 0.703 / 0.648 | 0.910 / 0.844 | 0.922 / 0.831 |
| smoke, FIgLib (429) | 0.570 / 0.582 | 0.580 / 0.566 | 0.706 / 0.754 |
| smoke, Pyro-SDIS (1484) | 0.640 / 0.683 | 0.672 / 0.716 | 0.602 / 0.645 |

Reading (single seed, so differences of a few hundredths are within noise):
- FASDD scores are in-domain and may be inflated: FASDD has no flight IDs, so similar frames of one flight can sit in train and test.
- Training on FIgLib lifts FIgLib smoke (0.57 to 0.71 float, 0.75 int8) but not Pyro-SDIS (0.60, the lowest of the three). Tower smoke on unseen sites remains the weak point; FIgLib's test set is only about 6 sites.
- With FIgLib added, D-Fire is back to its v2 level, so the all-sources model loses nothing on D-Fire and gains on FASDD and FIgLib. Candidate model: `20261114-200517-fasdd-figlib`.
- Validation is now dominated by FASDD, so early stopping and the val-chosen thresholds follow FASDD more than tower cameras.

Live check: `ml/fire_classifier/live_web.py` serves `live_web/index.html` on 127.0.0.1:8765 and runs the newest int8 model (same preprocessing as training); the page reads the webcam in the browser and opens in Opera GX. Desktop shortcut `PyroNet Live` starts it. No extra dependencies (an earlier OpenCV version was replaced and `opencv-python` uninstalled). Browser-verified headless with a fake camera at 375/768/1280 px: about 44 fps, 10 ms per frame on the server, 0 console errors. One real indoor frame scored fire 0.64, smoke 0.93 with the +FASDD model: expect false alarms indoors.

Suggested next: several seeds per arm before trusting small differences; a site-held-out evaluation for towers that does not rely on Pyro-SDIS alone; check FASDD leakage (e.g. group by capture time or GPS if the TDML JSON has it).

## Next steps (saved 2026-11-14, 21:00; the 18:20 list is done)

Verdict on the best model (`20261114-200517-fasdd-figlib`): fits the device limits (int8 630,760 bytes), fire detection good (test AUC int8 0.965), tower smoke weak (Pyro-SDIS 0.645, FIgLib 0.754), never tested on ESP32-CAM images or on the device. A live phone-camera test (Windows connected camera) showed the camera domain gap. Fit for a prototype, not yet for a reliable alarm.

1. Commit the current work (uncommitted on `feat/fire-classifier`); ask the user first, never push without approval.
2. On the ESP32-CAM: run the int8 model; check tensor arena / RAM, time per frame, and that its outputs match the PC for the same images.
3. Collect ESP32-CAM frames at the planned site (mostly no-fire scenes, plus smoke); measure, set thresholds per camera, then fine-tune. A "False alarm / Missed" labelling button in PyroNet Live writing to `data/raw/live_captures/` (plus a builder reader) would help collect them.
4. Improvement round, ready to run offline: desktop icon `PyroNet Training Round` runs `ml/fire_classifier/improve_round.cmd` (copies code to WSL, `improve_round.sh` trains base-s1, base-s2, improved-s0..s2, copies runs back, `summarize_runs.py` writes `runs/improve_round_summary.md`; resumable, finished runs are skipped). New `train.py` flags, all off by default: `--seed`, `--camera-aug`, `--balance-sources`. Whole chain verified with `PYRONET_ROUND_SMOKE=1` (tiny runs, exit 0, summary written). Details (GPU estimates from the 14.4 min all-sources run):
   - camera-robust augmentation (blur, noise, JPEG artefacts, white balance; no hue shift) + source-balanced sampling and source-weighted validation, 3 seeds each vs the current setup: 5 new runs, about 75-90 min (one test run about 15-18 min; plus about 20 min of coding).
   - tiled inference (same 96x96 model on frame tiles, labels from boxes, alarm if any tile fires): about 25-40 min per run; needs firmware support for several inferences per frame.
   - larger input (128 or 160 px): model change, needs user approval and an on-device RAM/time check; about 30-40 min per run at 160 px.
5. Alarm logic in firmware: require detections on several consecutive frames; treat smoke as a warning until step 3 shows better results.

## Update 2026-11-15: improvement round result, deployed model, site labelling

- Improvement round finished (`runs/improve_round_summary.md`, 3 seeds per arm). Camera augmentation + source balancing: float unchanged; int8 smoke test AUC 0.828 ± 0.018 -> 0.862 ± 0.014 (all sources) and 0.841 -> 0.876 (FASDD), larger than both SDs. Fire unchanged. Pyro-SDIS and FIgLib smoke stay at 0.6-0.7.
- Deployed model: `20261114-231038-improved-s0`, chosen on validation (lowest monitored val loss 0.4736, tied with s2; highest val AUC fire 0.972, smoke 0.885). Test int8 AUC fire 0.965, smoke 0.877. `ml/fire_classifier/export_model.py` wrote `ml/fire_classifier/deployed/`: `pyronet_int8.tflite` (byte-identical to the run, SHA-256 `f9695b16…`), `pyronet_model.h` (C array `g_pyronet_model`, alignas(16), round-trip checked) and `deployed.json` (input/output quantisation, val thresholds, metrics). No firmware is in this repository yet; the header is the hand-off point.
- PyroNet Live uses the deployed model by default. New `--esp32 http://<camera-ip>` reads frames from the ESP32-CAM's `/capture`. New label buttons Clear / Smoke / Fire (keys 1/2/3) save the scored frame to `data/raw/live_captures/<camera>/<date>/` (see `docs/DATASETS.md`, Live captures). With no frame (camera offline) the banner shows NO SIGNAL, never CLEAR, and labelling is refused.
- `build_dataset.py` reads live captures (`ingest_live`, ESP32 frames only, group camera + day). `selftest_build.py`: 32 checks, all pass.
- Verified in a browser (Playwright) with a fake ESP32-CAM server: 17-20 fps, labels saved with correct side files, bad camera ID / label / non-JPEG rejected, offline and recovery, 375 px layout, 0 console errors while the camera is up. Not yet tried with a real ESP32-CAM.

Next: put the ESP32-CAM at the site (CameraWebServer firmware, `/capture`), run `live_web.py --esp32 http://<ip>`, and label frames from dawn to night over several days (target ≥ 2,000 Clear and ≥ 200 Smoke), plus safe smoke tests at 20/50/100 m. Then rebuild the dataset, fine-tune with the improved recipe and set per-camera thresholds from site Clear frames.

## Update 2026-12-06: fire-only model for the TSYP paper-burn demo

Goal changed: the demo burns a sheet of paper in front of the ESP32-CAM, so the model is trained for **fire only** (user decision). The architecture is unchanged (2 outputs); the smoke output is masked in the loss and must be ignored by the firmware.

Done (commits `def30fa`, `39a1afc`, `3db7d34`, all local; the repo has **no git remote**, so nothing can be pushed until one is added):
- New sources: BoWFire (226 images, fire masks, fire-like negatives; `data/raw/bowfire/`) and FASDD_CV (95,126 ground-level images, Roboflow export from HF `seawsurf/fire_smoke_dataset_fasdd_cv@896dec15`; `data/raw/fasdd/cv_mirror/`). Readers `ingest_bowfire`, `ingest_fasdd_cv`; counts match the README / card. DFS was not downloaded (OneDrive refuses scripts, no licence).
- FASDD_CV cap (`cap_fasdd_cv`): all fire-only, 7,500 fire+smoke, 5,000 neither, 0 smoke-only.
- `pyronet_v4` built: 85,953 images, 0 groups across splits, all 61,480 v3 images keep their split (v4 pins v3). Self-test 41/41. Copied to WSL `~/PyroNet/data/processed/pyronet_v4`.
- `train.py --fire-only`: train/val drop images without a fire label and smoke-only images; smoke set to -1. Test set not filtered.

Run `20261206-152142-v4-fireonly-improved-s0` (`--fire-only --camera-aug --balance-sources`, seed 20261114), int8 fire AUC on the same v4 test images, deployed model in brackets:
FASDD_CV 0.978 (0.849), BoWFire 0.938 (0.936; false alarms 3 vs 8), FASDD_UAV 0.977 (0.976), D-Fire **0.934 (0.965; false alarms 514 vs 300)**. Single seed. Not deployed.

In progress at save (16:00 approx.): `train.py --fire-only --smoke-negatives` (new flag, uncommitted until this save: keeps smoke-only images as fire = 0 examples, to recover D-Fire), tag `v4-fireonly-smokeneg-s0`, log `~/train_v4_smokeneg.log` in WSL. The same background job then runs `/tmp/eval3.py` (scores deployed, fire-only and smoke-neg int8 models on the v4 test set). If the session ended, rerun the evaluation by hand: the script is the eval loop over `t.load_split("test")`, `t.predict_int8`, `t.evaluate(... thresholds_from_val_int8 ...)`.

Next:
1. Compare the three models; pick the one for the demo (FASDD_CV and BoWFire matter most, D-Fire false alarms second). Copy its run back (`tar` from WSL) and deploy with `export_model.py`.
2. Record burning-paper frames with the ESP32-CAM in PyroNet Live (key 3 = Fire) at demo distance and lighting, plus decoys (phone light, orange cloth, lamps); fine-tune on them and set the threshold from those frames.
3. Firmware: use the fire output only; require fire on several consecutive frames.

## Update 2026-12-07: fire-only round done, new deployed model

- The `--smoke-negatives` run had died at epoch 3 (session end); it was rerun as `20261207-014909-v4-fireonly-smokeneg-s0`. `fireonly_round.sh` then trained seeds s1 = 1 and s2 = 2 of both fire-only arms (all exit 0) and ran `compare_int8.py` on the unfiltered v4 val and test splits (int8, every model with its own val thresholds). Results: `runs/compare_int8_pyronet_v4_{val,test}.json`.
- Selection on validation only. Validation loss cannot compare the arms (each arm filters val differently), so the score is the source-balanced fire AUC (mean of per-source AUCs) on the same unfiltered val images.

Source-balanced fire AUC, int8 (mean ± SD over 3 seeds):

| arm | val | test |
|---|---|---|
| previous deployed model | 0.9294 | 0.9314 |
| fire-only (`--fire-only --camera-aug --balance-sources`) | 0.9691 ± 0.0014 | 0.9611 ± 0.0045 |
| fire-only + `--smoke-negatives` | 0.9732 ± 0.0038 | 0.9663 ± 0.0004 |

- Deployed: `20261207-025604-v4-smokeneg-s2` (best val seed of the winning arm, 0.9757). SHA-256 `1333bb99…`, 630,760 bytes, same ops, header round-trip checked. Fire threshold (val, int8): best_f1 0.22, recall90 0.41. The smoke output is not trained and must be ignored.
- Test, deployed run vs previous model (fire AUC / false alarms at best_f1): FASDD_CV 0.974 / 151 (0.849 / 422), BoWFire 0.946 / 4 (0.936 / 8), FASDD_UAV 0.987 / 126 (0.976 / 108), D-Fire 0.958 / 421 (0.965 / 300). D-Fire false alarms remain higher than the previous model; smoke negatives recovered part of the loss (fire-only arm: 483-520).
- The arm difference on val (0.004) is about one SD of the smoke-negatives arm; the choice is supported by lower D-Fire false alarms and higher overall AUC in all three seeds, but it is not a large margin.

Next: unchanged from 2026-12-06 steps 2-3 (burning-paper and decoy frames from the real ESP32-CAM, threshold from those frames, consecutive-frame alarm in firmware).
