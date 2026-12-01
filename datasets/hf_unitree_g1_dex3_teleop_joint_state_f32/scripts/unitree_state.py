"""Build / verify Unitree G1 + Dex3 teleoperation joint-state episodes.

Source: 12 real-robot LeRobot v3.0 datasets `unitreerobotics/G1_Dex3_*_Dataset`
(pinned commits, see repos.tsv / parts.tsv). Each data parquet row is one 30 Hz
frame; column `observation.state` is a LIST<FLOAT> of 28 measured joint angles
(rad): 7 per arm, 7 per Dex3 hand, in the order of info.json names.

One sample = one teleoperation episode (rows whose `episode_index` equals k),
written as a [frames, 28] row-major little-endian float32 matrix whose bytes
are the parquet FLOAT values copied unchanged.

Two primary series, routed by the pinned repository robot_type (asserted equal
to info.json): the arm columns of `Unitree_G1` repositories sit mostly on the
absolute 2^-22 power-of-two grid, those of `Unitree_G1_Dex3` repositories are
full-mantissa multiples of ~2*pi/2^19. A per-episode lattice assertion
(shared by build and verify) keeps the two numeric regimes from mixing.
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "hf_unitree_g1_dex3_teleop_joint_state_f32"
SERIES_BY_ROBOT = {
    "Unitree_G1": "g1_dex3_observation_state_unitree_g1_f32",
    "Unitree_G1_Dex3": "g1_dex3_observation_state_unitree_g1_dex3_f32",
}
SERIES_IDS = sorted(SERIES_BY_ROBOT.values())
# Per-episode share of arm values (columns 0-13) that are integer multiples of 2^-22
# (lowest set significand bit at absolute position >= -22; +-0 counts as on-grid).
LATTICE_SCALE = float(2 ** 22)
LATTICE_MIN = {"Unitree_G1": 0.60}       # fatal if a Unitree_G1 episode is below
LATTICE_MAX = {"Unitree_G1_Dex3": 0.35}  # fatal if a Unitree_G1_Dex3 episode is above
STATE_COL = "observation.state.list.element"
DOF = 28
ROW_BYTES = DOF * 4
FPS = 30.0
ROBOT_TYPES = set(SERIES_BY_ROBOT)
JOINTS = [
    "kLeftShoulderPitch", "kLeftShoulderRoll", "kLeftShoulderYaw", "kLeftElbow",
    "kLeftWristRoll", "kLeftWristPitch", "kLeftWristYaw",
    "kRightShoulderPitch", "kRightShoulderRoll", "kRightShoulderYaw", "kRightElbow",
    "kRightWristRoll", "kRightWristPitch", "kRightWristYaw",
    "kLeftHandThumb0", "kLeftHandThumb1", "kLeftHandThumb2", "kLeftHandMiddle0",
    "kLeftHandMiddle1", "kLeftHandIndex0", "kLeftHandIndex1",
    "kRightHandThumb0", "kRightHandThumb1", "kRightHandThumb2", "kRightHandIndex0",
    "kRightHandIndex1", "kRightHandMiddle0", "kRightHandMiddle1",
]
ARM = range(0, 14)
HAND = range(14, 28)
# leaf path -> (physical type, max definition level, max repetition level)
EXPECTED_LEAVES = {
    "observation.state.list.element": (4, 3, 1),
    "action.list.element": (4, 3, 1),
    "timestamp": (4, 1, 0),
    "frame_index": (2, 1, 0),
    "episode_index": (2, 1, 0),
    "index": (2, 1, 0),
    "task_index": (2, 1, 0),
}
GLITCH_ABS = 2 * math.pi  # |angle| beyond one turn = encoder read glitch (kept verbatim, counted)

if sys.byteorder != "little":  # array('f'/'q') views below assume a little-endian host
    raise SystemExit("this script requires a little-endian host")


# ------------------------------------------------------------------ tables --


def read_tsv(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = None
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
            p["num_row_groups"] = int(p["num_row_groups"])
        if not r["parts"]:
            raise SystemExit(f"{r['task']}: no data parts pinned")
        if sum(p["num_rows"] for p in r["parts"]) != r["total_frames"]:
            raise SystemExit(f"{r['task']}: pinned part rows do not sum to total_frames")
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
    st, ac = feats["observation.state"], feats["action"]
    problems = []
    if info.get("codebase_version") != "v3.0":
        problems.append(f"codebase_version {info.get('codebase_version')}")
    if info.get("robot_type") != repo["robot_type"] or info.get("robot_type") not in ROBOT_TYPES:
        problems.append(f"robot_type {info.get('robot_type')}")
    if float(info.get("fps", 0)) != FPS or float(st.get("fps", 0)) != FPS:
        problems.append(f"fps {info.get('fps')}")
    if st.get("dtype") != "float32" or st.get("shape") != [DOF] or st.get("names") != [JOINTS]:
        problems.append("observation.state dtype/shape/joint names")
    if ac.get("names") != [JOINTS]:
        problems.append("action joint names")
    if info.get("total_episodes") != repo["total_episodes"] or info.get("total_frames") != repo["total_frames"]:
        problems.append("total_episodes/total_frames")
    if problems:
        raise SystemExit(f"{repo['task']}: info.json fails the homogeneity gate: {problems}")
    return info


# ----------------------------------------------------------------- decoding --


def read_meta(fh, size):
    fh.seek(size - 8)
    tail8 = fh.read(8)
    if tail8[4:] != minipq.MAGIC:
        raise SystemExit("missing trailing PAR1 magic")
    meta_len = struct.unpack("<I", tail8[:4])[0]
    fh.seek(size - 8 - meta_len)
    meta, _ = minipq.read_footer(fh.read(meta_len + 8), size)
    return meta


def decode_int64(fh, col, leaf, n, label):
    reps, defs, vals = minipq.read_fixed_column(fh, col, leaf)
    if len(defs) != n or defs.count(1) != n or any(reps):
        raise SystemExit(f"{label}: {col['path']} has nulls or a wrong value count")
    out = array("q")
    out.frombytes(vals)
    return out


def iter_episodes(downloads, repo, stats):
    """Yield (episode_index, frames, payload_bytes, source_file) for one repository.

    Fatal on any structural surprise: schema drift, null or short state lists,
    non-contiguous episodes, frame_index gaps, global index gaps, total mismatch.
    """
    task = repo["task"]
    seen_eps = set()
    cur = None  # [episode_index, [payload chunks], frames, source_file, next frame_index]
    global_row = 0
    for part in repo["parts"]:
        path = os.path.join(downloads, task, part["path"])
        label = f"{task}/{part['path']}"
        size = os.path.getsize(path)
        if size != part["size_bytes"]:
            raise SystemExit(f"{label}: size {size} != pinned {part['size_bytes']}")
        with open(path, "rb") as fh:
            meta = read_meta(fh, size)
            leaves = minipq.schema_leaves(meta)
            got = {k: (v["type"], v["max_def"], v["max_rep"]) for k, v in leaves.items()}
            if got != EXPECTED_LEAVES:
                raise SystemExit(f"{label}: unexpected parquet schema {got}")
            rgs = minipq.row_groups(meta)
            if meta[3] != part["num_rows"] or len(rgs) != part["num_row_groups"]:
                raise SystemExit(f"{label}: footer rows/row groups differ from the pins")
            for rg in rgs:
                n = rg["num_rows"]
                cols = rg["columns"]
                pstats = stats.setdefault("state_pages", {})
                reps, defs, vals = minipq.read_fixed_column(fh, cols[STATE_COL], leaves[STATE_COL], pstats)
                if len(reps) != n * DOF:
                    raise SystemExit(f"{label}: {len(reps)} state slots for {n} rows (expected {DOF} per row)")
                if bytes(reps) != (b"\x00" + b"\x01" * (DOF - 1)) * n:
                    raise SystemExit(f"{label}: observation.state rows are not all {DOF} elements long")
                if defs.count(3) != n * DOF:
                    raise SystemExit(f"{label}: null observation.state list or element")
                if len(vals) != n * ROW_BYTES:
                    raise SystemExit(f"{label}: state value bytes do not match the row count")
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
                    if cur is not None and cur[0] != k:
                        yield cur[0], cur[2], b"".join(cur[1]), cur[3]
                        cur = None
                    if cur is None:
                        if k in seen_eps:
                            raise SystemExit(f"{label}: episode {k} is not contiguous")
                        seen_eps.add(k)
                        cur = [k, [], 0, part["path"], 0]
                    if fi[s:e] != array("q", range(cur[4], cur[4] + e - s)):
                        raise SystemExit(f"{label}: episode {k} frame_index is not 0..n-1")
                    if part["path"] not in cur[3].split("+"):  # episode continues in the next file
                        cur[3] += "+" + part["path"]
                    cur[1].append(vals[s * ROW_BYTES : e * ROW_BYTES])
                    cur[2] += e - s
                    cur[4] += e - s
                    s = e
                global_row += n
                del vals
    if cur is not None:
        yield cur[0], cur[2], b"".join(cur[1]), cur[3]
    if seen_eps != set(range(repo["total_episodes"])) or global_row != repo["total_frames"]:
        raise SystemExit(f"{task}: decoded {len(seen_eps)} episodes / {global_row} frames, "
                         f"info.json says {repo['total_episodes']} / {repo['total_frames']}")


def drop_reason(frames, payload):
    """Shared build/verify degeneracy policy for one episode."""
    if frames < 2:
        return "fewer_than_2_frames"
    if payload[:ROW_BYTES] * frames == payload:
        return "static_all_joints_constant"
    return None


def arm_lattice_share(f):
    """Share of arm values (columns 0-13) that are integer multiples of 2^-22.

    Scaling a float32 (held exactly as a Python float) by 2^22 is exact, so the
    product is an integer iff the lowest set bit of the significand sits at
    absolute position >= -22.  +-0 is on-grid.
    """
    on = 0
    tot = 0
    for j in ARM:
        colv = f[j::DOF]
        tot += len(colv)
        on += sum(1 for x in colv if (x * LATTICE_SCALE).is_integer())
    return on / tot


def check_lattice(repo, k, share):
    rt = repo["robot_type"]
    lo = LATTICE_MIN.get(rt)
    hi = LATTICE_MAX.get(rt)
    if (lo is not None and share < lo) or (hi is not None and share > hi):
        raise SystemExit(f"{repo['task']} episode {k}: arm 2^-22 lattice share {share:.4f} outside the "
                         f"{rt} regime (min {lo}, max {hi})")


def iter_kept(args, stats, joint_acc=None):
    """Yield kept episodes in canonical order, applying the shared policies.

    Policies (identical in build and verify): non-finite values are fatal;
    degenerate episodes (drop_reason) are dropped; an episode whose payload is
    byte-identical to an earlier episode (repository order, then episode order)
    is dropped as a duplicate.  Every kept episode must pass the arm-lattice
    regime assertion of its series (check_lattice).
    """
    repos = load_tables(args.recipe_dir)
    seen = {}
    stats.setdefault("dropped", [])
    stats.setdefault("per_task", {})
    for repo in repos:
        check_info(args.downloads, repo)
        task = repo["task"]
        pt = stats["per_task"].setdefault(task, {"episodes_decoded": 0, "frames_decoded": 0, "episodes_kept": 0,
                                                 "frames_kept": 0, "robot_type": repo["robot_type"],
                                                 "glitch_values": 0, "glitch_frames": 0})
        acc = None
        if joint_acc is not None:
            acc = joint_acc.setdefault(task, {"min": [math.inf] * DOF, "max": [-math.inf] * DOF,
                                              "sum": [0.0] * DOF, "count": 0})
        for k, frames, payload, src in iter_episodes(args.downloads, repo, stats):
            pt["episodes_decoded"] += 1
            pt["frames_decoded"] += frames
            f = array("f")
            f.frombytes(payload)
            bad = [x for x in f if not math.isfinite(x)]
            if bad:
                raise SystemExit(f"{task} episode {k}: {len(bad)} non-finite state values")
            if acc is not None:
                acc["count"] += frames
                for j in range(DOF):
                    colv = f[j::DOF]
                    acc["min"][j] = min(acc["min"][j], min(colv))
                    acc["max"][j] = max(acc["max"][j], max(colv))
                    acc["sum"][j] += math.fsum(colv)
            reason = drop_reason(frames, payload)
            digest = hashlib.sha256(payload).hexdigest()
            if reason is None and digest in seen:
                reason = "byte_duplicate_of_" + seen[digest]
            if reason is not None:
                stats["dropped"].append({"task": task, "episode_index": k, "frames": frames, "reason": reason})
                continue
            seen[digest] = f"{task}/episode_{k:06d}"
            share = round(arm_lattice_share(f), 6)
            check_lattice(repo, k, share)
            pt["episodes_kept"] += 1
            pt["frames_kept"] += frames
            pt["arm_lattice_share_min"] = min(pt.get("arm_lattice_share_min", 1.0), share)
            pt["arm_lattice_share_max"] = max(pt.get("arm_lattice_share_max", 0.0), share)
            ls = stats.setdefault("series_lattice", {}).setdefault(series_of(repo), {"min": 1.0, "max": 0.0})
            ls["min"] = min(ls["min"], share)
            ls["max"] = max(ls["max"], share)
            yield repo, k, frames, payload, src, f, digest, share


def series_of(repo):
    return SERIES_BY_ROBOT[repo["robot_type"]]


def sample_rel(repo, k):
    return f"samples/{DATASET_ID}/{series_of(repo)}/{repo['task']}/episode_{k:06d}.bin"


def index_row(repo, k, frames, payload, src, f, digest, share):
    return {
        "dataset_id": DATASET_ID,
        "series_id": series_of(repo),
        "sample_path": sample_rel(repo, k),
        "numeric_kind": "float",
        "bit_width": 32,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": len(payload),
        "value_count": len(f),
        "shape": [frames, DOF],
        "axes": ["frame_30hz", "joint"],
        "source_field": "observation.state",
        "source_repo": repo["repo"],
        "source_revision": repo["revision"],
        "source_file": src,
        "robot_type": repo["robot_type"],
        "task": repo["task"],
        "episode_index": k,
        "frames": frames,
        "min": min(f),
        "max": max(f),
        "sha256": digest,
        "arm_lattice_2pow22_share": share,
    }


def motion_stats(f, frames, acc):
    """Accumulate exact-repeat (zero-delta) counts and glitch counts."""
    u = array("I")
    u.frombytes(f.tobytes())
    for j in range(DOF):
        colv = u[j::DOF]
        z = sum(1 for a, b in zip(colv, colv[1:]) if a == b)
        key = "hand" if j in HAND else "arm"
        acc[key + "_zero_delta"] += z
        acc[key + "_pairs"] += frames - 1


# -------------------------------------------------------------------- build --


def cmd_build(args):
    root = args.data_root
    ds_dir = os.path.join(root, "samples", DATASET_ID)
    if os.path.isdir(ds_dir):  # clears both series and any earlier single-series layout
        for dirpath, _, names in os.walk(ds_dir):
            for name in names:
                if name.endswith(".bin") or name.endswith(".tmp"):
                    os.remove(os.path.join(dirpath, name))
        for dirpath, _, _ in sorted(os.walk(ds_dir), key=lambda t: -len(t[0])):
            if dirpath != ds_dir and not os.listdir(dirpath):
                os.rmdir(dirpath)
    stats = {}
    rows = []
    motion = {}
    for repo, k, frames, payload, src, f, digest, share in iter_kept(args, stats):
        rel = sample_rel(repo, k)
        dest = os.path.join(root, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest + ".tmp", "wb") as fh:
            fh.write(payload)
        os.replace(dest + ".tmp", dest)
        rows.append(index_row(repo, k, frames, payload, src, f, digest, share))
        m = motion.setdefault(repo["task"], {"arm_zero_delta": 0, "arm_pairs": 0, "hand_zero_delta": 0, "hand_pairs": 0})
        motion_stats(f, frames, m)
        glitch = [i for i, x in enumerate(f) if abs(x) > GLITCH_ABS]
        if glitch:
            pt = stats["per_task"][repo["task"]]
            pt["glitch_values"] += len(glitch)
            pt["glitch_frames"] += len({i // DOF for i in glitch})
    if not rows:
        raise SystemExit("no episodes kept")
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    tot = {"arm_zero_delta": 0, "arm_pairs": 0, "hand_zero_delta": 0, "hand_pairs": 0}
    for task, m in motion.items():
        for key in tot:
            tot[key] += m[key]
        stats["per_task"][task]["arm_zero_delta_fraction"] = round(m["arm_zero_delta"] / m["arm_pairs"], 4)
        stats["per_task"][task]["hand_zero_delta_fraction"] = round(m["hand_zero_delta"] / m["hand_pairs"], 4)
    per_series = {}
    for sid in SERIES_IDS:
        srows = [r for r in rows if r["series_id"] == sid]
        if not srows:
            raise SystemExit(f"series {sid}: no episodes kept")
        fr = sorted(r["frames"] for r in srows)
        per_series[sid] = {
            "sample_count": len(srows),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in srows),
            "value_count": sum(r["value_count"] for r in srows),
            "frames_kept": sum(fr),
            "frames_min": fr[0],
            "frames_median": fr[len(fr) // 2],
            "frames_max": fr[-1],
            "median_value_count": sorted(r["value_count"] for r in srows)[len(srows) // 2],
            "arm_lattice_2pow22_share_min": stats["series_lattice"][sid]["min"],
            "arm_lattice_2pow22_share_max": stats["series_lattice"][sid]["max"],
            "tasks": sorted({r["task"] for r in srows}),
        }
    stats["per_series"] = per_series
    frames = sorted(r["frames"] for r in rows)
    stats["summary"] = {
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "value_count": sum(r["value_count"] for r in rows),
        "frames_kept": sum(frames),
        "frames_min": frames[0],
        "frames_median": frames[len(frames) // 2],
        "frames_max": frames[-1],
        "arm_zero_delta_fraction": round(tot["arm_zero_delta"] / tot["arm_pairs"], 4),
        "hand_zero_delta_fraction": round(tot["hand_zero_delta"] / tot["hand_pairs"], 4),
        "dropped": len(stats["dropped"]),
        "glitch_values": sum(p["glitch_values"] for p in stats["per_task"].values()),
        "glitch_frames": sum(p["glitch_frames"] for p in stats["per_task"].values()),
    }
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps(stats["summary"], sort_keys=True))
    for sid, ps in per_series.items():
        print(sid, json.dumps(ps, sort_keys=True))
    print(json.dumps({"dropped": stats["dropped"], "state_pages": stats.get("state_pages")}, sort_keys=True))
    for task, p in sorted(stats["per_task"].items()):
        print(task, json.dumps(p, sort_keys=True))


# ------------------------------------------------------------------- verify --


def load_manifest_series(path):
    import tomllib

    with open(path, "rb") as fh:
        man = tomllib.load(fh)
    return {s["id"]: s for s in man["series"]}


def check_upstream_stats(args, joint_acc):
    """Cross-check per-joint min/max/mean/count of ALL decoded frames (before the
    drop policies) against each repository's own meta/stats.json."""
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
                raise SystemExit(f"{repo['task']} joint {JOINTS[j]}: decoded min/max "
                                 f"{acc['min'][j]}/{acc['max'][j]} != stats.json {up['min'][j]}/{up['max'][j]}")
            mean = acc["sum"][j] / acc["count"]
            if abs(mean - up["mean"][j]) > 1e-5 * max(1.0, abs(up["mean"][j])):
                raise SystemExit(f"{repo['task']} joint {JOINTS[j]}: decoded mean {mean} != stats.json {up['mean'][j]}")


def cmd_verify(args):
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
    expected = set()
    checked = 0
    for repo, k, frames, payload, src, f, digest, share in iter_kept(args, stats, joint_acc):
        rel = sample_rel(repo, k)
        expected.add(rel)
        rec = by_path.get(rel)
        if rec is None:
            raise SystemExit(f"missing index row for {rel}")
        with open(os.path.join(root, rel), "rb") as fh:
            stored_bytes = fh.read()
        if stored_bytes != payload:
            raise SystemExit(f"sample bytes differ from the re-decoded parquet values: {rel}")
        stored = array("f")
        stored.frombytes(stored_bytes)
        if len(set(stored)) < 2:
            raise SystemExit(f"constant sample {rel}")
        want = index_row(repo, k, frames, stored_bytes, src, stored, hashlib.sha256(stored_bytes).hexdigest(), share)
        for key, val in want.items():
            if rec.get(key) != val:
                raise SystemExit(f"index field {key} mismatch for {rel}: {rec.get(key)!r} != {val!r}")
        if rec["value_count"] != frames * DOF or rec["sample_size_bytes"] != frames * ROW_BYTES:
            raise SystemExit(f"shape mismatch {rel}")
        checked += 1
    if expected != set(by_path):
        raise SystemExit("index contains samples not re-derived from the parquet files")
    check_upstream_stats(args, joint_acc)
    if len({r["sha256"] for r in index}) != len(index):
        raise SystemExit("byte-duplicate samples in index")
    man = load_manifest_series(args.manifest)
    if sorted(man) != SERIES_IDS:
        raise SystemExit(f"manifest series {sorted(man)} != {SERIES_IDS}")
    if {r["series_id"] for r in index} != set(SERIES_IDS):
        raise SystemExit("index series ids differ from the two expected series")
    per_series = {}
    for sid in SERIES_IDS:
        srows = [r for r in index if r["series_id"] == sid]
        if any(not r["sample_path"].startswith(f"samples/{DATASET_ID}/{sid}/") for r in srows):
            raise SystemExit(f"series {sid}: sample_path outside its output_path")
        cnt = len(srows)
        tot = sum(r["sample_size_bytes"] for r in srows)
        m = man[sid]
        if m.get("role") != "primary":
            raise SystemExit(f"series {sid}: role {m.get('role')} != primary")
        if m["sample_count"] != cnt or m["total_size_bytes"] != tot:
            raise SystemExit(f"series {sid} manifest mismatch: manifest=({m['sample_count']},"
                             f"{m['total_size_bytes']}) realized=({cnt},{tot})")
        if m.get("output_path") != f"samples/{DATASET_ID}/{sid}/":
            raise SystemExit(f"series {sid}: manifest output_path {m.get('output_path')}")
        vc = sorted(r["value_count"] for r in srows)
        if (sum(vc) < 10000 and tot < 100_000) or vc[len(vc) // 2] < 1000:
            raise SystemExit(f"series {sid}: acceptance floor not met")
        per_series[sid] = {"samples": cnt, "total_size_bytes": tot, "value_count": sum(vc),
                           "median_value_count": vc[len(vc) // 2],
                           "arm_lattice_2pow22_share": [stats["series_lattice"][sid]["min"],
                                                        stats["series_lattice"][sid]["max"]]}
    print(json.dumps({"verified_samples": checked, "per_series": per_series,
                      "dropped": stats["dropped"], "tasks": len(stats["per_task"]),
                      "upstream_stats_crosscheck": "ok"}, sort_keys=True))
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
