"""IMAGE RPI K0 plasmagram recipe: download planning, validation and build.

Commands
  plan      print a curl config (-K) for the byte ranges still missing in one
            day's segment store, or nothing when the store is complete
  validate  strict decode of every pinned day (download.sh's semantic check)
  build     emit trimmed Amplitude samples (+ auxiliary axes) and the index

All network I/O is done by curl in download.sh; this module only reads local
segment files written there.
"""

import argparse
import datetime
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rpi_cdf  # noqa: E402
from rpi_cdf import CDFError  # noqa: E402

DATASET_ID = "spdf_image_rpi_k0_plasmagram_echo_amplitude_u8"
BUCKET = "https://gov-nasa-hdrl-data1.s3.amazonaws.com"
VARIABLES = ["Epoch", "NumFreqs", "NumRanges", "Frequency", "Range", "Amplitude"]

NF_MAX, NR_MAX = 256, 128
REC_BYTES = NF_MAX * NR_MAX
FILL = 255                 # Amplitude FILLVAL (VALIDMIN 0, VALIDMAX 254)
AXIS_FILL = -1.0e30        # Frequency/Range FILLVAL is -1e31
FREQ_VALID = (3.0, 3000.0)  # kHz, CDF VALIDMIN/VALIDMAX of Frequency
RANGE_VALID = (0.0, 100.0)  # Re, CDF VALIDMIN/VALIDMAX of Range
MAX_FILL_SHARE = 0.5       # keep rule: at most half of the sounded extent is fill

SERIES_AMP = "rpi_k0_echo_amplitude_u8"
SERIES_FREQ = "rpi_k0_frequency_khz_f32"
SERIES_RANGE = "rpi_k0_virtual_range_re_f32"

# CDF_EPOCH: milliseconds since 0000-01-01T00:00:00 (proleptic; year 0 is leap)
EPOCH_0001_MS = 366 * 86400 * 1000.0


def data_root(repo_root, data_dir):
    return data_dir if os.path.isabs(data_dir) else os.path.join(repo_root, data_dir)


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["date", "key", "size_bytes", "etag", "last_modified", "amplitude_records"]:
            raise SystemExit(f"unexpected sources.tsv header {header}")
        for line in fh:
            d, key, size, etag, lm, nrec = line.rstrip("\n").split("\t")
            rows.append({"date": d, "key": key, "size": int(size), "etag": etag,
                         "last_modified": lm, "records": int(nrec)})
    return rows


def seg_dir(root, day):
    return os.path.join(root, "downloads", DATASET_ID, day, "seg")


def epoch_iso(ms):
    t = datetime.datetime(1, 1, 1) + datetime.timedelta(milliseconds=ms - EPOCH_0001_MS)
    return t.isoformat(timespec="milliseconds")


# ---------------------------------------------------------------------------
# plan

def finalize_parts(sdir):
    """Promote complete curl .part outputs, delete incomplete ones."""
    if not os.path.isdir(sdir):
        return
    for name in os.listdir(sdir):
        if not name.endswith(".bin.part"):
            continue
        p = os.path.join(sdir, name)
        m = rpi_cdf.SEG_RE.match(name[:-5])
        if m and os.path.getsize(p) == int(m.group(2)):
            os.replace(p, p[:-5])
        else:
            os.remove(p)


def cmd_plan(args):
    root = data_root(args.repo_root, args.data_dir)
    src = {r["date"]: r for r in read_sources(args.sources)}[args.day]
    sdir = seg_dir(root, args.day)
    os.makedirs(sdir, exist_ok=True)
    finalize_parts(sdir)
    miss = rpi_cdf.plan_missing(sdir, src["size"], VARIABLES)
    url = f"{BUCKET}/{src['key']}"
    lines = []
    for off, n in miss:
        lines += [f'url = "{url}"', f'range = "{off}-{off + n - 1}"',
                  f'output = "{sdir}/{off}-{n}.bin.part"', "next"]
    if lines:
        sys.stdout.write("\n".join(lines[:-1]) + "\n")
    sys.stderr.write(f"plan {args.day}: {len(miss)} ranges, {sum(n for _, n in miss)} bytes missing\n")


# ---------------------------------------------------------------------------
# strict decode of one day

class Day:
    pass


def decode_day(root, src):
    try:
        return _decode_day(root, src)
    except CDFError as exc:
        raise CDFError(f"{src['date']}: {exc}") from None


def _decode_day(root, src):
    sdir = seg_dir(root, src["date"])
    store = rpi_cdf.SegmentStore(sdir, src["size"])
    w = rpi_cdf.CDFWalker(store)
    w.read_header()
    z = w.zvars
    amp = z.get("Amplitude")
    if amp is None:
        raise CDFError("no Amplitude")
    checks = [
        ("Amplitude", 11, (NF_MAX, NR_MAX)), ("NumFreqs", 2, ()), ("NumRanges", 11, ()),
        ("Frequency", 44, (NF_MAX,)), ("Range", 44, (NR_MAX,)), ("Epoch", 31, ()),
    ]
    for name, dt, dims in checks:
        v = z.get(name)
        if v is None:
            raise CDFError(f"missing zVariable {name}")
        if v.data_type != dt or tuple(v.dims) != dims or v.num_elems != 1:
            raise CDFError(f"{name}: unexpected type/dims {v.data_type} {v.dims} {v.num_elems}")
        if any(x == 0 for x in v.dim_varys):
            raise CDFError(f"{name}: non-varying dimension")
        if v.max_rec != amp.max_rec:
            raise CDFError(f"{name}: MaxRec {v.max_rec} != Amplitude MaxRec {amp.max_rec}")
    n = amp.max_rec + 1
    if n != src["records"]:
        raise CDFError(f"Amplitude has {n} records, sources.tsv pins {src['records']}")
    d = Day()
    d.n = n
    d.version = w.version
    d.amp, _ = w.read_raw("Amplitude")
    d.nf = w.read_values("NumFreqs")
    d.nr = w.read_values("NumRanges")
    d.freq = w.read_values("Frequency")
    d.rng = w.read_values("Range")
    d.epoch = w.read_values("Epoch")
    d.seg_bytes = store.total_bytes()
    return d


def trim(rec, nf, nr):
    """Frequency-major trimmed extent: first nf rows, first nr columns."""
    return b"".join(rec[k * NR_MAX:k * NR_MAX + nr] for k in range(nf))


def outside_extent_ok(rec, nf, nr):
    """True when every byte outside rows<nf, cols<nr is the fill code."""
    pad_row = bytes([FILL]) * (NR_MAX - nr)
    for k in range(nf):
        if rec[k * NR_MAX + nr:(k + 1) * NR_MAX] != pad_row:
            return False
    tail = rec[nf * NR_MAX:]
    return tail.count(FILL) == len(tail)


def classify(day, i):
    """Return (decision, trimmed_bytes_or_None, freq, rng)."""
    nf, nr = day.nf[i], day.nr[i]
    rec = day.amp[i * REC_BYTES:(i + 1) * REC_BYTES]
    if not (1 <= nf <= NF_MAX and 1 <= nr <= NR_MAX):
        return "bad_extent", None, None, None
    if not outside_extent_ok(rec, nf, nr):
        raise CDFError(f"record {i}: non-fill bytes outside NumFreqs x NumRanges = {nf} x {nr}")
    freq = day.freq[i * NF_MAX:i * NF_MAX + nf]
    rng = day.rng[i * NR_MAX:i * NR_MAX + nr]
    if any(not (FREQ_VALID[0] <= f <= FREQ_VALID[1]) for f in freq) or \
       any(not (RANGE_VALID[0] <= r <= RANGE_VALID[1]) for r in rng):
        return "axis_fill_or_invalid", None, None, None
    t = trim(rec, nf, nr)
    if t.count(FILL) > MAX_FILL_SHARE * len(t):
        return "mostly_fill", None, None, None
    if t.count(t[0]) == len(t):
        return "constant", None, None, None
    return "kept", t, freq, rng


def cmd_validate(args):
    root = data_root(args.repo_root, args.data_dir)
    total = 0
    for src in read_sources(args.sources):
        d = decode_day(root, src)
        for i in range(d.n):
            try:
                classify(d, i)
            except CDFError as exc:
                raise CDFError(f"{src['date']}: {exc}") from None
        total += d.n
        print(f"validated {src['date']} records={d.n} segment_bytes={d.seg_bytes} cdf={d.version}")
    print(f"validated all days records={total}")


# ---------------------------------------------------------------------------
# build

def f32le(vals):
    return struct.pack("<%df" % len(vals), *vals)


def cmd_build(args):
    root = data_root(args.repo_root, args.data_dir)
    sources = read_sources(args.sources)
    sample_root = os.path.join(root, "samples", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for sid in (SERIES_AMP, SERIES_FREQ, SERIES_RANGE):
        p = os.path.join(sample_root, sid)
        os.makedirs(p, exist_ok=True)
        for name in os.listdir(p):
            os.remove(os.path.join(p, name))
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    idx = open(os.path.join(index_dir, "samples.jsonl.tmp"), "w", encoding="utf-8")
    sel = open(os.path.join(filt_dir, "selection.tsv.tmp"), "w", encoding="utf-8")
    sel.write("date\trecord\tepoch\tnum_freqs\tnum_ranges\tfill_count\tdecision\n")
    decisions = {}
    hist = [0] * 256
    per_series = {s: [0, 0] for s in (SERIES_AMP, SERIES_FREQ, SERIES_RANGE)}
    amp_sizes = []
    seen = {}
    dup = 0
    for src in sources:
        d = decode_day(root, src)
        kept_day = 0
        for i in range(d.n):
            try:
                decision, t, freq, rng = classify(d, i)
            except CDFError as exc:
                raise CDFError(f"{src['date']}: {exc}") from None
            decisions[decision] = decisions.get(decision, 0) + 1
            nf, nr = d.nf[i], d.nr[i]
            rec = d.amp[i * REC_BYTES:(i + 1) * REC_BYTES]
            fill_count = trim(rec, nf, nr).count(FILL) if decision != "bad_extent" else -1
            ep = epoch_iso(d.epoch[i])
            sel.write(f"{src['date']}\t{i}\t{ep}\t{nf}\t{nr}\t{fill_count}\t{decision}\n")
            if decision != "kept":
                continue
            kept_day += 1
            stem = f"{src['date']}_r{i:04d}"
            sha = hashlib.sha256(t).hexdigest()
            if sha in seen:
                dup += 1
            seen.setdefault(sha, stem)
            counts = [0] * 256
            for b in t:
                counts[b] += 1
            for k in range(256):
                hist[k] += counts[k]
            valid = [k for k in range(255) if counts[k]]
            outs = [
                (SERIES_AMP, stem + ".u8", t, "uint", 8, nf * nr),
                (SERIES_FREQ, stem + ".f32", f32le(freq), "float", 32, nf),
                (SERIES_RANGE, stem + ".f32", f32le(rng), "float", 32, nr),
            ]
            for sid, fname, payload, kind, bits, count in outs:
                rel = f"samples/{DATASET_ID}/{sid}/{fname}"
                with open(os.path.join(root, rel), "wb") as fh:
                    fh.write(payload)
                row = {
                    "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                    "numeric_kind": kind, "bit_width": bits, "endianness": "little",
                    "element_size_bytes": bits // 8, "sample_size_bytes": len(payload),
                    "value_count": count, "source_key": src["key"], "source_date": src["date"],
                    "record_index": i, "epoch": ep, "shape": [nf, nr] if sid == SERIES_AMP else [count],
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                if sid == SERIES_AMP:
                    row.update({
                        "sample_axes": ["frequency", "virtual_range"],
                        "min_valid": min(valid) if valid else None,
                        "max_valid": max(valid) if valid else None,
                        "min": min(t), "max": max(t),
                        "fill_count": counts[FILL], "zero_count": counts[0],
                        "distinct": sum(1 for c in counts if c),
                    })
                else:
                    vals = struct.unpack("<%df" % count, payload)
                    row.update({"min": min(vals), "max": max(vals)})
                idx.write(json.dumps(row, sort_keys=True) + "\n")
                per_series[sid][0] += 1
                per_series[sid][1] += len(payload)
            amp_sizes.append(nf * nr)
        print(f"[build] {src['date']} records={d.n} kept={kept_day}", flush=True)
    idx.close()
    sel.close()
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    os.replace(os.path.join(filt_dir, "selection.tsv.tmp"), os.path.join(filt_dir, "selection.tsv"))
    amp_sizes.sort()
    total = sum(hist)
    stats = {
        "days": len(sources),
        "records_total": sum(decisions.values()),
        "decisions": decisions,
        "series": {s: {"sample_count": c, "total_size_bytes": b} for s, (c, b) in per_series.items()},
        "amplitude_values": total,
        "amplitude_median_values": amp_sizes[len(amp_sizes) // 2] if amp_sizes else 0,
        "amplitude_min_values": amp_sizes[0] if amp_sizes else 0,
        "amplitude_max_values": amp_sizes[-1] if amp_sizes else 0,
        "amplitude_size_quantiles": {str(q): amp_sizes[int(q * (len(amp_sizes) - 1))]
                                     for q in (0.01, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99)} if amp_sizes else {},
        "samples_below_1000_values": sum(1 for s in amp_sizes if s < 1000),
        "fill_share": hist[FILL] / total if total else 0,
        "zero_share": hist[0] / total if total else 0,
        "modal_code": max(range(256), key=lambda k: hist[k]),
        "modal_share": max(hist) / total if total else 0,
        "distinct_codes": sum(1 for c in hist if c),
        "duplicate_amplitude_samples": dup,
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps(stats, indent=2, sort_keys=True))
    if not amp_sizes:
        raise SystemExit("no samples kept")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "validate", "build"])
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--day")
    args = ap.parse_args()
    try:
        {"plan": cmd_plan, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)
    except CDFError as exc:
        raise SystemExit(f"CDF error: {exc}")


if __name__ == "__main__":
    main()
