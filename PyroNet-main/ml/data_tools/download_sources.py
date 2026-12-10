# Author: Oussama Ben Henia — 2026
"""Download raw PyroNet dataset sources into data/raw/, resumably and verifiably.

Each Hugging Face file is pinned to a commit SHA and checked against the
SHA-256 that the Hub records for it (Git LFS pointer). Downloads resume with
HTTP Range requests, so a dropped connection does not restart a large file.

Usage (from the repository root):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/data_tools/download_sources.py pyro-sdis d-fire

Sources that cannot be fetched by script (FASDD, the official D-Fire OneDrive
links) are documented in docs/DATASETS.md and must be placed by hand.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import requests
from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
UA = {"User-Agent": "pyronet-dataset-downloader/0.1"}

# Pinned Hugging Face revisions. Change a SHA only deliberately, and record why
# in docs/DATASETS.md.
HF_SOURCES = {
    "pyro-sdis": {
        "repo": "pyronear/pyro-sdis",
        "revision": "ebfc02d0cba7f7dfe0623d13bcf0f0aa8a38e3ee",  # v2.0, 2026-09-23
        "dest": RAW / "pyro-sdis",
    },
    "d-fire": {
        # Third-party raw mirror of D-Fire; the official OneDrive links refuse
        # scripted access. Integrity is checked against the official counts in
        # the audit step, not assumed.
        "repo": "hanvithSai/gavin-dfire-raw",
        "revision": "fee27ef6934d5bb569ae6271c123673f10a877c8",  # 2026-09-13
        "dest": RAW / "d-fire" / "mirror",
    },
    "fasdd-uav": {
        # Same publisher's raw mirror of FASDD_UAV (the ScienceDB page needs a
        # browser and served about 0.5 MB/s). Checked against the official
        # counts (25,097 images; 12,551/8,365/4,181 split) in the build step.
        "repo": "hanvithSai/gavin-fasdd-uav-raw",
        "revision": "4910724940a1e284a5821b02eaef9dc5598bc1bf",  # 2026-09-14
        "dest": RAW / "fasdd" / "mirror",
    },
    "fasdd-cv": {
        # Third-party mirror of FASDD_CV (ground-level images, one zip). Card
        # counts: 95k images; fire only 12.5k, smoke only 23.3k, both 20.1k,
        # neither 39.1k. Checked against those counts in the build step.
        "repo": "seawsurf/fire_smoke_dataset_fasdd_cv",
        "revision": "896dec15c93396ed4990ad502a187be9271e38e7",  # 2026-07-22
        "dest": RAW / "fasdd" / "cv_mirror",
    },
}

# Plain-URL sources. Their hosts publish no checksum, so the SHA-256 is pinned
# after the first verified download (None means "not pinned yet").
URL_SOURCES = {
    "bowfire": {
        # Official BoWFire release (Chino et al., SIBGRAPI 2015) on Bitbucket.
        "url": "https://bitbucket.org/gbdi/bowfire-dataset/downloads/BoWFireDataset.zip",
        "size": 291_275_697,
        "sha256": "87ad45534724a7e8f3bec5d15c7e00c7758c5d757f9550b710a1154ba5550cba",  # 2026-12-06
        "dest": RAW / "bowfire" / "BoWFireDataset.zip",
    },
}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(url: str, dest: Path, size: int, sha: str | None, retries: int = 50) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    if dest.exists() and dest.stat().st_size == size and (sha is None or sha256_of(dest) == sha):
        print(f"ok (cached) {dest.relative_to(ROOT)}", flush=True)
        return
    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        if have >= size:
            break
        headers = dict(UA, Range=f"bytes={have}-")
        try:
            with requests.get(url, headers=headers, stream=True, timeout=(30, 120)) as r:
                if r.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {r.status_code}")
                mode = "ab" if r.status_code == 206 else "wb"
                with part.open(mode) as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
        except Exception as e:  # network errors: resume after a pause
            print(f"  retry {attempt}: {type(e).__name__}: {e}", flush=True)
            time.sleep(min(60, 5 * attempt))
    if part.stat().st_size != size:
        raise RuntimeError(f"size mismatch for {dest}: {part.stat().st_size} != {size}")
    if sha is not None and sha256_of(part) != sha:
        raise RuntimeError(f"SHA-256 mismatch for {dest}")
    part.replace(dest)
    print(f"ok {dest.relative_to(ROOT)} ({size / 1e6:.1f} MB)", flush=True)


def download_hf(name: str) -> None:
    cfg = HF_SOURCES[name]
    info = HfApi().dataset_info(cfg["repo"], revision=cfg["revision"], files_metadata=True)
    files = sorted(info.siblings, key=lambda s: s.size or 0)  # small files first
    manifest = []
    for s in files:
        sha = s.lfs.sha256 if s.lfs else None
        url = f"https://huggingface.co/datasets/{cfg['repo']}/resolve/{cfg['revision']}/{s.rfilename}"
        fetch(url, cfg["dest"] / s.rfilename, s.size, sha)
        manifest.append({"file": s.rfilename, "size": s.size, "sha256": sha})
    (cfg["dest"] / "_download_manifest.json").write_text(
        json.dumps({"repo": cfg["repo"], "revision": cfg["revision"], "files": manifest}, indent=1),
        encoding="utf-8",
    )
    print(f"done {name}: {len(manifest)} files", flush=True)


def download_url(name: str) -> None:
    cfg = URL_SOURCES[name]
    fetch(cfg["url"], cfg["dest"], cfg["size"], cfg["sha256"])
    sha = sha256_of(cfg["dest"])
    (cfg["dest"].parent / "_download_manifest.json").write_text(
        json.dumps({"url": cfg["url"], "size": cfg["size"], "sha256": sha}, indent=1),
        encoding="utf-8",
    )
    print(f"done {name}: sha256 {sha}", flush=True)


if __name__ == "__main__":
    for arg in sys.argv[1:] or [*HF_SOURCES, *URL_SOURCES]:
        if arg in URL_SOURCES:
            download_url(arg)
        else:
            download_hf(arg)
