"""Forward test: do the options walls (call wall, put wall) hold better than ordinary nearby prices?

There is no free history of options open interest, so the walls can't be backtested. Instead every NY call
already stores the levels known at call time, and when the session is graded this checks, by a rule fixed
on 2026-11-29 before any results were seen:

  touch:  during the session (08:00-17:00 ET), price came within 0.05% of the level
  held:   after touching, the session closed back on the starting side of the level
          (below a level that was above the open; above one that was below it)
  decoys: the same test on levels half an expected-range away from each wall (one nearer the open, one
          further), skipping any that land on the other side of the open. If walls matter, they should hold
          more often than decoys at similar distances.

Results go in each NY call's payload ('level_test') and are summed up by store.research_status().
"""
from __future__ import annotations

TOUCH = 0.0005          # within 0.05% of price (about 2 points at 3,700)
WALLS = ("call_wall", "put_wall")
RULE = "touch: within 0.05% during 08:00-17:00 ET; held: session closed on the starting side; decoys: wall ± half the expected range"


def test_level(high: float, low: float, close: float, ref: float, level: float) -> dict:
    above = level > ref
    tol = ref * TOUCH
    touched = high >= level - tol if above else low <= level + tol
    out = {"level": round(level, 1), "side": "above" if above else "below", "touched": bool(touched)}
    if touched:
        out["held"] = bool(close < level if above else close > level)
    return out


def evaluate(bars, ref: float, levels: dict, half: float | None) -> dict | None:
    """bars: the session's 15-minute bars (High/Low/Close). ref: price at the session start."""
    if bars is None or len(bars) == 0 or not ref:
        return None
    high, low, close = float(bars["High"].max()), float(bars["Low"].min()), float(bars["Close"].iloc[-1])
    walls, decoys = [], []
    for name in WALLS:
        lvl = levels.get(name)
        if not lvl or abs(lvl - ref) < ref * TOUCH:          # a wall sitting at the open can't be tested
            continue
        walls.append(dict(test_level(high, low, close, ref, lvl), name=name))
        if half:
            for shift in (+0.5 * half, -0.5 * half):
                d = lvl + shift
                if (d > ref) == (lvl > ref) and abs(d - ref) >= ref * TOUCH:   # same side of the open
                    decoys.append(dict(test_level(high, low, close, ref, d), name=f"{name} decoy"))
    return {"walls": walls, "decoys": decoys, "rule": RULE}


def summarise(results: list[dict]) -> dict:
    """Hold rates of touched walls vs touched decoys over many sessions."""
    def rate(items):
        t = [x for x in items if x.get("touched")]
        h = sum(bool(x.get("held")) for x in t)
        return {"touched": len(t), "held": h, "hold_rate": round(h / len(t), 3) if t else None, "tested": len(items)}
    walls = [w for r in results for w in r.get("walls", [])]
    decoys = [d for r in results for d in r.get("decoys", [])]
    return {"walls": rate(walls), "decoys": rate(decoys), "sessions": len(results)}
