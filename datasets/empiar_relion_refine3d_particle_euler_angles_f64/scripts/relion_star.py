#!/usr/bin/env python3
"""RELION STAR particle-table angle extraction for
empiar_relion_refine3d_particle_euler_angles_f64.

Pure standard library. Two independent STAR readers are provided:

* ``read_angles_stream`` (used by download checks and build): a line-oriented
  state machine over text lines.
* ``read_angles_bytes`` (used by verify): a byte-oriented reader that locates
  the label block by scanning raw byte lines with a different control flow and
  converts tokens through ``decimal.Decimal`` before ``float``.

Both must agree byte-for-byte on the emitted float64 arrays.

Sub-commands: constants, pins, check-license, check-file, build, verify,
selftest.
"""
from __future__ import annotations

import argparse
import array
import decimal
import hashlib
import json
import math
import os
import struct
import sys
from pathlib import Path

DATASET_ID = "empiar_relion_refine3d_particle_euler_angles_f64"
RECIPE_DIR = Path(__file__).resolve().parent.parent
PINS_PATH = RECIPE_DIR / "scripts" / "star_files.tsv"
LICENSE_SENTENCE = (
    "All data in EMPIAR is freely and publicly available to the global community under the CC0 license"
)
ANGLES = (("rot", "_rlnAngleRot"), ("tilt", "_rlnAngleTilt"), ("psi", "_rlnAnglePsi"))
SERIES = {name: f"angle_{name}_f64" for name, _ in ANGLES}
# Per-file guard: fraction of _rlnAngleTilt tokens that survive a float32 round
# trip at their printed decimals must stay below this.  RELION keeps angles as
# doubles (RFLOAT) and prints them as fixed-point text with 5-6 decimals
# (8-9 significant digits), so roughly 10-25 % of tilt tokens are
# float32-reproducible by chance; files exported from float32 pipelines
# (cryoSPARC/pyem, RELION 1.x/2.x) sit near 100 %.
TILT_F32_GUARD = 0.5
MIN_ROWS = 10_000
MIN_DISTINCT = 5_000
ANGLE_ABS_MAX = 360.0
MALFORMED_MAX_FRACTION = 0.0  # any malformed data row is fatal
QUICK_BYTES = 65536


class StarError(Exception):
    pass


# --------------------------------------------------------------------------
# pins


def load_pins(path: Path | None = None) -> list[dict]:
    path = path or PINS_PATH
    pins = []
    with open(path, encoding="utf-8") as fh:
        header = None
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if header is None:
                header = parts
                continue
            if len(parts) != len(header):
                raise StarError(f"bad pin row: {line!r}")
            row = dict(zip(header, parts))
            row["size"] = int(row["size"])
            pins.append(row)
    keys = [p["key"] for p in pins]
    if len(set(keys)) != len(keys):
        raise StarError("duplicate pin keys")
    return pins


def pin_url(pin: dict) -> str:
    return f"https://ftp.ebi.ac.uk/empiar/world_availability/{pin['entry']}/{pin['relpath']}"


def local_name(pin: dict) -> str:
    return f"{pin['key']}.star"


# --------------------------------------------------------------------------
# float32 round-trip test at printed decimals


def f32_roundtrip_printed(token: str, value: float) -> bool:
    """True if float32(value), re-printed at the token's decimals, gives back
    the same text as value printed at those decimals (scout definition)."""
    f = struct.unpack("<f", struct.pack("<f", value))[0]
    if "." in token and "e" not in token and "E" not in token:
        d = len(token.split(".", 1)[1])
        return ("%.*f" % (d, f)) == ("%.*f" % (d, value))
    return f == value


def f32_exact(value: float) -> bool:
    return struct.unpack("<f", struct.pack("<f", value))[0] == value


# --------------------------------------------------------------------------
# reader 1: text state machine (download checks + build)


def read_angles_stream(path: Path) -> dict:
    """Return dict with block name, labels, per-angle float arrays, per-angle
    printed-f32 counts, decimals histogram and row counts.  Raises StarError
    on structural problems."""
    blocks_with_angles = []
    block = None
    labels: list[str] = []
    in_loop = False
    in_rows = False
    target = None  # active capture state
    with open(path, "r", encoding="utf-8", errors="strict", newline=None) as fh:
        for raw in fh:
            s = raw.strip()
            if s.startswith("data_"):
                if target is not None:
                    blocks_with_angles.append(target)
                    target = None
                block = s
                labels = []
                in_loop = False
                in_rows = False
                continue
            if s == "loop_":
                if target is not None:
                    blocks_with_angles.append(target)
                    target = None
                in_loop = True
                in_rows = False
                labels = []
                continue
            if in_loop and not in_rows and s.startswith("_"):
                parts = s.split()
                labels.append(parts[0])
                if len(parts) > 1:
                    if parts[1] != f"#{len(labels)}":
                        raise StarError(f"label index mismatch at {parts!r}")
                continue
            if in_loop and not in_rows and labels:
                if not s or s.startswith("#"):
                    continue
                in_rows = True
                if all(lab in labels for _, lab in ANGLES):
                    target = {
                        "block": block,
                        "labels": list(labels),
                        "idx": [labels.index(lab) for _, lab in ANGLES],
                        "values": {n: array.array("d") for n, _ in ANGLES},
                        "f32_printed": {n: 0 for n, _ in ANGLES},
                        "f32_exact": {n: 0 for n, _ in ANGLES},
                        "decimals": {},
                        "rows": 0,
                        "malformed": 0,
                    }
                # fall through to handle this first row
            if in_rows:
                if not s:
                    # blank line terminates the loop in STAR
                    if target is not None:
                        blocks_with_angles.append(target)
                        target = None
                    in_loop = False
                    in_rows = False
                    continue
                if s.startswith("#"):
                    continue
                if target is None:
                    continue
                toks = s.split()
                if len(toks) != len(target["labels"]):
                    target["malformed"] += 1
                    continue
                target["rows"] += 1
                for (n, _), i in zip(ANGLES, target["idx"]):
                    t = toks[i]
                    v = float(t)
                    if not math.isfinite(v):
                        raise StarError(f"non-finite {n} token {t!r}")
                    target["values"][n].append(v)
                    if f32_roundtrip_printed(t, v):
                        target["f32_printed"][n] += 1
                    if f32_exact(v):
                        target["f32_exact"][n] += 1
                    if "e" in t or "E" in t:
                        d = "sci"
                    else:
                        d = str(len(t.split(".", 1)[1])) if "." in t else "0"
                    target["decimals"][d] = target["decimals"].get(d, 0) + 1
    if target is not None:
        blocks_with_angles.append(target)
    if len(blocks_with_angles) != 1:
        raise StarError(f"expected exactly one loop with rot/tilt/psi, found {len(blocks_with_angles)}")
    return blocks_with_angles[0]


# --------------------------------------------------------------------------
# reader 2: byte-oriented (verify)


def read_angles_bytes(path: Path) -> dict:
    want = [lab.encode() for _, lab in ANGLES]
    loops = []  # (labels, rows-array-dict)
    cur_labels: list[bytes] | None = None
    phase = 0  # 0 outside, 1 collecting labels, 2 rows
    rows_ok = 0
    bad = 0
    vals = None
    idx = None
    nlab = 0
    q = decimal.Decimal
    with open(path, "rb") as fh:
        for line in fh:
            tok = line.split()
            if not tok:
                if phase == 2:
                    if vals is not None:
                        loops.append((cur_labels, vals, rows_ok, bad))
                    phase, vals, cur_labels = 0, None, None
                continue
            head = tok[0]
            if head.startswith(b"data_") or head == b"loop_":
                if phase == 2 and vals is not None:
                    loops.append((cur_labels, vals, rows_ok, bad))
                vals = None
                if head == b"loop_":
                    phase, cur_labels = 1, []
                else:
                    phase, cur_labels = 0, None
                continue
            if head.startswith(b"#"):
                continue
            if phase == 1 and head.startswith(b"_"):
                cur_labels.append(head)
                continue
            if phase == 1:
                phase = 2
                rows_ok, bad = 0, 0
                nlab = len(cur_labels)
                if all(w in cur_labels for w in want):
                    idx = [cur_labels.index(w) for w in want]
                    vals = ([], [], [])
                else:
                    vals = None
            if phase == 2 and vals is not None:
                if len(tok) != nlab:
                    bad += 1
                    continue
                rows_ok += 1
                for k in range(3):
                    v = float(q(tok[idx[k]].decode("ascii")))
                    if v != v or v in (math.inf, -math.inf):
                        raise StarError("non-finite value")
                    vals[k].append(v)
    if phase == 2 and vals is not None:
        loops.append((cur_labels, vals, rows_ok, bad))
    if len(loops) != 1:
        raise StarError(f"expected exactly one angle loop, found {len(loops)}")
    labels, vals, rows_ok, bad = loops[0]
    return {
        "labels": [b.decode() for b in labels],
        "rows": rows_ok,
        "malformed": bad,
        "values": {n: struct.pack(f"<{len(v)}d", *v) for (n, _), v in zip(ANGLES, vals)},
    }


# --------------------------------------------------------------------------
# statistics and file checks


def sha256_file(path: Path, limit: int | None = None) -> str:
    h = hashlib.sha256()
    left = limit
    with open(path, "rb") as fh:
        while True:
            n = 1 << 20 if left is None else min(1 << 20, left)
            if n == 0:
                break
            buf = fh.read(n)
            if not buf:
                break
            h.update(buf)
            if left is not None:
                left -= len(buf)
    return h.hexdigest()


def le_bytes(arr: array.array) -> bytes:
    a = array.array("d", arr)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def series_stats(raw: bytes) -> dict:
    n = len(raw) // 8
    vals = struct.unpack(f"<{n}d", raw)
    lo = min(vals)
    hi = max(vals)
    mean = math.fsum(vals) / n
    var = math.fsum((v - mean) ** 2 for v in vals) / n
    distinct = len(set(vals))
    f32 = sum(1 for v in vals if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    from collections import Counter

    modal_count = Counter(vals).most_common(1)[0][1]
    return {
        "value_count": n,
        "min": lo,
        "max": hi,
        "mean": mean,
        "std": math.sqrt(var),
        "distinct_values": distinct,
        "modal_count": modal_count,
        "f32_exact_fraction": f32 / n,
    }


def check_series_sanity(key: str, name: str, st: dict) -> None:
    if st["value_count"] < MIN_ROWS:
        raise StarError(f"{key} {name}: only {st['value_count']} values")
    if st["min"] < -ANGLE_ABS_MAX or st["max"] > ANGLE_ABS_MAX:
        raise StarError(f"{key} {name}: range {st['min']}..{st['max']} outside +-{ANGLE_ABS_MAX}")
    if st["distinct_values"] < MIN_DISTINCT:
        raise StarError(f"{key} {name}: only {st['distinct_values']} distinct values")
    if st["std"] < 1.0:
        raise StarError(f"{key} {name}: degenerate std {st['std']}")
    if st["modal_count"] > 0.01 * st["value_count"]:
        raise StarError(f"{key} {name}: modal value covers {st['modal_count']} of {st['value_count']}")


def analyse_file(path: Path, key: str) -> dict:
    res = read_angles_stream(path)
    rows = res["rows"]
    if rows < MIN_ROWS:
        raise StarError(f"{key}: only {rows} rows")
    if res["malformed"] > MALFORMED_MAX_FRACTION * rows:
        raise StarError(f"{key}: {res['malformed']} malformed rows")
    tilt_rate = res["f32_printed"]["tilt"] / rows
    if not tilt_rate < TILT_F32_GUARD:
        raise StarError(f"{key}: tilt float32 round-trip fraction {tilt_rate:.3f} >= {TILT_F32_GUARD}")
    out = {
        "key": key,
        "block": res["block"],
        "label_count": len(res["labels"]),
        "angle_columns": {n: i + 1 for (n, _), i in zip(ANGLES, res["idx"])},
        "rows": rows,
        "malformed_rows": res["malformed"],
        "token_decimals_histogram": dict(sorted(res["decimals"].items())),
        "f32_printed_fraction": {n: res["f32_printed"][n] / rows for n, _ in ANGLES},
        "f32_exact_fraction": {n: res["f32_exact"][n] / rows for n, _ in ANGLES},
        "bytes": {n: le_bytes(res["values"][n]) for n, _ in ANGLES},
    }
    for n, _ in ANGLES:
        check_series_sanity(key, n, series_stats(out["bytes"][n]))
    return out


def check_pinned_file(path: Path, pin: dict, quick: bool) -> dict:
    size = path.stat().st_size
    if size != pin["size"]:
        raise StarError(f"{pin['key']}: size {size} != pinned {pin['size']}")
    if sha256_file(path, QUICK_BYTES) != pin["head_sha256"]:
        raise StarError(f"{pin['key']}: first-64KiB SHA-256 differs from pin")
    if quick:
        return {}
    full = sha256_file(path)
    if pin.get("sha256") and pin["sha256"] != "-" and full != pin["sha256"]:
        raise StarError(f"{pin['key']}: SHA-256 {full} != pinned {pin['sha256']}")
    info = analyse_file(path, pin["key"])
    info["sha256"] = full
    return info


# --------------------------------------------------------------------------
# commands


def cmd_constants(_a) -> int:
    pins = load_pins()
    print(len(pins), sum(p["size"] for p in pins), QUICK_BYTES)
    return 0


def cmd_pins(_a) -> int:
    for p in load_pins():
        print(f"{p['key']}\t{p['size']}\t{pin_url(p)}")
    return 0


def cmd_check_license(a) -> int:
    text = Path(a.path).read_text(encoding="utf-8", errors="replace")
    flat = " ".join(text.split())
    if LICENSE_SENTENCE not in flat:
        print("ERROR: CC0 sentence not found in EMPIAR FAQ", file=sys.stderr)
        return 1
    print("license ok: EMPIAR FAQ CC0 sentence present")
    return 0


def cmd_check_file(a) -> int:
    pins = {p["key"]: p for p in load_pins()}
    pin = pins[a.key]
    try:
        info = check_pinned_file(Path(a.path), pin, a.quick)
    except (StarError, UnicodeDecodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if info:
        info.pop("bytes")
        if not pin.get("sha256") or pin["sha256"] == "-":
            print(f"NOTE: {a.key} sha256 not yet pinned; observed {info['sha256']}")
        print(json.dumps(info, sort_keys=True))
    else:
        print(f"quick ok {a.key}")
    return 0


def sample_rel(name: str, key: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES[name]}/{key}.bin"


def index_row(name: str, key: str, raw: bytes, st: dict, info: dict, pin: dict) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES[name],
        "sample_path": sample_rel(name, key),
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": len(raw),
        "value_count": st["value_count"],
        "min": st["min"],
        "max": st["max"],
        "mean": st["mean"],
        "std": st["std"],
        "distinct_values": st["distinct_values"],
        "modal_count": st["modal_count"],
        "f32_exact_fraction": round(st["f32_exact_fraction"], 6),
        "f32_printed_fraction": round(info["f32_printed_fraction"][name], 6),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "source_key": key,
        "empiar_entry": f"EMPIAR-{pin['entry']}",
        "source_url": pin_url(pin),
        "source_sha256": info["sha256"],
        "star_block": info["block"],
        "star_column": info["angle_columns"][name],
        "star_label_count": info["label_count"],
        "particle_rows": info["rows"],
    }


def cmd_build(a) -> int:
    dl = Path(a.download_dir)
    sdir = Path(a.samples_dir)
    pins = load_pins()
    rows = []
    stats = {"dataset_id": DATASET_ID, "files": []}
    seen = {}
    for name in SERIES.values():
        d = sdir / name
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    for pin in pins:
        path = dl / "star" / local_name(pin)
        info = check_pinned_file(path, pin, quick=False)
        if not pin.get("sha256") or pin["sha256"] == "-":
            print(f"NOTE: {pin['key']} sha256 not pinned; observed {info['sha256']}")
        for name, _ in ANGLES:
            raw = info["bytes"][name]
            digest = hashlib.sha256(raw).hexdigest()
            if digest in seen:
                raise StarError(f"duplicate payload {pin['key']} {name} == {seen[digest]}")
            seen[digest] = f"{pin['key']} {name}"
            st = series_stats(raw)
            out = sdir / SERIES[name] / f"{pin['key']}.bin"
            tmp = out.with_suffix(".bin.tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, out)
            rows.append(index_row(name, pin["key"], raw, st, info, pin))
        info.pop("bytes")
        stats["files"].append(info)
        print(
            f"built {pin['key']} rows={info['rows']} block={info['block']} "
            f"f32printed rot/tilt/psi="
            + "/".join(f"{info['f32_printed_fraction'][n]:.3f}" for n, _ in ANGLES)
        )
    rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    idx = Path(a.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with open(idx, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {}
    for name in SERIES.values():
        rs = [r for r in rows if r["series_id"] == name]
        summary[name] = {
            "sample_count": len(rs),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
            "value_count": sum(r["value_count"] for r in rs),
            "f32_exact_fraction_overall": sum(r["f32_exact_fraction"] * r["value_count"] for r in rs)
            / sum(r["value_count"] for r in rs),
        }
    stats["series"] = summary
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=1, sort_keys=True))
    return 0


def load_manifest_counts(path: Path) -> dict:
    try:
        import tomllib
    except ImportError:  # pragma: no cover
        return {}
    with open(path, "rb") as fh:
        m = tomllib.load(fh)
    return {s["id"]: (s["sample_count"], s["total_size_bytes"]) for s in m.get("series", [])}


def cmd_verify(a) -> int:
    dl = Path(a.download_dir)
    sdir = Path(a.samples_dir)
    root = Path(a.data_root)
    pins = load_pins()
    with open(a.index, encoding="utf-8") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise StarError("duplicate sample_path in index")
    expected_paths = set()
    digests = set()
    for pin in pins:
        path = dl / "star" / local_name(pin)
        if path.stat().st_size != pin["size"]:
            raise StarError(f"{pin['key']}: size mismatch")
        if sha256_file(path, QUICK_BYTES) != pin["head_sha256"]:
            raise StarError(f"{pin['key']}: head SHA-256 mismatch")
        full = sha256_file(path)
        if pin.get("sha256") and pin["sha256"] != "-" and full != pin["sha256"]:
            raise StarError(f"{pin['key']}: SHA-256 mismatch")
        res = read_angles_bytes(path)
        if res["rows"] < MIN_ROWS or res["malformed"] > MALFORMED_MAX_FRACTION * res["rows"]:
            raise StarError(f"{pin['key']}: rows={res['rows']} malformed={res['malformed']}")
        # independent tilt guard from the text tokens via the byte reader's values
        # (re-printing needs the token text; recompute with a light pass)
        tilt_hits = tilt_guard_bytes(path)
        if not tilt_hits["fraction"] < TILT_F32_GUARD:
            raise StarError(f"{pin['key']}: tilt guard {tilt_hits['fraction']:.3f}")
        if tilt_hits["rows"] != res["rows"]:
            raise StarError(f"{pin['key']}: guard row count mismatch")
        for name, _ in ANGLES:
            rel = sample_rel(name, pin["key"])
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                raise StarError(f"missing index row {rel}")
            raw = (root / rel).read_bytes()
            if raw != res["values"][name]:
                raise StarError(f"{rel}: bytes differ from independent re-derivation")
            st = series_stats(raw)
            check_series_sanity(pin["key"], name, st)
            d = hashlib.sha256(raw).hexdigest()
            if d in digests:
                raise StarError(f"{rel}: duplicate payload")
            digests.add(d)
            checks = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES[name],
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": len(raw) // 8,
                "min": st["min"],
                "max": st["max"],
                "distinct_values": st["distinct_values"],
                "modal_count": st["modal_count"],
                "sha256": d,
                "source_sha256": full,
                "particle_rows": res["rows"],
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    raise StarError(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
            if abs(row["mean"] - st["mean"]) > 1e-9 * max(1.0, abs(st["mean"])):
                raise StarError(f"{rel}: mean mismatch")
        print(f"verified {pin['key']} rows={res['rows']} tilt_guard={tilt_hits['fraction']:.3f}")
    if set(by_path) != expected_paths:
        raise StarError(f"index/pin mismatch: extra={sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = set()
    for name in SERIES.values():
        for p in (sdir / name).glob("*"):
            on_disk.add(str(p.relative_to(root)))
    if on_disk != expected_paths:
        raise StarError(f"sample directory mismatch: {sorted(on_disk ^ expected_paths)[:5]}")
    if a.manifest:
        counts = load_manifest_counts(Path(a.manifest))
        for name in SERIES.values():
            rs = [r for r in index if r["series_id"] == name]
            got = (len(rs), sum(r["sample_size_bytes"] for r in rs))
            if counts.get(name) != got:
                raise StarError(f"manifest {name} {counts.get(name)} != realized {got}")
    print(f"verify ok: {len(pins)} files, {len(index)} samples")
    return 0


def tilt_guard_bytes(path: Path) -> dict:
    """Second, byte-level computation of the tilt float32 round-trip guard."""
    want = b"_rlnAngleTilt"
    labels: list[bytes] = []
    col = None
    hits = 0
    rows = 0
    state = 0
    with open(path, "rb") as fh:
        for line in fh:
            tok = line.split()
            if not tok:
                if state == 2 and col is not None:
                    break
                if state == 2:
                    state = 0
                continue
            if tok[0] == b"loop_":
                state, labels, col = 1, [], None
                continue
            if tok[0].startswith(b"data_"):
                if state == 2 and col is not None:
                    break
                state = 0
                continue
            if tok[0].startswith(b"#"):
                continue
            if state == 1 and tok[0].startswith(b"_"):
                labels.append(tok[0])
                continue
            if state == 1:
                state = 2
                col = labels.index(want) if (want in labels and b"_rlnAngleRot" in labels and b"_rlnAnglePsi" in labels) else None
            if state == 2 and col is not None and len(tok) == len(labels):
                t = tok[col].decode("ascii")
                v = float(t)
                rows += 1
                if f32_roundtrip_printed(t, v):
                    hits += 1
    return {"rows": rows, "fraction": hits / rows if rows else 1.0}


# --------------------------------------------------------------------------
# self-test on synthetic STAR files


def cmd_selftest(_a) -> int:
    import random
    import tempfile

    rnd = random.Random(7)
    tmpd = Path(tempfile.mkdtemp(prefix="relion_star_selftest_"))

    def make(path: Path, optics: bool, n: int, f32: bool) -> list[tuple]:
        lines = ["", "# version 30001", ""]
        if optics:
            lines += ["data_optics", "", "loop_", "_rlnOpticsGroupName #1", "_rlnOpticsGroup #2",
                      "_rlnImagePixelSize #3", "opticsGroup1 1 1.000000", "", "", "# version 30001", ""]
            lines += ["data_particles", ""]
        else:
            lines += ["data_", ""]
        cols = ["_rlnCoordinateX", "_rlnAnglePsi", "_rlnImageName", "_rlnAngleRot", "_rlnMicrographName",
                  "_rlnAngleTilt", "_rlnDefocusU"]
        lines.append("loop_")
        lines += [f"{c} #{i + 1}" for i, c in enumerate(cols)]
        trip = []
        for k in range(n):
            rot = rnd.uniform(-180, 180)
            tilt = math.degrees(math.acos(rnd.uniform(-1, 1)))
            psi = rnd.uniform(-180, 180)
            if f32:
                rot, tilt, psi = (struct.unpack("<f", struct.pack("<f", x))[0] for x in (rot, tilt, psi))
            toks = ["%12.6f" % rot, "%12.6f" % tilt, "%12.6f" % psi]
            # RELION truncates to fit 12 chars like printf does not; emulate width
            trip.append(tuple(float(t) for t in toks))
            lines.append(
                f"{rnd.uniform(0, 4000):12.6f} {toks[2]} {k + 1:06d}@Particles/m{k % 9}.mrcs {toks[0]} "
                f"MotionCorr/m{k % 9}.mrc {toks[1]} {rnd.uniform(5000, 30000):12.6f} "
            )
        lines += ["", ""]
        path.write_text("\n".join(lines))
        return trip

    ok = True
    for optics in (False, True):
        p = tmpd / f"t_{optics}.star"
        trip = make(p, optics, 12000, False)
        a = read_angles_stream(p)
        b = read_angles_bytes(p)
        g = tilt_guard_bytes(p)
        for j, (n, _) in enumerate(ANGLES):
            exp = struct.pack(f"<{len(trip)}d", *[t[j] for t in trip])
            if le_bytes(a["values"][n]) != exp or b["values"][n] != exp:
                print(f"selftest FAIL values optics={optics} {n}")
                ok = False
        if a["rows"] != 12000 or b["rows"] != 12000 or g["rows"] != 12000:
            print("selftest FAIL rows", a["rows"], b["rows"], g["rows"])
            ok = False
        rate = a["f32_printed"]["tilt"] / a["rows"]
        if abs(rate - g["fraction"]) > 1e-12 or not rate < TILT_F32_GUARD:
            print("selftest FAIL guard", rate, g["fraction"])
            ok = False
        print(f"selftest optics={optics} rows={a['rows']} block={a['block']} tilt_f32_printed={rate:.3f}")
    p = tmpd / "f32.star"
    make(p, True, 12000, True)
    a = read_angles_stream(p)
    rate = a["f32_printed"]["tilt"] / a["rows"]
    print(f"selftest float32-sourced tilt_f32_printed={rate:.3f}")
    if rate < TILT_F32_GUARD:
        print("selftest FAIL: float32-sourced file not caught by guard")
        ok = False
    # malformed row detection
    p = tmpd / "bad.star"
    make(p, True, 12000, False)
    txt = p.read_text().replace("@Particles/m3.mrcs", "@Particles/m3.mrcs extra", 1)
    p.write_text(txt)
    if read_angles_stream(p)["malformed"] != 1 or read_angles_bytes(p)["malformed"] != 1:
        print("selftest FAIL malformed detection")
        ok = False
    print("selftest", "ok" if ok else "FAILED")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("constants")
    sub.add_parser("pins")
    sub.add_parser("selftest")
    p = sub.add_parser("check-license")
    p.add_argument("path")
    p = sub.add_parser("check-file")
    p.add_argument("path")
    p.add_argument("key")
    p.add_argument("--quick", action="store_true")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", default="")
    a = ap.parse_args()
    fn = {
        "constants": cmd_constants,
        "pins": cmd_pins,
        "selftest": cmd_selftest,
        "check-license": cmd_check_license,
        "check-file": cmd_check_file,
        "build": cmd_build,
        "verify": cmd_verify,
    }[a.cmd]
    try:
        return fn(a)
    except StarError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
