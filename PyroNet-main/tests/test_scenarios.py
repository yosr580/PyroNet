"""End-to-end behaviour of the PC pipeline on simulated field-node data."""
import pytest

from pyronet_pc.pipeline import Pipeline
from pyronet_pc.sources import Simulator, parse_line


def run(scenario, tmp_path):
    p = Pipeline(log_dir=tmp_path)
    levels = []
    for kind, data in Simulator(scenario, speed=0, duration_s=1300, seed=1):
        p.handle(kind, data)
        levels.append(p.state["level"])
    return max(levels), p


@pytest.mark.parametrize("scenario", ["smoulder", "flame"])
def test_fires_are_confirmed(scenario, tmp_path):
    top, p = run(scenario, tmp_path)
    assert top == 3 and p.alerts


@pytest.mark.parametrize("scenario", ["lighter", "alcohol"])
def test_nuisances_never_reach_fire(scenario, tmp_path):
    top, _ = run(scenario, tmp_path)
    assert top < 3


def test_clean_air_stays_quiet(tmp_path):
    top, _ = run("clean", tmp_path)
    assert top == 0


def test_parse_lines():
    k, d = parse_line("RAW,302000,412.0,380.5,501.2,230.0,24.10,48.0,1012.3,23.6,50")
    assert k == "raw" and d["mq"][3] == 230.0 and d["dht_rh"] == 50
    k, d = parse_line("FEAT,302000,0,3,1," + ",".join(["0.5"] * 12))
    assert k == "feat" and d["cues"] == 3 and len(d["features"]) == 12
    assert parse_line("[SENS] BME 24.1C")[0] == "log"


def test_parse_raw_flame_column():
    _, d = parse_line("RAW,302000,412.0,380.5,501.2,230.0,24.10,48.0,1012.3,23.6,50,0.35")
    assert d["flame"] == 0.35
    _, old = parse_line("RAW,302000,412.0,380.5,501.2,230.0,24.10,48.0,1012.3,23.6,50")
    assert old["flame"] == 0.0                     # logs from before the flame sensor


def test_flame_cue_levels():
    from pyronet_pc.fusion import Fusion
    f = Fusion(gas_threshold=0.5, cam_threshold=0.5)
    for _ in range(5):                             # flame alone: SUSPECTED, never FIRE
        d = f.step(0.0, {"flame": True}, 0, 0.0)
    assert d["level"] == 2 and d["cues"] == ["FLAME"] and d["s_node"] == 20.0
    for _ in range(5):                             # flame + CO: two different cues = FIRE
        d = f.step(0.0, {"flame": True, "co": True}, 0, 0.0)
    assert d["level"] == 3 and d["event_score"] >= 15 + 0.6 * 20
