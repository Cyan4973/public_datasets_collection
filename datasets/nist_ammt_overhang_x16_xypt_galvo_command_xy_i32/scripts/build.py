#!/usr/bin/env python3
"""Build int32 commanded galvo X and Y samples (nanometres) from local XYPT members.

Usage: build.py DATA_ROOT RECIPE_DIR

For every selected layer (pinned rule in xypt_member.select), stream-inflate
the trimmed member, require every text line to match
  X, Y, P, T  with each token  -?DIGITS.DDDDDD  and CRLF terminators,
convert the X and Y tokens exactly (drop the decimal point and parse the digits
as an integer: mm with 6 decimals -> nm; '-0.000000' -> 0) and write each
column as little-endian int32, one sample per layer per axis.  P (laser power)
and T (camera trigger) are validated and tallied but not emitted.  Writes
samples/<id>/<series>/L####.bin, index/<id>/samples.jsonl and
filtered/<id>/build_stats.json.
"""

import array
import collections
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xypt_member  # noqa: E402

DATASET_ID = "nist_ammt_overhang_x16_xypt_galvo_command_xy_i32"
SERIES = [("galvo_command_x_nm_i32", "x"), ("galvo_command_y_nm_i32", "y")]
TOKEN = rb"-?\d+\.\d{6}"
LINE_RE = re.compile(rb"%s, %s, %s, %s\r" % (TOKEN, TOKEN, TOKEN, TOKEN))
LINES_RE = re.compile(rb"(?:%s, %s, %s, %s\r\n)*" % (TOKEN, TOKEN, TOKEN, TOKEN))
FIELDS_RE = re.compile(rb"(%s), (%s), (%s), (%s)\r\n" % (TOKEN, TOKEN, TOKEN, TOKEN))
INT32_MIN, INT32_MAX = -2 ** 31, 2 ** 31 - 1


class BuildError(ValueError):
    pass


def exact_nm(tokens):
    """Regex-validated tokens '-?DIGITS.DDDDDD' (mm) -> exact integer nm."""
    vals = [int(t.replace(b".", b"")) for t in tokens]
    if vals and (min(vals) < INT32_MIN or max(vals) > INT32_MAX):
        raise BuildError("value outside int32 range")
    return vals


def parse_block(block, xs, ys, pcount, tcount):
    """block: complete CRLF-terminated lines."""
    if not LINES_RE.fullmatch(block):
        bad = next(ln for ln in block.split(b"\n") if ln and not LINE_RE.fullmatch(ln))
        raise BuildError("malformed XYPT line %r" % bad[:80])
    fields = FIELDS_RE.findall(block)
    if len(fields) != block.count(b"\n"):
        raise BuildError("field extraction count mismatch")
    xs.extend(exact_nm([f[0] for f in fields]))
    ys.extend(exact_nm([f[1] for f in fields]))
    pcount.update(f[2] for f in fields)
    tcount.update(f[3] for f in fields)


def decode_layer(member_bytes, row):
    xs = array.array("i")
    ys = array.array("i")
    pcount = collections.Counter()
    tcount = collections.Counter()
    rest = b""
    for chunk in xypt_member.iter_text_chunks(member_bytes, row):
        buf = rest + chunk
        cut = buf.rfind(b"\n") + 1
        if cut:
            parse_block(buf[:cut], xs, ys, pcount, tcount)
        rest = buf[cut:]
    if rest:
        raise BuildError("trailing bytes without line terminator: %r" % rest[:80])
    return {"x": xs, "y": ys}, pcount, tcount


def le_bytes(arr):
    if sys.byteorder == "little":
        return arr.tobytes()
    tmp = array.array("i", arr)
    tmp.byteswap()
    return tmp.tobytes()


def main(argv):
    data_root, recipe_dir = argv[1], argv[2]
    if array.array("i").itemsize != 4:
        raise BuildError("platform int is not 32-bit")
    rows = xypt_member.read_members(os.path.join(recipe_dir, "members.tsv"))
    selected = xypt_member.select(rows)
    member_dir = os.path.join(data_root, "downloads", DATASET_ID, "members")
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in [index_dir, filt_dir] + [os.path.join(data_root, "samples", DATASET_ID, s) for s, _ in SERIES]:
        os.makedirs(d, exist_ok=True)
    for sid, _ in SERIES:
        out_dir = os.path.join(data_root, "samples", DATASET_ID, sid)
        for name in os.listdir(out_dir):
            if name.endswith(".bin") or name.endswith(".tmp"):
                os.remove(os.path.join(out_dir, name))

    index_rows = []
    per_layer = []
    p_all = collections.Counter()
    t_all = collections.Counter()
    totals = {sid: {"samples": 0, "values": 0, "zero": 0, "repeat": 0} for sid, _ in SERIES}
    for row in selected:
        layer = int(row["layer"])
        with open(os.path.join(member_dir, "XYPT_L%04d.member" % layer), "rb") as f:
            member = f.read()
        cols, pcount, tcount = decode_layer(member, row)
        n = len(cols["x"])
        if n < 1000 or len(cols["y"]) != n:
            raise BuildError("layer %d has %d rows" % (layer, n))
        info = {"layer": layer, "rows": n,
                "p_values": {k.decode(): v for k, v in sorted(pcount.items())},
                "t_values": {k.decode(): v for k, v in sorted(tcount.items())}}
        for sid, axis in SERIES:
            vals = cols[axis]
            lo, hi = min(vals), max(vals)
            distinct = len(set(vals))
            if lo == hi or distinct < 100:
                raise BuildError("layer %d %s is constant or degenerate (distinct=%d)" % (layer, axis, distinct))
            zero = vals.count(0)
            repeat = sum(1 for a, b in zip(vals, vals[1:]) if a == b)
            raw = le_bytes(vals)
            rel = "samples/%s/%s/L%04d.bin" % (DATASET_ID, sid, layer)
            tmp = os.path.join(data_root, rel + ".tmp")
            with open(tmp, "wb") as f:
                f.write(raw)
            os.replace(tmp, os.path.join(data_root, rel))
            t = totals[sid]
            t["samples"] += 1
            t["values"] += n
            t["zero"] += zero
            t["repeat"] += repeat
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": n,
                "axis": axis,
                "layer": layer,
                "layer_parity": "odd" if layer % 2 else "even",
                "source_member": row["member_name"],
                "source_zip": row["zip_name"],
                "source_crc32": row["crc32"],
                "unit": "nm",
                "min": lo,
                "max": hi,
                "distinct_values": distinct,
                "zero_fraction": round(zero / n, 6),
                "repeat_fraction": round(repeat / (n - 1), 6),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
            info[axis] = {"min": lo, "max": hi, "distinct": distinct, "repeat_fraction": round(repeat / (n - 1), 6)}
        per_layer.append(info)
        p_all.update(pcount)
        t_all.update(tcount)
        print("layer=%d rows=%d x=[%d,%d] x_repeat=%.3f y=[%d,%d] y_repeat=%.3f"
              % (layer, n, info["x"]["min"], info["x"]["max"], info["x"]["repeat_fraction"],
                 info["y"]["min"], info["y"]["max"], info["y"]["repeat_fraction"]), flush=True)

    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    stats = {
        "dataset_id": DATASET_ID,
        "selection": {"members": 250, "unique_by_crc32": 245, "k": xypt_member.K_LAYERS,
                      "layers": [int(r["layer"]) for r in selected]},
        "series": {sid: {"sample_count": t["samples"], "total_values": t["values"],
                         "total_size_bytes": 4 * t["values"],
                         "zero_fraction": round(t["zero"] / t["values"], 6),
                         "repeat_fraction": round(t["repeat"] / (t["values"] - t["samples"]), 6)}
                   for sid, t in totals.items()},
        "p_values_all": {k.decode(): v for k, v in sorted(p_all.items())},
        "t_values_all": {k.decode(): v for k, v in sorted(t_all.items())},
        "per_layer": per_layer,
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    for sid, t in totals.items():
        print("series=%s samples=%d values=%d bytes=%d" % (sid, t["samples"], t["values"], 4 * t["values"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
