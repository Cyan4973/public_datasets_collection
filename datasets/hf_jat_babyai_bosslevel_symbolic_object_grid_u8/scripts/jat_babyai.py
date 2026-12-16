"""JAT BabyAI BossLevel: per-episode MiniGrid object-type grids (uint8), pure stdlib.

Source rows (one parquet row = one episode) carry `discrete_observations`, an
optional list<optional list<optional int64>> where every step is
    [agent_direction, image.flatten()]            (148 values)
with image = the MiniGrid 7x7x3 egocentric symbolic encoding indexed [x][y][channel]
(channel 0 OBJECT_TO_IDX, 1 COLOR_TO_IDX, 2 STATE_TO_IDX), i.e. JAT's generator
`np.append(observation["direction"], observation["image"].flatten())`.

The emitted primary series is the object channel only: step positions 1, 4, ..., 145
(49 cells, cell j = x*7 + y), T steps x 49 uint8 per episode, one file per episode.

Subcommands:
  validate-shard PATH NAME   structural check used by download.sh
  build / verify             see build.sh / verify.sh
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "hf_jat_babyai_bosslevel_symbolic_object_grid_u8"
SERIES_ID = "babyai_bosslevel_object_idx_u8"
LEAF = "discrete_observations.list.item.list.item"
LEAF_MAX_DEF, LEAF_MAX_REP = 5, 2
STEP = 148  # direction + 7*7*3
CELLS = 49
MAX_DIR, MAX_OBJ, MAX_COLOR, MAX_STATE = 3, 10, 5, 2
EXPECTED_LEAVES = ["text_observations.list.item", LEAF, "discrete_actions.list.item", "rewards.list.item"]
OBJECT_NAMES = {0: "unseen", 1: "empty", 2: "wall", 3: "floor", 4: "door", 5: "key", 6: "ball", 7: "box", 8: "goal", 9: "lava", 10: "agent"}

T_LE1 = bytes(1 if x <= 1 else 0 for x in range(256))  # object is unseen/empty
T_NZ = bytes(1 if x else 0 for x in range(256))
T_WALL = bytes(1 if x == 2 else 0 for x in range(256))
T_NOT5 = bytes(0 if x == 5 else 1 for x in range(256))


class LayoutError(ValueError):
    pass


def load_resources(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            name, url_path, size, sha, rows, leaf_values = line.rstrip("\n").split("\t")
            out.append({"name": name, "url_path": url_path, "size": int(size), "sha256": sha, "rows": int(rows), "leaf_values": int(leaf_values)})
    return out


def shard_tag(name):
    return name.split("-of-")[0]  # e.g. train-00000


def open_shard(fh, size, res):
    fh.seek(max(0, size - (1 << 20)))
    tail = fh.read()
    fh.seek(0)
    if fh.read(4) != minipq.MAGIC:
        raise LayoutError(f"{res['name']}: missing leading PAR1 magic")
    meta, _ = minipq.read_footer(tail, size)
    leaves = minipq.schema_leaf_levels(meta)
    if [l["path"] for l in leaves] != EXPECTED_LEAVES:
        raise LayoutError(f"{res['name']}: unexpected leaves {[l['path'] for l in leaves]}")
    leaf = leaves[1]
    if (leaf["type"], leaf["max_def"], leaf["max_rep"]) != (2, LEAF_MAX_DEF, LEAF_MAX_REP):
        raise LayoutError(f"{res['name']}: discrete_observations leaf is not optional list<optional list<optional int64>>: {leaf}")
    rgs = minipq.row_group_columns(meta)
    rows = sum(n for n, _ in rgs)
    nv = sum(c[LEAF]["num_values"] for _, c in rgs)
    if meta[3] != res["rows"] or rows != res["rows"] or nv != res["leaf_values"]:
        raise LayoutError(f"{res['name']}: rows {meta[3]}/{rows} leaf values {nv} != pinned {res['rows']}/{res['leaf_values']}")
    return rgs


def decode_row_group(fh, col, nrows, stats=None):
    """Decode one row group's discrete_observations chunk and enforce the layout.

    Returns (values, step_starts) where values is the contiguous 148-per-step value
    stream (uint8) and step_starts[k] is 0 when step k starts a new episode, else 1.
    """
    rep, dfl, vals = minipq.read_u8_leaf_chunk(fh, col, LEAF_MAX_DEF, LEAF_MAX_REP, stats)
    n = len(rep)
    if len(dfl) != n or n != col["num_values"]:
        raise LayoutError("level stream length mismatch")
    if dfl.count(LEAF_MAX_DEF) != n or len(vals) != n:
        raise LayoutError("null episode / null or empty step / null element present (fatal by policy)")
    if n % STEP:
        raise LayoutError(f"value count {n} is not a multiple of {STEP}")
    steps = n // STEP
    starts = bytes(rep[0::STEP])
    inner = bytearray(rep)
    inner[0::STEP] = b"\x02" * steps
    if inner.count(2) != n:
        raise LayoutError(f"a step does not hold exactly {STEP} values (repetition levels)")
    if starts.translate(None, b"\x00\x01") or not starts or starts[0] != 0:
        raise LayoutError("bad step-start repetition levels")
    if starts.count(0) != nrows:
        raise LayoutError(f"episode count {starts.count(0)} != row group rows {nrows}")
    check_channels(vals)
    return vals, starts


def check_channels(vals):
    """Value ranges of all four fields plus MiniGrid encoding invariants (layout proof)."""
    if max(vals[0::STEP]) > MAX_DIR:
        raise LayoutError("direction outside 0..3")
    for j in range(CELLS):
        o = bytes(vals[1 + 3 * j :: STEP])
        c = bytes(vals[2 + 3 * j :: STEP])
        s = bytes(vals[3 + 3 * j :: STEP])
        if max(o) > MAX_OBJ or max(c) > MAX_COLOR or max(s) > MAX_STATE:
            raise LayoutError(f"cell {j}: object/color/state outside 0..10 / 0..5 / 0..2")
        le1 = int.from_bytes(o.translate(T_LE1), "little")
        if le1 & int.from_bytes(c.translate(T_NZ), "little") or le1 & int.from_bytes(s.translate(T_NZ), "little"):
            raise LayoutError(f"cell {j}: unseen/empty cell with non-zero color or state")
        wall = int.from_bytes(o.translate(T_WALL), "little")
        if wall & int.from_bytes(c.translate(T_NOT5), "little"):
            raise LayoutError(f"cell {j}: wall that is not grey")


def object_grid_lanes(vals):
    """Build path: T x 49 object codes via 49 strided lane copies."""
    steps = len(vals) // STEP
    out = bytearray(steps * CELLS)
    for j in range(CELLS):
        out[j::CELLS] = vals[1 + 3 * j :: STEP]
    return out


def object_grid_steps(vals, s0, s1):
    """Verify path: per-step strided slices (independent of object_grid_lanes)."""
    return b"".join(vals[s * STEP + 1 : s * STEP + STEP : 3] for s in range(s0, s1))


def episode_bounds(starts):
    b = []
    k = starts.find(0)
    while k != -1:
        b.append(k)
        k = starts.find(0, k + 1)
    b.append(len(starts))
    return list(zip(b, b[1:]))


def iter_episodes(downloads, resources, mode, stats):
    """Yield (res, row_in_shard, row_group, steps, payload bytes) in shard/row order."""
    for res in resources:
        path = os.path.join(downloads, res["name"])
        size = os.path.getsize(path)
        if size != res["size"]:
            raise LayoutError(f"{res['name']}: size {size} != pinned {res['size']}")
        sh = stats.setdefault("shards", {}).setdefault(res["name"], {"episodes": 0, "steps": 0})
        with open(path, "rb") as fh:
            rgs = open_shard(fh, size, res)
            row = 0
            for gi, (nrows, cols) in enumerate(rgs):
                vals, starts = decode_row_group(fh, cols[LEAF], nrows, stats.setdefault("pages", {}))
                lanes = object_grid_lanes(vals) if mode == "build" else None
                for s0, s1 in episode_bounds(starts):
                    if mode == "build":
                        payload = bytes(lanes[s0 * CELLS : s1 * CELLS])
                    else:
                        payload = object_grid_steps(vals, s0, s1)
                    yield res, row, gi, s1 - s0, payload
                    row += 1
                sh["episodes"] += nrows
                sh["steps"] += len(starts)
            if row != res["rows"]:
                raise LayoutError(f"{res['name']}: {row} episodes != pinned {res['rows']}")


def sample_rel(res, row):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{shard_tag(res['name'])}/ep_{row:05d}.bin"


def index_row(res, row, gi, steps, payload, rel):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel,
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": len(payload),
        "value_count": len(payload),
        "source_file": res["url_path"],
        "row_in_shard": row,
        "row_group": gi,
        "steps": steps,
        "cells_per_step": CELLS,
        "min": min(payload),
        "max": max(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def mode_share(payload):
    return max(payload.count(bytes((v,))) for v in set(payload)) / len(payload)


def manifest_series(manifest_path):
    with open(manifest_path, "rb") as fh:
        man = tomllib.load(fh)
    for s in man["series"]:
        if s["id"] == SERIES_ID:
            return man, s
    raise SystemExit(f"manifest has no series {SERIES_ID}")


def cmd_validate_shard(args):
    res = {"name": args.name}
    for r in load_resources(args.resources):
        if r["name"] == args.name:
            res = r
    if "rows" not in res:
        raise SystemExit(f"{args.name} is not a pinned resource")
    with open(args.path, "rb") as fh:
        rgs = open_shard(fh, os.path.getsize(args.path), res)
    print(f"parquet_validation=ok {args.name} rows={res['rows']} row_groups={len(rgs)} leaf_values={res['leaf_values']}")


def cmd_build(args):
    resources = load_resources(args.resources)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID}
    hist = [0] * 256
    lengths = []
    total = 0
    n = 0
    tmp_index = args.index + ".tmp"
    with open(tmp_index, "w", encoding="utf-8") as idx:
        for res, row, gi, steps, payload in iter_episodes(args.downloads, resources, "build", stats):
            rel = sample_rel(res, row)
            dest = os.path.join(args.data_root, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(payload)
            idx.write(json.dumps(index_row(res, row, gi, steps, payload, rel), sort_keys=True) + "\n")
            for v in set(payload):
                hist[v] += payload.count(bytes((v,)))
            lengths.append(steps)
            total += len(payload)
            n += 1
    os.replace(tmp_index, args.index)
    lengths.sort()
    stats.update(
        {
            "samples": n,
            "total_bytes": total,
            "steps_min": lengths[0],
            "steps_median": lengths[len(lengths) // 2],
            "steps_max": lengths[-1],
            "samples_under_1000_values": sum(1 for l in lengths if l * CELLS < 1000),
            "object_histogram": {OBJECT_NAMES[v]: hist[v] for v in range(256) if hist[v]},
            "object_share": {OBJECT_NAMES[v]: round(hist[v] / total, 4) for v in range(256) if hist[v]},
        }
    )
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({k: stats[k] for k in ("samples", "total_bytes", "steps_min", "steps_median", "steps_max", "object_share")}))
    _, ser = manifest_series(args.manifest)
    if ser["sample_count"] != n or ser["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != realized {n}/{total}")
    print(f"build ok samples={n} bytes={total}")


def cmd_verify(args):
    resources = load_resources(args.resources)
    rows = {}
    with open(args.index, encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if r["sample_path"] in rows:
                raise SystemExit(f"duplicate index row {r['sample_path']}")
            rows[r["sample_path"]] = r
    stats = {}
    n = total = 0
    hist = [0] * 256
    worst_share = 0.0
    for res, row, gi, steps, payload in iter_episodes(args.downloads, resources, "verify", stats):
        rel = sample_rel(res, row)
        r = rows.pop(rel, None)
        if r is None:
            raise SystemExit(f"missing index row for {rel}")
        exp = index_row(res, row, gi, steps, payload, rel)
        if r != exp:
            raise SystemExit(f"index row mismatch for {rel}: {r} != {exp}")
        if len(payload) != steps * CELLS or not payload:
            raise SystemExit(f"{rel}: size {len(payload)} != {steps} x {CELLS}")
        path = os.path.join(args.data_root, rel)
        with open(path, "rb") as fh:
            disk = fh.read()
        if disk != payload:
            raise SystemExit(f"{rel}: bytes differ from re-derived episode")
        if payload.translate(None, bytes(range(MAX_OBJ + 1))):
            raise SystemExit(f"{rel}: object code outside 0..10")
        if min(payload) == max(payload):
            raise SystemExit(f"{rel}: constant sample")
        worst_share = max(worst_share, mode_share(payload))
        for v in set(payload):
            hist[v] += payload.count(bytes((v,)))
        n += 1
        total += len(payload)
    if rows:
        raise SystemExit(f"{len(rows)} stale index rows, e.g. {next(iter(rows))}")
    series_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sum(len(f) for _, _, f in os.walk(series_dir))
    if on_disk != n:
        raise SystemExit(f"{on_disk} files on disk != {n} samples")
    man, ser = manifest_series(args.manifest)
    if ser["sample_count"] != n or ser["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != realized {n}/{total}")
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"], ser["role"]) != ("uint", 8, "little", "primary"):
        raise SystemExit("manifest series typing mismatch")
    distinct = sum(1 for v in hist if v)
    top = max(hist) / total
    if distinct < 4 or top >= 0.8:
        raise SystemExit(f"degenerate series: {distinct} distinct codes, top share {top:.3f}")
    print(f"verify ok samples={n} bytes={total} distinct_codes={distinct} top_share={top:.4f} worst_sample_mode_share={worst_share:.4f}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-shard")
    v.add_argument("path")
    v.add_argument("name")
    v.add_argument("--resources", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"validate-shard": cmd_validate_shard, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
