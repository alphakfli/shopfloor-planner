"""The stopwatch's own logic (app/stopwatch/core.js), run with Node, and its statistics against the Python formula."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from shopfloor.sample_fillpack import ABNORMAL, ELEMENTS
from shopfloor.time_study import more_cycles, required_cycles

CORE = Path(__file__).resolve().parents[1] / "app" / "stopwatch" / "core.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")


def _js(body: str):
    out = subprocess.run(["node", "-e", f"const C = require({json.dumps(str(CORE))}); const out = (() => {{ {body} }})();"
                          "console.log(JSON.stringify(out));"], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


TEN_LAPS = "let s = C.start(C.empty(), 1000, 'TS', 'E1'); for (let k = 1; k <= 10; k++) s = C.lap(s, 1000 + 3000 * k + 5 * k * k);"


def test_ten_laps_and_stop_give_ten_cycles():
    s = _js(TEN_LAPS + "return C.stop(s);")
    assert s["run"] is None and len(s["pending"]) == 1
    laps = s["pending"][0]["laps"]
    assert len(laps) == 10
    assert laps[0]["seconds"] == pytest.approx(3.005) and laps[9]["seconds"] == pytest.approx(3.095)
    assert len({x["recorded_at"] for x in laps}) == 10


def test_undo_removes_only_the_last_lap():
    before, after = _js(TEN_LAPS + "return [C.laps(s.run), C.laps(C.undo(s).run)];")
    assert after == before[:9]
    # the cycle runs on from the lap before: an accidental tap loses no time
    laps = _js("let s = C.start(C.empty(), 0, 'TS', 'E1'); s = C.lap(s, 3000); s = C.lap(s, 3400); s = C.undo(s);"
               "s = C.lap(s, 6100); return C.laps(s.run);")
    assert [x["seconds"] for x in laps] == [3.0, 3.1]
    assert _js("const s = C.start(C.empty(), 0, 'TS', 'E1'); return C.laps(C.undo(s).run);") == []


def test_abnormal_laps_stay_on_record_and_leave_the_average():
    laps, st = _js("let s = C.start(C.empty(), 0, 'TS', 'E2'); [6000, 20500, 26000].forEach((t) => { s = C.lap(s, t); });"
                   "s = C.flag(s, 1, 'dropped part'); const l = C.laps(s.run); return [l, C.stats({ valid: [], abnormal: 0 }, l)];")
    assert [x["reason"] for x in laps] == ["", "dropped part", ""] and laps[1]["seconds"] == 14.5
    assert st["timed"] == 3 and st["valid"] == 2 and st["average"] == pytest.approx(5.75)


def test_laps_wait_until_the_app_confirms_them():
    kept, gone = _js(TEN_LAPS + "s = C.stop(s); return [C.acknowledge(s, ['other']), C.acknowledge(s, [s.pending[0].run_id])];")
    assert len(kept["pending"]) == 1 and gone["pending"] == []


def test_a_refresh_keeps_the_running_time():
    # the page state is only time stamps, so storing and reloading it in the middle of a cycle changes nothing
    laps = _js("let s = C.lap(C.start(C.empty(), 1000, 'TS', 'E1'), 4000); s = JSON.parse(JSON.stringify(s));"
               "return C.laps(C.lap(s, 7250).run);")
    assert [x["seconds"] for x in laps] == [3.0, 3.25]


def test_statistics_match_the_python_formula():
    for eid, spec in ELEMENTS.items():
        cycles = spec[4]
        bad = {n for (e, n) in ABNORMAL if e == eid}
        valid = [c for n, c in enumerate(cycles, 1) if n not in bad]
        st = _js(f"return C.stats({{ valid: {json.dumps(valid)}, abnormal: {len(bad)} }}, []);")
        need = required_cycles(valid)
        assert (st["needed"], st["more"]) == (need, more_cycles(len(valid), len(cycles), need)), eid
        assert st["average"] == pytest.approx(sum(valid) / len(valid))
