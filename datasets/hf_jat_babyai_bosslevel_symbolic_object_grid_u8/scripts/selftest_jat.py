"""Synthetic self-test of the JAT BabyAI episode extraction (no network, no data files).

Builds nested list<list<int64>> parquet chunks shaped like JAT's discrete_observations
(148 values per step: direction + 7x7x3 [object, color, state]), decodes them with the
recipe code and compares both object-grid extraction paths with a naive reference.
Malformed layouts (a 147-value step, a null step, inconsistent channels) must be rejected.
"""

from __future__ import annotations

import io
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jat_babyai  # noqa: E402
import minipq  # noqa: E402
import selftest_minipq as stm  # noqa: E402

LEAF = "obs.list.item.list.item"


def random_step(rng):
    step = [rng.randrange(4)]
    for _ in range(49):
        o = rng.choice((0, 0, 1, 1, 1, 2, 2, 4, 5, 6, 7))
        if o <= 1:
            c, s = 0, 0
        elif o == 2:
            c, s = 5, 0
        elif o == 4:
            c, s = rng.randrange(6), rng.randrange(3)
        else:
            c, s = rng.randrange(6), 0
        step += [o, c, s]
    return step


def decode(rows, rng, kinds):
    blob, _ = stm.build_nested_parquet(rows, rng, 1, kinds)
    meta, _ = minipq.read_footer(blob[-65536:], len(blob))
    (nrows, cols), = minipq.row_group_columns(meta)
    return jat_babyai.decode_row_group(io.BytesIO(blob), cols[LEAF], nrows)


def test_extraction():
    rng = random.Random(7)
    for trial in range(8):
        rows = [[random_step(rng) for _ in range(rng.choice((1, 2, 5, 30)))] for _ in range(rng.randint(1, 12))]
        vals, starts = decode(rows, rng, (("dict",), ("dict", "plain", "v2"))[trial % 2])
        lanes = jat_babyai.object_grid_lanes(vals)
        bounds = jat_babyai.episode_bounds(starts)
        assert len(bounds) == len(rows)
        for (s0, s1), row in zip(bounds, rows):
            expect = bytes(v for step in row for v in step[1:148:3])
            assert len(expect) == len(row) * 49
            assert bytes(lanes[s0 * 49 : s1 * 49]) == expect
            assert jat_babyai.object_grid_steps(vals, s0, s1) == expect
    print("jat extraction ok")


def must_fail(rows, rng, what):
    try:
        decode(rows, rng, ("dict",))
    except (jat_babyai.LayoutError, minipq.ParquetError):
        return
    raise AssertionError(f"accepted malformed input: {what}")


def test_rejects():
    rng = random.Random(8)
    good = [[random_step(rng) for _ in range(3)] for _ in range(3)]
    short = [list(ep) for ep in good]
    short[1] = [s[:] for s in short[1]]
    short[1][2] = short[1][2][:147]
    must_fail(short, rng, "147-value step")
    nulled = [list(ep) for ep in good]
    nulled[2] = [good[2][0], None]
    must_fail(nulled, rng, "null step")
    bad_color = [[s[:] for s in ep] for ep in good]
    step = bad_color[0][0]
    k = next(i for i in range(49) if step[1 + 3 * i] <= 1)
    step[2 + 3 * k] = 3
    must_fail(bad_color, rng, "coloured empty cell")
    bad_dir = [[s[:] for s in ep] for ep in good]
    bad_dir[1][1][0] = 4
    must_fail(bad_dir, rng, "direction 4")
    print("jat rejects ok")


if __name__ == "__main__":
    test_extraction()
    test_rejects()
    print("selftest_jat ok")
