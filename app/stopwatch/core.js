/* Stopwatch logic, kept apart from the page so it can be tested with Node (tests/test_stopwatch.py).
 * All times are browser times in milliseconds. A run keeps the time stamp of Start and of every Lap ("marks"), so a
 * cycle is the difference between two stamps: nothing is counted by a timer or by the server. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.StopwatchCore = factory();
})(this, function () {
  "use strict";
  const Z = 1.96, ACCURACY = 0.05, MIN_CYCLES = 10;

  const empty = () => ({ run: null, pending: [] });

  function start(state, now, study, element) {
    if (state.run || !element) return state;
    return { ...state, run: { id: study + ":" + element + ":" + Math.round(now), study, element, marks: [now], reasons: [] } };
  }
  function lap(state, now) {
    const r = state.run;
    if (!r || now <= r.marks[r.marks.length - 1]) return state;
    return { ...state, run: { ...r, marks: [...r.marks, now], reasons: [...r.reasons, ""] } };
  }
  /* Removes the last lap only. The current cycle then runs on from the lap before it. */
  function undo(state) {
    const r = state.run;
    if (!r || !r.reasons.length) return state;
    return { ...state, run: { ...r, marks: r.marks.slice(0, -1), reasons: r.reasons.slice(0, -1) } };
  }
  function flag(state, i, reason) {
    const r = state.run;
    if (!r || i < 0 || i >= r.reasons.length) return state;
    return { ...state, run: { ...r, reasons: r.reasons.map((x, k) => (k === i ? reason : x)) } };
  }
  function laps(run) {
    if (!run) return [];
    return run.reasons.map((reason, i) => ({
      seconds: Math.round(run.marks[i + 1] - run.marks[i]) / 1000,
      reason,
      recorded_at: new Date(run.marks[i + 1]).toISOString(),
    }));
  }
  /* The unfinished cycle is dropped. The laps wait in "pending" until the app says they are saved. */
  function stop(state) {
    const r = state.run;
    if (!r) return state;
    const done = laps(r);
    const pending = done.length
      ? [...state.pending, { run_id: r.id, study: r.study, element: r.element, laps: done }] : state.pending;
    return { run: null, pending };
  }
  function acknowledge(state, saved) {
    const pending = state.pending.filter((p) => !saved.includes(p.run_id));
    return pending.length === state.pending.length ? state : { ...state, pending };
  }
  function discard(state, runId) {
    return { ...state, pending: state.pending.filter((p) => p.run_id !== runId) };
  }
  /* saved: {valid: [seconds], abnormal: n} already on the study; now: laps not saved yet. */
  function stats(saved, now) {
    const valid = [...saved.valid, ...now.filter((l) => !l.reason).map((l) => l.seconds)];
    const timed = saved.valid.length + saved.abnormal + now.length;
    const n = valid.length;
    const mean = n ? valid.reduce((a, b) => a + b, 0) / n : 0;
    let needed = MIN_CYCLES;
    if (n >= 2 && mean > 0) {
      const varc = valid.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1);
      const raw = (Z * Math.sqrt(varc) / (ACCURACY * mean)) ** 2;
      needed = Math.max(1, Math.ceil(Number(raw.toFixed(9))));
    }
    return { timed, valid: n, average: mean, needed, more: Math.max(needed - n, MIN_CYCLES - timed, 0) };
  }
  return { empty, start, lap, undo, flag, laps, stop, acknowledge, discard, stats };
});
