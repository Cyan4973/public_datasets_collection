"""Build / verify ALOHA (static + mobile) arm joint-position episodes.

Source: 20 real-robot LeRobot v3.0 datasets `lerobot/aloha_static_*` and
`lerobot/aloha_mobile_*` on Hugging Face (pinned commits, see repos.tsv /
parts.tsv). Each data parquet row is one 50 Hz frame; column
`observation.state` is a LIST<FLOAT> of 14 values in the ALOHA motor order
  0 left_waist  1 left_shoulder  2 left_elbow  3 left_forearm_roll
  4 left_wrist_angle  5 left_wrist_rotate  6 left_gripper
  7 right_waist ... 12 right_wrist_rotate  13 right_gripper
The 12 arm joints are ROBOTIS Dynamixel 12-bit absolute-encoder angles (rad);
every value equals float32(k * float32(2*pi/4096)) for an integer tick k
(single float32 product). The two gripper channels (6, 13) are normalized
gripper openings, off that lattice, and are excluded.

One sample = one teleoperation episode (rows whose `episode_index` equals k),
written joint-major: the 12 arm-joint trajectories of that episode one after
another (left_waist frames 0..n-1, then left_shoulder frames 0..n-1, ...),
as little-endian float32 whose bytes are the parquet FLOAT values unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
from array import array
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "hf_lerobot_aloha_dynamixel_joint_position_f32"
SERIES_ID = "aloha_arm_joint_position_f32"
STATE_COL = "observation.state.list.element"
DOF = 14
ROW_BYTES = DOF * 4
ARM_COLS = [0, 1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12]
GRIPPER_COLS = [6, 13]
NJ = len(ARM_COLS)
FPS = 50.0
MOTORS = [
    "left_waist", "left_shoulder", "left_elbow", "left_forearm_roll", "left_wrist_angle",
    "left_wrist_rotate", "left_gripper",
    "right_waist", "right_shoulder", "right_elbow", "right_forearm_roll", "right_wrist_angle",
    "right_wrist_rotate", "right_gripper",
]
GENERIC_MOTORS = [f"motor_{i}" for i in range(DOF)]
ROBOT_TYPES = {"aloha", "unknown"}
TICK32 = struct.unpack("<f", struct.pack("<f", 2 * math.pi / 4096))[0]  # float32(2*pi/4096)

# Shared build/verify exclusion policy (per episode, on the 12-joint payload).
MIN_VALUES = 1000              # fewer arm values than the repository median floor
MIN_LATTICE_FRACTION = 0.999   # share of values equal to f32(k * f32(2*pi/4096))
MAX_MODAL_FRACTION = 0.80      # one exact value covering >= 80% = fill-like standstill
MIN_DISTINCT = 100             # fewer distinct values = structurally degenerate
GRIPPER_MAX_LATTICE = 0.50     # per repository: gripper columns must be OFF the lattice (column-order check)

BASE_LEAVES = {
    "observation.state.list.element": (4, 3, 1),
    "action.list.element": (4, 3, 1),
    "episode_index": (2, 1, 0),
    "frame_index": (2, 1, 0),
    "timestamp": (4, 1, 0),
    "next.done": (0, 1, 0),
    "index": (2, 1, 0),
    "task_index": (2, 1, 0),
}
EFFORT_LEAF = ("observation.effort.list.element", (4, 3, 1))
EPISODE_COLS = ["episode_index", "length", "dataset_from_index", "dataset_to_index",
                "data/chunk_index", "data/file_index"]

if sys.byteorder != "little":
    raise SystemExit("this script requires a little-endian host")


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def on_lattice(x):
    """True iff x == float32(k * float32(2*pi/4096)) for the integer k nearest x / tick.

    k * TICK32 is exact in float64 (|k| < 2^12, 24-bit significand), so f32()
    applies the single float32 rounding of the source's float32 product.
    """
    k = round(x / TICK32)
    return f32(k * TICK32) == x


# ------------------------------------------------------------------ tables --


def read_tsv(path):
    rows = []
    header = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            if line.startswith("#"):
                header = line[1:].strip().split("\t")
                continue
            rows.append(dict(zip(header, line.split("\t"))))
    return rows


def load_tables(recipe_dir):
    repos = read_tsv(os.path.join(recipe_dir, "repos.tsv"))
    parts = read_tsv(os.path.join(recipe_dir, "parts.tsv"))
    for r in repos:
        r["total_episodes"] = int(r["total_episodes"])
        r["total_frames"] = int(r["total_frames"])
        r["parts"] = [p for p in parts if p["task"] == r["task"]]
        for p in r["parts"]:
            p["size_bytes"] = int(p["size_bytes"])
            p["num_rows"] = int(p["num_rows"])
        if len(r["parts"]) != 1:
            raise SystemExit(f"{r['task']}: expected exactly one data parquet")
        if r["parts"][0]["num_rows"] != r["total_frames"]:
            raise SystemExit(f"{r['task']}: pinned part rows differ from total_frames")
    if {p["task"] for p in parts} != {r["task"] for r in repos}:
        raise SystemExit("parts.tsv and repos.tsv disagree on tasks")
    return repos


def check_info(downloads, repo):
    """Homogeneity gate on the pinned meta/info.json of one repository."""
    path = os.path.join(downloads, repo["task"], "meta", "info.json")
    raw = open(path, "rb").read()
    if hashlib.sha256(raw).hexdigest() != repo["info_sha256"]:
        raise SystemExit(f"{path}: sha256 differs from the pinned value")
    info = json.loads(raw)
    feats = info["features"]
    st = feats["observation.state"]
    names = (st.get("names") or {}).get("motors")
    problems = []
    if info.get("codebase_version") != "v3.0":
        problems.append(f"codebase_version {info.get('codebase_version')}")
    if info.get("robot_type") not in ROBOT_TYPES:
        problems.append(f"robot_type {info.get('robot_type')}")
    if float(info.get("fps", 0)) != FPS or float(st.get("fps", 0)) != FPS:
        problems.append(f"fps {info.get('fps')}")
    if st.get("dtype") != "float32" or st.get("shape") != [DOF] or names not in (MOTORS, GENERIC_MOTORS):
        problems.append("observation.state dtype/shape/motor names")
    if ("observation.effort" in feats) != (repo["has_effort"] == "yes"):
        problems.append("observation.effort presence")
    if info.get("total_episodes") != repo["total_episodes"] or info.get("total_frames") != repo["total_frames"]:
        problems.append("total_episodes/total_frames")
    if problems:
        raise SystemExit(f"{repo['task']}: info.json fails the homogeneity gate: {problems}")
    return info


# ----------------------------------------------------------------- decoding --


def open_parquet(path, pinned_size):
    size = os.path.getsize(path)
    if size != pinned_size:
        raise SystemExit(f"{path}: size {size} != pinned {pinned_size}")
    fh = open(path, "rb")
    fh.seek(size - 8)
    tail8 = fh.read(8)
    if tail8[4:] != minipq.MAGIC:
        raise SystemExit(f"{path}: missing trailing PAR1 magic")
    meta_len = struct.unpack("<I", tail8[:4])[0]
    fh.seek(size - 8 - meta_len)
    meta, _ = minipq.read_footer(fh.read(meta_len + 8), size)
    return fh, meta


def decode_int64(fh, col, leaf, n, label):
    reps, defs, vals = minipq.read_fixed_column(fh, col, leaf)
    if len(defs) != n or defs.count(leaf["max_def"]) != n or any(reps):
        raise SystemExit(f"{label}: {col['path']} has nulls or a wrong value count")
    out = array("q")
    out.frombytes(vals)
    return out


def load_episode_table(downloads, repo):
    """meta/episodes parquet -> {episode_index: (length, from, to)}; pinned sha256."""
    path = os.path.join(downloads, repo["task"], "meta", "episodes", "chunk-000", "file-000.parquet")
    with open(path, "rb") as fh:
        if hashlib.sha256(fh.read()).hexdigest() != repo["episodes_sha256"]:
            raise SystemExit(f"{path}: sha256 differs from the pinned value")
    fh, meta = open_parquet(path, int(repo["episodes_bytes"]))
    with fh:
        leaves = minipq.schema_leaves(meta)
        rgs = minipq.row_groups(meta)
        cols = {c: array("q") for c in EPISODE_COLS}
        for rg in rgs:
            for c in EPISODE_COLS:
                if c not in leaves or (leaves[c]["type"], leaves[c]["max_rep"]) != (2, 0):
                    raise SystemExit(f"{path}: episodes column {c} missing or not INT64")
                cols[c].extend(decode_int64(fh, rg["columns"][c], leaves[c], rg["num_rows"], path))
    if meta[3] != repo["total_episodes"]:
        raise SystemExit(f"{path}: {meta[3]} episode rows != total_episodes {repo['total_episodes']}")
    table = {}
    for i in range(meta[3]):
        if cols["data/chunk_index"][i] != 0 or cols["data/file_index"][i] != 0:
            raise SystemExit(f"{path}: episode {cols['episode_index'][i]} points outside data/chunk-000/file-000")
        table[cols["episode_index"][i]] = (cols["length"][i], cols["dataset_from_index"][i],
                                           cols["dataset_to_index"][i])
    return table


def iter_episodes(downloads, repo, stats):
    """Yield (episode_index, frames, rows_payload, global_from) for one repository.

    Boundaries come from the `episode_index` column (contiguous runs), and are
    cross-checked against meta/episodes (length, dataset_from/to_index) and the
    `frame_index` (0..n-1) and global `index` (contiguous) columns. Fatal on
    any structural surprise.
    """
    task = repo["task"]
    ep_table = load_episode_table(downloads, repo)
    part = repo["parts"][0]
    label = f"{task}/{part['path']}"
    path = os.path.join(downloads, task, part["path"])
    fh, meta = open_parquet(path, part["size_bytes"])
    seen = set()
    global_row = 0
    with fh:
        leaves = minipq.schema_leaves(meta)
        got = {k: (v["type"], v["max_def"], v["max_rep"]) for k, v in leaves.items()}
        want = dict(BASE_LEAVES)
        if repo["has_effort"] == "yes":
            want[EFFORT_LEAF[0]] = EFFORT_LEAF[1]
        if got != want:
            raise SystemExit(f"{label}: unexpected parquet schema {got}")
        if meta[3] != part["num_rows"]:
            raise SystemExit(f"{label}: footer rows {meta[3]} != pinned {part['num_rows']}")
        for rg in minipq.row_groups(meta):
            n = rg["num_rows"]
            cols = rg["columns"]
            pstats = stats.setdefault("state_pages", {})
            reps, defs, vals = minipq.read_fixed_column(fh, cols[STATE_COL], leaves[STATE_COL], pstats)
            if bytes(reps) != (b"\x00" + b"\x01" * (DOF - 1)) * n:
                raise SystemExit(f"{label}: observation.state rows are not all {DOF} elements long")
            if defs.count(3) != n * DOF or len(vals) != n * ROW_BYTES:
                raise SystemExit(f"{label}: null observation.state list or element")
            del reps, defs
            ep = decode_int64(fh, cols["episode_index"], leaves["episode_index"], n, label)
            fi = decode_int64(fh, cols["frame_index"], leaves["frame_index"], n, label)
            ix = decode_int64(fh, cols["index"], leaves["index"], n, label)
            if ix != array("q", range(global_row, global_row + n)):
                raise SystemExit(f"{label}: global `index` column is not contiguous from {global_row}")
            s = 0
            while s < n:
                e = s + 1
                k = ep[s]
                while e < n and ep[e] == k:
                    e += 1
                if k in seen:
                    raise SystemExit(f"{label}: episode {k} is not contiguous (or spans row groups)")
                seen.add(k)
                if fi[s:e] != array("q", range(0, e - s)):
                    raise SystemExit(f"{label}: episode {k} frame_index is not 0..n-1")
                g0 = global_row + s
                if ep_table.get(k) != (e - s, g0, g0 + e - s):
                    raise SystemExit(f"{label}: episode {k} boundaries (len {e - s}, rows {g0}..{g0 + e - s}) "
                                     f"disagree with meta/episodes {ep_table.get(k)}")
                yield k, e - s, vals[s * ROW_BYTES : e * ROW_BYTES], g0
                s = e
            global_row += n
            del vals
    if seen != set(range(repo["total_episodes"])) or global_row != repo["total_frames"]:
        raise SystemExit(f"{task}: decoded {len(seen)} episodes / {global_row} frames, "
                         f"info.json says {repo['total_episodes']} / {repo['total_frames']}")


def joint_major(rows):
    """[frames, 14] row-major float32 -> 12 arm-joint runs, joint-major (bytes unchanged)."""
    out = array("f")
    for j in ARM_COLS:
        out.extend(rows[j::DOF])
    return out


def episode_stats(arm):
    vals = arm.tolist()
    lat = sum(1 for x in vals if on_lattice(x))
    c = Counter(arm.tobytes()[i : i + 4] for i in range(0, len(arm) * 4, 4))
    return {
        "lattice_fraction": lat / len(vals),
        "modal_fraction": c.most_common(1)[0][1] / len(vals),
        "distinct_values": len(c),
    }


def drop_reason(arm, est):
    if len(arm) < MIN_VALUES:
        return "fewer_than_min_values"
    if est["lattice_fraction"] < MIN_LATTICE_FRACTION:
        return "off_tick_lattice"
    if est["modal_fraction"] >= MAX_MODAL_FRACTION:
        return "fill_like_modal_fraction"
    if est["distinct_values"] < MIN_DISTINCT:
        return "fewer_than_min_distinct"
    return None


def iter_kept(args, stats, joint_acc=None):
    """Yield kept episodes in canonical order (repos.tsv order, then episode index).

    Shared policy: non-finite values are fatal; drop_reason() exclusions; an
    episode whose 12-joint payload is byte-identical to an earlier kept episode
    (any repository) is dropped as a duplicate. Every exclusion is logged in
    stats["dropped"].
    """
    repos = load_tables(args.recipe_dir)
    seen = {}
    stats.setdefault("dropped", [])
    stats.setdefault("per_task", {})
    for repo in repos:
        check_info(args.downloads, repo)
        task = repo["task"]
        pt = stats["per_task"].setdefault(task, {
            "setup": repo["setup"], "license": repo["license"], "episodes_decoded": 0, "frames_decoded": 0,
            "episodes_kept": 0, "frames_kept": 0, "gripper_on_lattice": 0, "gripper_values": 0,
            "arm_zero_delta": 0, "arm_pairs": 0})
        acc = None
        if joint_acc is not None:
            acc = joint_acc.setdefault(task, {"min": [math.inf] * DOF, "max": [-math.inf] * DOF,
                                              "sum": [0.0] * DOF, "count": 0})
        for k, frames, rows_bytes, g0 in iter_episodes(args.downloads, repo, stats):
            pt["episodes_decoded"] += 1
            pt["frames_decoded"] += frames
            rows = array("f")
            rows.frombytes(rows_bytes)
            if not all(math.isfinite(x) for x in rows):
                raise SystemExit(f"{task} episode {k}: non-finite observation.state values")
            for j in GRIPPER_COLS:
                g = rows[j::DOF]
                pt["gripper_values"] += len(g)
                pt["gripper_on_lattice"] += sum(1 for x in g if on_lattice(x))
            if acc is not None:
                acc["count"] += frames
                for j in range(DOF):
                    colv = rows[j::DOF]
                    acc["min"][j] = min(acc["min"][j], min(colv))
                    acc["max"][j] = max(acc["max"][j], max(colv))
                    acc["sum"][j] += math.fsum(colv)
            arm = joint_major(rows)
            payload = arm.tobytes()
            est = episode_stats(arm)
            reason = drop_reason(arm, est)
            digest = hashlib.sha256(payload).hexdigest()
            if reason is None and digest in seen:
                reason = "byte_duplicate_of_" + seen[digest]
            if reason is not None:
                stats["dropped"].append({"task": task, "episode_index": k, "frames": frames, "reason": reason,
                                         "lattice_fraction": round(est["lattice_fraction"], 6),
                                         "modal_fraction": round(est["modal_fraction"], 6)})
                continue
            seen[digest] = f"{task}/episode_{k:06d}"
            pt["episodes_kept"] += 1
            pt["frames_kept"] += frames
            u = array("I")
            u.frombytes(payload)
            for jj in range(NJ):
                run = u[jj * frames : (jj + 1) * frames]
                pt["arm_zero_delta"] += sum(1 for a, b in zip(run, run[1:]) if a == b)
                pt["arm_pairs"] += frames - 1
            lm = stats.setdefault("lattice_min", 1.0)
            stats["lattice_min"] = min(lm, est["lattice_fraction"])
            stats["modal_max"] = max(stats.get("modal_max", 0.0), est["modal_fraction"])
            yield repo, k, frames, payload, arm, digest, est
        if pt["gripper_on_lattice"] > GRIPPER_MAX_LATTICE * pt["gripper_values"]:
            raise SystemExit(f"{task}: gripper columns 6/13 are mostly ON the arm lattice; "
                             "motor order differs from the expected ALOHA layout")


def sample_rel(repo, k):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{repo['task']}/episode_{k:06d}.bin"


def index_row(repo, k, frames, payload, arm, digest, est):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(repo, k),
        "numeric_kind": "float",
        "bit_width": 32,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": len(payload),
        "value_count": len(arm),
        "shape": [NJ, frames],
        "axes": ["arm_joint", "frame_50hz"],
        "joints": [MOTORS[j] for j in ARM_COLS],
        "source_field": "observation.state[0:6,7:13]",
        "source_repo": repo["repo"],
        "source_revision": repo["revision"],
        "source_file": repo["parts"][0]["path"],
        "setup": repo["setup"],
        "task": repo["task"],
        "episode_index": k,
        "frames": frames,
        "min": min(arm),
        "max": max(arm),
        "sha256": digest,
        "tick_lattice_fraction": round(est["lattice_fraction"], 6),
        "modal_fraction": round(est["modal_fraction"], 6),
        "distinct_values": est["distinct_values"],
    }


# -------------------------------------------------------------------- build --


def clear_samples(root):
    ds_dir = os.path.join(root, "samples", DATASET_ID)
    if not os.path.isdir(ds_dir):
        return
    for dirpath, _, names in os.walk(ds_dir):
        for name in names:
            if name.endswith(".bin") or name.endswith(".tmp"):
                os.remove(os.path.join(dirpath, name))
    for dirpath, _, _ in sorted(os.walk(ds_dir), key=lambda t: -len(t[0])):
        if dirpath != ds_dir and not os.listdir(dirpath):
            os.rmdir(dirpath)


def cmd_build(args):
    root = args.data_root
    clear_samples(root)
    stats = {}
    rows = []
    for repo, k, frames, payload, arm, digest, est in iter_kept(args, stats):
        rel = sample_rel(repo, k)
        dest = os.path.join(root, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest + ".tmp", "wb") as fh:
            fh.write(payload)
        os.replace(dest + ".tmp", dest)
        rows.append(index_row(repo, k, frames, payload, arm, digest, est))
    if not rows:
        raise SystemExit("no episodes kept")
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    for task, pt in stats["per_task"].items():
        pt["arm_zero_delta_fraction"] = round(pt["arm_zero_delta"] / pt["arm_pairs"], 4) if pt["arm_pairs"] else None
        pt["gripper_lattice_fraction"] = round(pt["gripper_on_lattice"] / pt["gripper_values"], 4)
    vc = sorted(r["value_count"] for r in rows)
    by_setup = {}
    for r in rows:
        b = by_setup.setdefault(r["setup"], {"samples": 0, "frames": 0, "bytes": 0})
        b["samples"] += 1
        b["frames"] += r["frames"]
        b["bytes"] += r["sample_size_bytes"]
    stats["summary"] = {
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "value_count": sum(vc),
        "value_count_min": vc[0],
        "value_count_median": vc[len(vc) // 2],
        "value_count_max": vc[-1],
        "frames_kept": sum(r["frames"] for r in rows),
        "dropped": len(stats["dropped"]),
        "drop_reasons": dict(Counter(d["reason"].split("_of_")[0] for d in stats["dropped"])),
        "tick_lattice_fraction_min": round(stats["lattice_min"], 6),
        "modal_fraction_max": round(stats["modal_max"], 6),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "by_setup": by_setup,
        "tasks": len({r["task"] for r in rows}),
    }
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps(stats["summary"], sort_keys=True))
    print(json.dumps({"dropped": stats["dropped"], "state_pages": stats.get("state_pages")}, sort_keys=True))
    for task, p in stats["per_task"].items():
        print(task, json.dumps(p, sort_keys=True))


# ------------------------------------------------------------------- verify --


def check_upstream_stats(args, joint_acc):
    """Per-motor min/max/mean/count of ALL decoded frames vs each repo's meta/stats.json."""
    for repo in load_tables(args.recipe_dir):
        path = os.path.join(args.downloads, repo["task"], "meta", "stats.json")
        raw = open(path, "rb").read()
        if hashlib.sha256(raw).hexdigest() != repo["stats_sha256"]:
            raise SystemExit(f"{path}: sha256 differs from the pinned value")
        up = json.loads(raw)["observation.state"]
        acc = joint_acc[repo["task"]]
        if up["count"] != [acc["count"]] or acc["count"] != repo["total_frames"]:
            raise SystemExit(f"{repo['task']}: stats.json count {up['count']} != decoded {acc['count']}")
        for j in range(DOF):
            if up["min"][j] != acc["min"][j] or up["max"][j] != acc["max"][j]:
                raise SystemExit(f"{repo['task']} {MOTORS[j]}: decoded min/max {acc['min'][j]}/{acc['max'][j]}"
                                 f" != stats.json {up['min'][j]}/{up['max'][j]}")
            mean = acc["sum"][j] / acc["count"]
            if abs(mean - up["mean"][j]) > 1e-5 * max(1.0, abs(up["mean"][j])):
                raise SystemExit(f"{repo['task']} {MOTORS[j]}: decoded mean {mean} != stats.json {up['mean'][j]}")


def cmd_verify(args):
    import tomllib

    root = args.data_root
    with open(args.index, encoding="utf-8") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")
    ds_dir = os.path.join(root, "samples", DATASET_ID)
    on_disk = set()
    for dirpath, _, names in os.walk(ds_dir):
        for name in names:
            on_disk.add(os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"))
    if on_disk != set(by_path):
        raise SystemExit(f"sample files and index disagree: extra={sorted(on_disk - set(by_path))[:3]} "
                         f"missing={sorted(set(by_path) - on_disk)[:3]}")
    stats = {}
    joint_acc = {}
    expected = []
    for repo, k, frames, payload, arm, digest, est in iter_kept(args, stats, joint_acc):
        rel = sample_rel(repo, k)
        expected.append(rel)
        rec = by_path.get(rel)
        if rec is None:
            raise SystemExit(f"missing index row for {rel}")
        with open(os.path.join(root, rel), "rb") as fh:
            stored_bytes = fh.read()
        if stored_bytes != payload:
            raise SystemExit(f"sample bytes differ from the re-decoded parquet values: {rel}")
        stored = array("f")
        stored.frombytes(stored_bytes)
        # independent re-check of the policy on the STORED values
        sst = episode_stats(stored)
        if drop_reason(stored, sst) is not None or len(set(stored)) < 2:
            raise SystemExit(f"stored sample violates the exclusion policy: {rel}")
        for jj in range(NJ):
            run = stored[jj * frames : (jj + 1) * frames]
            if not run:
                raise SystemExit(f"empty joint run in {rel}")
        want = index_row(repo, k, frames, stored_bytes, stored, hashlib.sha256(stored_bytes).hexdigest(), sst)
        for key, val in want.items():
            if rec.get(key) != val:
                raise SystemExit(f"index field {key} mismatch for {rel}: {rec.get(key)!r} != {val!r}")
        if rec["value_count"] != frames * NJ or rec["sample_size_bytes"] != frames * NJ * 4:
            raise SystemExit(f"shape mismatch {rel}")
    if [r["sample_path"] for r in index] != expected:
        raise SystemExit("index rows are not exactly the re-derived samples in canonical order")
    check_upstream_stats(args, joint_acc)
    if len({r["sha256"] for r in index}) != len(index):
        raise SystemExit("byte-duplicate samples in index")
    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = {s["id"]: s for s in man["series"]}
    if list(series) != [SERIES_ID]:
        raise SystemExit(f"manifest series {list(series)} != [{SERIES_ID}]")
    m = series[SERIES_ID]
    cnt = len(index)
    tot = sum(r["sample_size_bytes"] for r in index)
    if m.get("role") != "primary" or m.get("output_path") != f"samples/{DATASET_ID}/{SERIES_ID}/":
        raise SystemExit("manifest role/output_path mismatch")
    if m["sample_count"] != cnt or m["total_size_bytes"] != tot:
        raise SystemExit(f"manifest mismatch: manifest=({m['sample_count']},{m['total_size_bytes']}) "
                         f"realized=({cnt},{tot})")
    vc = sorted(r["value_count"] for r in index)
    if (sum(vc) < 10000 and tot < 100_000) or vc[len(vc) // 2] < 1000:
        raise SystemExit("acceptance floor not met")
    print(json.dumps({"verified_samples": cnt, "total_size_bytes": tot, "value_count": sum(vc),
                      "median_value_count": vc[len(vc) // 2], "dropped": len(stats["dropped"]),
                      "tick_lattice_fraction_min": round(stats["lattice_min"], 6),
                      "modal_fraction_max": round(stats["modal_max"], 6),
                      "tasks": len(stats["per_task"]), "upstream_stats_crosscheck": "ok"}, sort_keys=True))
    print("verify ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "verify"])
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "build":
        cmd_build(args)
    else:
        cmd_verify(args)


if __name__ == "__main__":
    main()
