"""The PC models must give the same probabilities as the C headers flashed on the boards."""
import shutil
import subprocess

import numpy as np
import pandas as pd
import pytest

from conftest import DATA, ROOT
from pyronet_pc import config as C
from pyronet_pc.danger_model import DangerModel, initial_spread_index
from pyronet_pc.gas_model import GasModel


def test_gas_model_matches_c_header():
    ref = pd.read_csv(DATA / "gas_reference.csv")
    p = GasModel().predict(ref[list(C.FEATURES)].to_numpy())
    assert np.abs(p - ref.p_fire_c.to_numpy()).max() < 1e-5


def test_gas_model_threshold_and_monotonic():
    g = GasModel()
    assert 0 < g.threshold < 1
    x = np.zeros((1, 12), np.float32)
    lo = g.predict(x)[0]
    x[0, 0] = x[0, 2] = x[0, 10] = 10.0         # much more gas and CO
    assert g.predict(x)[0] >= lo


def test_danger_model_matches_c_header():
    ref = pd.read_csv(DATA / "danger_reference.csv")
    m = DangerModel()
    p = np.array([m.probability(*r) for r in ref[["ffmc", "isi", "fwi"]].to_numpy()])
    assert np.abs(p - ref.p_c.to_numpy()).max() < 1e-5


def test_danger_increases_with_fwi_codes():
    m = DangerModel()
    assert m.from_weather(60, 2, 10)["p_fire_day"] < m.from_weather(92, 35, 30)["p_fire_day"]
    assert m.from_weather(92, 35, 30)["danger_class"] in ("VERY HIGH", "EXTREME")


def test_isi_reference_value():
    assert abs(initial_spread_index(90, 20) - 11.7) < 0.2     # same as the central node


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc not installed")
def test_headers_compile(tmp_path):
    src = tmp_path / "main.c"
    src.write_text('#include "risk_model.h"\n#include "danger_model.h"\n#include <stdio.h>\n'
                   'int main(void){float x[12]={0},p[2];risk_model_predict_proba(x,p);'
                   'printf("%f %f\\n",p[1],danger_probability(90,10,30));return 0;}\n')
    for h in ["models/gas/risk_model.h", "models/danger/danger_model.h"]:
        shutil.copy(ROOT / h, tmp_path)
    subprocess.run(["gcc", "-O2", "-o", str(tmp_path / "m"), str(src), "-lm"], check=True)
    out = subprocess.run([str(tmp_path / "m")], capture_output=True, text=True, check=True).stdout.split()
    assert len(out) == 2
