"""Download planning/validation and build for
darts_akebono_pws_spw_n2_topside_ionogram_rx_i8 (pure standard library).

  plan     -> print a curl config for pinned files not yet accepted locally
  accept   -> check every fetched .part (exact size, CDF v3 magic) and rename it
  validate -> strict decode of every pinned file; writes SHA256SUMS and
              downloads/<id>/validation.tsv (ok | skip:<reason>)
  build    -> samples/<id>/akebono_spw_n2_rx_i8/<YYYYMMDD_hhmmss>.i8,
              filtered/<id>/selection.tsv, index/<id>/samples.jsonl
"""

import argparse
import collections
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from akebono_cdf import CDF, CDFError, CDFUnsupported  # noqa: E402

DATASET_ID = "darts_akebono_pws_spw_n2_topside_ionogram_rx_i8"
SERIES_ID = "akebono_spw_n2_rx_i8"
BASE = "https://data.darts.isas.jaxa.jp/pub/akebono/pws/SPW"
FILE_SIZE = 73055
NREC = 256
NDELAY = 128
NVAL = NREC * NDELAY
KEEP_GAIN = -20
NULL_CODE = 0
MAX_NULL_FRACTION = 0.25
MAX_MODAL_FRACTION = 0.80
CEILING = 75
LATTICE = set(range(0, 81, 5))
MAX_SKIP_FRACTION = 0.02
JUMP_DB = 25          # adjacent-delay jump that counts as "big"
MAX_BIG_JUMPS = 1000  # more big jumps than this -> corrupted telemetry frame
F_FIRST, F_LAST = 890000.0, 20468.75


def paths(a):
    root = a.data_dir if os.path.isabs(a.data_dir) else os.path.join(a.repo_root, a.data_dir)
    return {
        "root": root,
        "dl": os.path.join(root, "downloads", DATASET_ID),
        "filtered": os.path.join(root, "filtered", DATASET_ID),
        "samples": os.path.join(root, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(root, "index", DATASET_ID),
    }


def read_sources(path):
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["year", "day", "file", "size_bytes", "gain_db"]:
            sys.exit(f"unexpected sources.tsv header {header}")
        for line in fh:
            y, d, name, size, gain = line.rstrip("\n").split("\t")
            if int(size) != FILE_SIZE or int(gain) != KEEP_GAIN:
                sys.exit(f"bad sources row {line!r}")
            if not (name.startswith(f"ak_h1_pws_spw_{d}_") and name.endswith("_n2_v01.cdf")
                    and d.startswith(y)):
                sys.exit(f"bad sources row {line!r}")
            rows.append((y, d, name))
    if len({r[2] for r in rows}) != len(rows):
        sys.exit("duplicate files in sources.tsv")
    return rows


def local_path(p, d, name):
    return os.path.join(p["dl"], d, name)


def magic_ok(blob):
    return len(blob) >= 8 and blob[:8] == bytes.fromhex("cdf300010000ffff")


# ---------------------------------------------------------------- download
def cmd_plan(a):
    p = paths(a)
    n = 0
    for y, d, name in read_sources(a.sources):
        if os.path.exists(local_path(p, d, name)):
            continue
        os.makedirs(os.path.join(p["dl"], d), exist_ok=True)
        print(f'url = "{BASE}/{y}/{d}/{name}"')
        print(f'output = "{local_path(p, d, name)}.part"')
        n += 1
        if a.limit and n >= a.limit:
            break


def cmd_accept(a):
    p = paths(a)
    acc = rej = 0
    for y, d, name in read_sources(a.sources):
        part = local_path(p, d, name) + ".part"
        if not os.path.exists(part):
            continue
        with open(part, "rb") as fh:
            blob = fh.read()
        if len(blob) == FILE_SIZE and magic_ok(blob):
            os.replace(part, local_path(p, d, name))
            acc += 1
        else:
            head = blob[:64]
            print(f"reject {d}/{name}: size={len(blob)} head={head!r}", file=sys.stderr)
            os.remove(part)
            rej += 1
    print(f"accepted={acc} rejected={rej}")


def decode(blob):
    """Strict decode of one n2 file -> (rx bytes, gains). Raises CDFError."""
    if len(blob) != FILE_SIZE:
        raise CDFError(f"size {len(blob)} != {FILE_SIZE}")
    c = CDF(blob)
    v = c.zvars.get("RX")
    if v is None:
        raise CDFError("no RX variable")
    if v["dtype"] != 1 or v["dims"] != [NDELAY] or v["maxrec"] != NREC - 1 or v["num_elems"] != 1:
        raise CDFError(f"RX shape dtype={v['dtype']} dims={v['dims']} maxrec={v['maxrec']}")
    rx, recsz = c.read_var("RX")
    if recsz != NDELAY or len(rx) != NVAL:
        raise CDFError(f"RX has {len(rx)} bytes")
    g = c.zvars.get("Gain")
    if g is None or g["dtype"] != 1 or g["maxrec"] != NREC - 1 or g["dims"] != []:
        raise CDFError("Gain variable missing or wrong shape")
    gains = c.values("Gain")
    f = c.zvars.get("Frequency")
    if f is None or f["dtype"] != 21 or f["maxrec"] != NREC - 1:
        raise CDFError("Frequency variable missing or wrong shape")
    freq = c.values("Frequency")
    if freq[0] != F_FIRST or freq[-1] != F_LAST or any(
            freq[i] <= freq[i + 1] for i in range(NREC - 1)):
        raise CDFError(f"Frequency sweep {freq[0]}..{freq[-1]} is not the n2 890-20.47 kHz sweep")
    return rx, gains


def cmd_validate(a):
    p = paths(a)
    rows = read_sources(a.sources)
    sums = []
    out = []
    skips = 0
    for y, d, name in rows:
        fp = local_path(p, d, name)
        if not os.path.exists(fp):
            sys.exit(f"missing download {fp}")
        blob = open(fp, "rb").read()
        if len(blob) != FILE_SIZE or not magic_ok(blob):
            sys.exit(f"{fp}: invalid payload (size {len(blob)}, head {blob[:8].hex()})")
        sums.append(f"{hashlib.sha256(blob).hexdigest()}  {d}/{name}")
        try:
            rx, gains = decode(blob)
            status = "ok"
        except CDFUnsupported as e:
            status = f"skip:unsupported:{e}"
        except CDFError as e:
            sys.exit(f"{fp}: structural decode failure: {e}")
        if status == "ok" and set(gains) != {KEEP_GAIN}:
            status = f"skip:gain:{sorted(set(gains))}"
        if status != "ok":
            skips += 1
            print(f"{d}/{name}: {status}", file=sys.stderr)
        out.append(f"{d}\t{name}\t{status}")
    if skips > MAX_SKIP_FRACTION * len(rows):
        sys.exit(f"{skips} of {len(rows)} files skipped (> {MAX_SKIP_FRACTION:.0%})")
    with open(os.path.join(p["dl"], "SHA256SUMS"), "w") as fh:
        fh.write("\n".join(sums) + "\n")
    with open(os.path.join(p["dl"], "validation.tsv"), "w") as fh:
        fh.write("day\tfile\tstatus\n" + "\n".join(out) + "\n")
    print(f"validated files={len(rows)} skipped={skips}")


# ------------------------------------------------------------------- build
def big_jump_pairs(vals):
    """Count adjacent echo-delay pairs (j, j+1), j = 1..126 (delay-0 transmitter
    pulse column skipped), both non-null, with |difference| >= JUMP_DB."""
    n = 0
    for r in range(NREC):
        row = vals[r * NDELAY + 1:(r + 1) * NDELAY]
        for a, b in zip(row, row[1:]):
            if a != NULL_CODE and b != NULL_CODE and abs(a - b) >= JUMP_DB:
                n += 1
    return n


def keep_rule(rx):
    """Return (decision, stats) for one sounding's 32,768 RX values."""
    vals = struct.unpack(f"{NVAL}b", rx)
    cnt = collections.Counter(vals)
    off = sorted(k for k in cnt if k not in LATTICE)
    if off:
        raise CDFError(f"RX values off the 5-dB lattice 0..80: {off}")
    stats = {
        "min": min(cnt), "max": max(cnt), "distinct": len(cnt),
        "null_cells": cnt.get(NULL_CODE, 0), "ceiling75_cells": cnt.get(CEILING, 0),
        "modal_fraction": max(cnt.values()) / NVAL,
        "big_jump_pairs": big_jump_pairs(vals),
    }
    if stats["null_cells"] > MAX_NULL_FRACTION * NVAL:
        return "drop:mostly_null", stats
    if stats["modal_fraction"] >= MAX_MODAL_FRACTION:
        return "drop:dominant_value", stats
    if len(cnt) < 2:
        return "drop:constant", stats
    if stats["big_jump_pairs"] > MAX_BIG_JUMPS:
        return "drop:corrupt_frame", stats
    return "keep", stats


def cmd_build(a):
    p = paths(a)
    rows = read_sources(a.sources)
    vpath = os.path.join(p["dl"], "validation.tsv")
    status = {}
    with open(vpath) as fh:
        fh.readline()
        for line in fh:
            d, name, st = line.rstrip("\n").split("\t", 2)
            status[name] = st
    for dname in (p["samples"], p["filtered"], p["index"]):
        os.makedirs(dname, exist_ok=True)
    for old in os.listdir(p["samples"]):
        if old.endswith(".i8"):
            os.remove(os.path.join(p["samples"], old))
    index = []
    sel = ["day\tfile\tdecision\tnull_cells\tceiling75_cells\tmodal_fraction\tdistinct\tbig_jump_pairs"]
    decisions = collections.Counter()
    for y, d, name in rows:
        st = status.get(name)
        if st is None:
            sys.exit(f"{name} missing from validation.tsv (re-run download.sh)")
        if st != "ok":
            decisions[st.split(":")[0] + ":" + st.split(":")[1]] += 1
            sel.append(f"{d}\t{name}\t{st}\t\t\t\t\t")
            continue
        blob = open(local_path(p, d, name), "rb").read()
        rx, gains = decode(blob)
        if set(gains) != {KEEP_GAIN}:
            sys.exit(f"{name}: gain changed since validation")
        decision, s = keep_rule(rx)
        decisions[decision] += 1
        sel.append(f"{d}\t{name}\t{decision}\t{s['null_cells']}\t{s['ceiling75_cells']}"
                   f"\t{s['modal_fraction']:.6f}\t{s['distinct']}\t{s['big_jump_pairs']}")
        if decision != "keep":
            continue
        stem = name[len("ak_h1_pws_spw_"):-len("_n2_v01.cdf")]
        out = os.path.join(p["samples"], stem + ".i8")
        with open(out, "wb") as fh:
            fh.write(rx)  # CDF_INT1 bytes == int8 two's complement, byte order moot
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, p["root"]),
            "numeric_kind": "int", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": NVAL, "value_count": NVAL,
            "shape": [NREC, NDELAY], "axes": ["frequency_step", "echo_delay"],
            "source_file": f"{y}/{d}/{name}", "gain_db": KEEP_GAIN,
            "min": s["min"], "max": s["max"], "distinct": s["distinct"],
            "null_cells": s["null_cells"], "ceiling75_cells": s["ceiling75_cells"],
            "modal_fraction": round(s["modal_fraction"], 6),
            "big_jump_pairs": s["big_jump_pairs"],
            "sha256": hashlib.sha256(rx).hexdigest(),
        })
    with open(os.path.join(p["filtered"], "selection.tsv"), "w") as fh:
        fh.write("\n".join(sel) + "\n")
    with open(os.path.join(p["index"], "samples.jsonl"), "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = len(index) * NVAL
    print(f"decisions={dict(decisions)}")
    print(f"samples={len(index)} total_bytes={total}")
    if not index:
        sys.exit("no samples kept")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "accept", "validate", "build"])
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    {"plan": cmd_plan, "accept": cmd_accept, "validate": cmd_validate, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
