"""Download helpers and build for darts_selene_lrs_wfc_ey_spectrum_codes_i8.

  accept    : promote fetched .part files that have the pinned size and the
              CDF 2.6 uncompressed magic; discard anything else
  plan      : print a curl -K config for pinned files not yet accepted
  validate  : strictly decode every pinned file, write validation.tsv and
              SHA256SUMS (download.sh's last step)
  build     : emit one raw int8 sample per kept file + selection.tsv + index

Network I/O is done by download.sh with curl; this script never fetches.
"""

import argparse
import collections
import datetime
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdf2 import CDF2, CDFError, CDFUnsupported  # noqa: E402

DATASET_ID = "darts_selene_lrs_wfc_ey_spectrum_codes_i8"
SERIES_ID = "selene_lrs_wfc_ey_mode30_gain24_i8"
BASE = "https://data.darts.isas.jaxa.jp/pub/pds3/sln-l-lrs-4-wfc-spectrum-v1.0"
MAGIC = bytes.fromhex("cdf260020000ffff")
NBINS = 351
KEEP_MODE = 30      # 0x1E: channel Y (0b10), both bands (0b11), FFT (0b01)
KEEP_GAIN = 24      # 0x18: the dominant Mode-30 gain state
POSTGAP_ERROR = 32  # VAR_NOTE "32: PDC-TI error"
VALID_MIN, VALID_MAX, FILLVAL = -80, 80, -100
MIN_ROWS = 50
MAX_MODAL_SHARE = 0.80
FREQ_SHA256 = "d77926a5425ffd9040b8c536f3fb8ab6c3a6b6ab444675c00e88574d9686b792"
SKIP_FATAL_FRACTION = 0.02
EPOCH_YEAR0_MS = 366 * 86400000  # CDF_EPOCH counts ms from 0000-01-01 (leap year)


def paths(args):
    root = args.repo_root
    dd = args.data_dir if os.path.isabs(args.data_dir) else os.path.join(root, args.data_dir)
    return {
        "data": dd,
        "dl": os.path.join(dd, "downloads", DATASET_ID),
        "filtered": os.path.join(dd, "filtered", DATASET_ID),
        "samples": os.path.join(dd, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(dd, "index", DATASET_ID),
    }


def load_sources(path):
    rows = []
    with open(path) as f:
        head = f.readline().rstrip("\n").split("\t")
        if head != ["day", "file", "size_bytes"]:
            sys.exit(f"bad sources.tsv header {head}")
        for line in f:
            d, fn, sz = line.rstrip("\n").split("\t")
            rows.append((d, fn, int(sz)))
    return rows


def epoch_iso(ms):
    t = datetime.datetime(1, 1, 1) + datetime.timedelta(milliseconds=ms - EPOCH_YEAR0_MS)
    return t.strftime("%Y-%m-%dT%H:%M:%S")


# -- strict structure checks ---------------------------------------------
def check_structure(c):
    """Raise CDFError if the file does not have the expected WFC layout."""
    want = {"Ex": (1, [351]), "Ey": (1, [351]), "Frequency": (44, [351]),
            "Epoch": (31, []), "PDC-TI": (12, [3]), "Mode": (11, []),
            "Gain": (11, []), "PostGap": (11, [])}
    if set(c.zvars) != set(want):
        raise CDFError(f"unexpected variable set {sorted(c.zvars)}")
    for name, (dt, dims) in want.items():
        v = c.zvars[name]
        if v["dtype"] != dt or v["dims"] != dims:
            raise CDFError(f"{name}: dtype {v['dtype']} dims {v['dims']}, expected {dt} {dims}")
    if c.encoding != 6 or not c.row_major:
        raise CDFError(f"encoding {c.encoding} row_major {c.row_major}")
    a = c.var_attrs("Ey")
    if (a.get("FILLVAL"), a.get("VALIDMIN"), a.get("VALIDMAX"), a.get("UNITS"),
            a.get("DEPEND_1")) != (FILLVAL, VALID_MIN, VALID_MAX, "dB", "Frequency"):
        raise CDFError(f"Ey attributes changed: {a}")
    fr, _ = c.records("Frequency")
    if list(fr) != [0] or hashlib.sha256(fr[0]).hexdigest() != FREQ_SHA256:
        raise CDFError("Frequency grid differs from the pinned 351-bin grid")


def to_i8(b):
    return [x - 256 if x > 127 else x for x in b]


def extract(c):
    """Apply the keep rule. Returns (kept [(recnum, bytes)], counts, epochs)."""
    ey, rec = c.records("Ey")
    if rec != NBINS:
        raise CDFError(f"Ey record size {rec}")
    mode = c.scalar_records("Mode")
    gain = c.scalar_records("Gain")
    pg = c.scalar_records("PostGap")
    ep = c.scalar_records("Epoch")
    cnt = collections.Counter()
    kept = []
    epochs = []
    for r in sorted(ey):
        cnt["ey_records"] += 1
        if r not in mode or r not in gain or r not in pg or r not in ep:
            cnt["missing_aux"] += 1
            continue
        if mode[r] != KEEP_MODE or gain[r] != KEEP_GAIN:
            cnt["other_state"] += 1
            continue
        if pg[r] == POSTGAP_ERROR:
            cnt["postgap_error"] += 1
            continue
        v = to_i8(ey[r])
        if min(v) < VALID_MIN or max(v) > VALID_MAX:
            cnt["out_of_valid_range"] += 1
            continue
        cnt["kept"] += 1
        kept.append((r, ey[r]))
        epochs.append(ep[r])
    return kept, cnt, epochs


def open_cdf(path):
    with open(path, "rb") as f:
        return CDF2(f.read())


# -- download helpers -----------------------------------------------------
def cmd_accept(args):
    p = paths(args)
    pinned = {fn: (d, sz) for d, fn, sz in load_sources(args.sources)}
    for dirpath, _, files in os.walk(p["dl"]):
        for name in files:
            full = os.path.join(dirpath, name)
            if name.endswith(".cdf.part"):
                fn = name[:-5]
                ok = False
                if fn in pinned and os.path.getsize(full) == pinned[fn][1]:
                    with open(full, "rb") as f:
                        ok = f.read(8) == MAGIC
                if ok:
                    os.replace(full, full[:-5])
                else:
                    print(f"discard {name} ({os.path.getsize(full)} bytes)")
                    os.remove(full)
            elif name.endswith(".cdf"):
                if name not in pinned or os.path.getsize(full) != pinned[name][1]:
                    print(f"discard unexpected/mis-sized {name}")
                    os.remove(full)


def cmd_plan(args):
    p = paths(args)
    n = 0
    for d, fn, sz in load_sources(args.sources):
        out = os.path.join(p["dl"], d, fn)
        if os.path.exists(out):
            continue
        os.makedirs(os.path.dirname(out), exist_ok=True)
        print(f'url = "{BASE}/{d}/data/{fn}"\noutput = "{out}.part"')
        n += 1
        if n >= args.limit:
            break


def cmd_validate(args):
    p = paths(args)
    src = load_sources(args.sources)
    rows = []
    sums = []
    skipped = 0
    for d, fn, sz in src:
        full = os.path.join(p["dl"], d, fn)
        with open(full, "rb") as f:
            data = f.read()
        if len(data) != sz or data[:8] != MAGIC:
            sys.exit(f"{fn}: size/magic mismatch")
        sums.append(f"{hashlib.sha256(data).hexdigest()}  {d}/{fn}")
        try:
            c = CDF2(data)
            check_structure(c)
            kept, cnt, _ = extract(c)
            rows.append((d, fn, "ok", "", cnt["ey_records"], cnt["kept"]))
        except CDFUnsupported as e:
            skipped += 1
            rows.append((d, fn, "skip", str(e), 0, 0))
    if skipped > SKIP_FATAL_FRACTION * len(src):
        sys.exit(f"{skipped} of {len(src)} files use refused CDF features")
    with open(os.path.join(p["dl"], "validation.tsv"), "w") as f:
        f.write("day\tfile\tstatus\treason\tey_records\tkeep_rows\n")
        for r in rows:
            f.write("\t".join(map(str, r)) + "\n")
    with open(os.path.join(p["dl"], "SHA256SUMS"), "w") as f:
        f.write("\n".join(sums) + "\n")
    print(f"validated {len(src)} files, skipped {skipped}, "
          f"files with >= {MIN_ROWS} keep rows: {sum(1 for r in rows if r[5] >= MIN_ROWS)}")


# -- build ---------------------------------------------------------------
def cmd_build(args):
    p = paths(args)
    src = load_sources(args.sources)
    for k in ("filtered", "samples", "index"):
        os.makedirs(p[k], exist_ok=True)
    for old in os.listdir(p["samples"]):
        if old.endswith(".i8"):
            os.remove(os.path.join(p["samples"], old))
    status = {}
    with open(os.path.join(p["dl"], "validation.tsv")) as f:
        next(f)
        for line in f:
            parts = line.rstrip("\n").split("\t")
            status[parts[1]] = parts[2]
    cols = ["day", "file", "decision", "ey_records", "missing_aux", "other_state",
            "postgap_error", "out_of_valid_range", "kept"]
    sel = ["\t".join(cols)]
    index = []
    totals = collections.Counter()
    decisions = collections.Counter()
    for d, fn, sz in src:
        full = os.path.join(p["dl"], d, fn)
        if status.get(fn) != "ok":
            decision = "refused_cdf_feature"
            cnt = collections.Counter()
        else:
            c = open_cdf(full)
            check_structure(c)
            kept, cnt, epochs = extract(c)
            totals.update(cnt)
            payload = b"".join(b for _, b in kept)
            decision = "kept"
            if cnt["kept"] == 0:
                decision = "no_rows"
            elif cnt["kept"] < MIN_ROWS:
                decision = "few_rows"
            else:
                mc = collections.Counter(payload).most_common(1)[0][1]
                if mc >= MAX_MODAL_SHARE * len(payload):
                    decision = "dominant_value"
            if decision == "kept":
                stem = fn[len("LRS_WFC_V010_"):-len("0000.cdf")]
                out = os.path.join(p["samples"], f"{stem}.i8")
                with open(out, "wb") as f:
                    f.write(payload)
                vals = to_i8(payload)
                index.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": os.path.relpath(out, p["data"]),
                    "numeric_kind": "int",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(payload),
                    "value_count": len(payload),
                    "rows": cnt["kept"],
                    "cols": NBINS,
                    "shape": [cnt["kept"], NBINS],
                    "source_file": f"{d}/{fn}",
                    "first_record": kept[0][0],
                    "last_record": kept[-1][0],
                    "start_time": epoch_iso(epochs[0]),
                    "end_time": epoch_iso(epochs[-1]),
                    "min": min(vals),
                    "max": max(vals),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                })
        decisions[decision] += 1
        sel.append("\t".join([d, fn, decision] + [str(cnt[k]) for k in cols[3:]]))
    with open(os.path.join(p["filtered"], "selection.tsv"), "w") as f:
        f.write("\n".join(sel) + "\n")
    with open(os.path.join(p["index"], "samples.jsonl"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    vc = sorted(r["value_count"] for r in index)
    print(f"files {len(src)} decisions {dict(decisions)}")
    print(f"row counts {dict(totals)}")
    if not index:
        sys.exit("no samples emitted")
    print(f"samples {len(index)} bytes {sum(vc)} median values {vc[len(vc) // 2]} "
          f"min {vc[0]} max {vc[-1]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["accept", "plan", "validate", "build"])
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources", required=True)
    ap.add_argument("--limit", type=int, default=200)
    args = ap.parse_args()
    {"accept": cmd_accept, "plan": cmd_plan, "validate": cmd_validate,
     "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
