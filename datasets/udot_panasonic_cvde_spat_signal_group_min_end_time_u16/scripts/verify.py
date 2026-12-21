"""Independent verification of the SPaT minEndTime samples.

Usage: verify.py <DATA_ROOT> <RECIPE_DIR> [--quick]

Re-derives every intersection-day from the local shards WITHOUT the csv or
json modules: the decompressed CSV text is tiled with a quoted-record regex
(each record must start exactly where the previous one ended), doubled quotes
are undone by hand, and each MovementState is located by splitting the JSON
text on its "signalGroup" key; minEndTime is read with a regex and the
"timing"-absent case is mapped to 36001. The same drop policy (degenerate,
then >= 85 % equal twin in ascending group order) is re-implemented here and
the expected sample set and bytes are compared with the emitted files. Also
checks SHA-256 of the downloads, the index, stored-uint16 min/max, value
domain (0..35999 or 36001), non-degeneracy and manifest totals.
--quick skips the shard re-derivation.
"""
import gzip
import hashlib
import json
import multiprocessing
import os
import re
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402

REC_RE = re.compile(r'"([^"]*)","([^"]*)","((?:[^"]+|"")*)"\r?\n')
SG_SPLIT_RE = re.compile(r'"signalGroup"\s*:\s*(\d+)')
MIN_RE = re.compile(r'"minEndTime"\s*:\s*(-?\d+)')
STATE_RE = re.compile(r'"eventState"\s*:\s*"([^"]*)"')
HEADER = '"tmstp_utc","msg_id","intersection_states"\n'


class VerifyError(Exception):
    pass


def parse_states(text):
    """Return list of 8 values indexed by signal group 1..8."""
    parts = SG_SPLIT_RE.split(text)
    # parts = [prefix, sg1, chunk1, sg2, chunk2, ...]
    vals = {}
    for i in range(1, len(parts), 2):
        sg = int(parts[i])
        chunk = parts[i + 1]
        if sg in vals:
            raise VerifyError(f"duplicate signalGroup {sg}")
        if len(STATE_RE.findall(chunk)) != 1:
            raise VerifyError(f"signalGroup {sg}: not exactly one eventState")
        mins = MIN_RE.findall(chunk)
        if '"timing"' not in chunk:
            if mins:
                raise VerifyError(f"signalGroup {sg}: minEndTime without timing")
            vals[sg] = pins.UNAVAILABLE
            continue
        if len(mins) != 1:
            raise VerifyError(f"signalGroup {sg}: {len(mins)} minEndTime keys")
        v = int(mins[0])
        if not (0 <= v <= pins.TIMEMARK_MAX or v == pins.UNAVAILABLE):
            raise VerifyError(f"signalGroup {sg}: minEndTime {v} out of domain")
        vals[sg] = v
    if sorted(vals) != list(pins.SIGNAL_GROUPS):
        raise VerifyError(f"signal groups {sorted(vals)}")
    return [vals[g] for g in pins.SIGNAL_GROUPS]


def parse_shard_text(text):
    if not text.startswith(HEADER):
        raise VerifyError("bad header")
    pos = len(HEADER)
    for m in REC_RE.finditer(text, pos):
        if m.start() != pos:
            raise VerifyError(f"untiled CSV text at offset {pos}")
        pos = m.end()
        yield m.group(1), m.group(2), parse_states(m.group(3).replace('""', '"'))
    if pos != len(text):
        raise VerifyError(f"trailing unparsed CSV text at offset {pos}")


def rederive_day(task):
    iid, day, paths, want = task
    cols = [[] for _ in pins.SIGNAL_GROUPS]
    prev = ""
    rows = 0
    ids = set()
    for path, n_hour in paths:
        with open(path, "rb") as f:
            text = gzip.decompress(f.read()).decode("utf-8")
        got = 0
        for ts, mid, vals in parse_shard_text(text):
            if ts < prev or ts[:10] != day:
                raise VerifyError(f"{iid} {day}: order/day violation at {ts}")
            if mid in ids:
                raise VerifyError(f"{iid} {day}: duplicate msg_id {mid}")
            ids.add(mid)
            prev = ts
            for c, v in zip(cols, vals):
                c.append(v)
            got += 1
        if got != n_hour:
            raise VerifyError(f"{path}: {got} rows != {n_hour}")
        rows += got
    if rows != want:
        raise VerifyError(f"{iid} {day}: {rows} != {want}")
    # drop policy, re-implemented
    survivors = []
    for g, c in zip(pins.SIGNAL_GROUPS, cols):
        hist = {}
        for v in c:
            hist[v] = hist.get(v, 0) + 1
        if len(c) >= pins.MIN_VALUES and max(hist.values()) / len(c) < pins.DEGEN_MODE_SHARE \
                and len(hist) >= pins.DEGEN_MIN_DISTINCT:
            survivors.append(g)
    kept = []
    for g in survivors:
        a = cols[g - 1]
        if all(sum(1 for x, y in zip(a, cols[k - 1]) if x == y) / len(a) < pins.NEAR_DUP_EQ for k in kept):
            kept.append(g)
    return iid, day, {g: struct.pack(f"<{len(cols[g - 1])}H", *cols[g - 1]) for g in kept}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    quick = "--quick" in sys.argv[3:]
    dl = os.path.join(data_root, "downloads", pins.DATASET_ID)
    errors = []

    # downloads: checksums
    sums = {}
    with open(os.path.join(dl, "SHA256SUMS"), encoding="utf-8") as f:
        for line in f:
            sha, name = line.split()
            sums[name] = sha
    want_names = {s[5] for s in pins.shards()}
    if set(sums) != want_names:
        errors.append(f"SHA256SUMS lists {len(sums)} shards, expected {len(want_names)}")
    for name, sha in sorted(sums.items()):
        if sha256_file(os.path.join(dl, name)) != sha:
            errors.append(f"sha256 mismatch {name}")
    with open(os.path.join(dl, "view.json"), encoding="utf-8") as f:
        view = json.load(f)
    if view.get("licenseId") != pins.LICENSE_ID or view.get("rowsUpdatedAt") != pins.ROWS_UPDATED_AT:
        errors.append("view.json licence / rowsUpdatedAt drift")

    # index
    rows = []
    with open(os.path.join(data_root, "index", pins.DATASET_ID, "samples.jsonl"), encoding="utf-8") as f:
        for line in f:
            rows.append(json.loads(line))
    if not rows:
        raise SystemExit("VERIFY FAIL: empty index")
    if [r["sample_path"] for r in rows] != sorted(r["sample_path"] for r in rows):
        errors.append("index not sorted by sample_path")
    emitted = {}
    for r in rows:
        p = os.path.join(data_root, r["sample_path"])
        with open(p, "rb") as f:
            blob = f.read()
        n = len(blob) // 2
        vals = struct.unpack(f"<{n}H", blob)
        checks = [
            r["dataset_id"] == pins.DATASET_ID, r["series_id"] == pins.SERIES_ID,
            r["numeric_kind"] == "uint", r["bit_width"] == 16, r["endianness"] == "little",
            r["element_size_bytes"] == 2, r["sample_size_bytes"] == len(blob), len(blob) % 2 == 0,
            r["value_count"] == n, r["min"] == min(vals), r["max"] == max(vals),
            r["sha256"] == hashlib.sha256(blob).hexdigest(),
            r["unavailable_36001_count"] == vals.count(pins.UNAVAILABLE),
            r["sample_path"].endswith(f"i{r['intersection_id']}_{r['date_utc']}_sg{r['signal_group']}.bin"),
        ]
        if not all(checks):
            errors.append(f"index/file mismatch {r['sample_path']}: {checks}")
        bad = [v for v in set(vals) if v > pins.TIMEMARK_MAX and v != pins.UNAVAILABLE]
        if bad:
            errors.append(f"{r['sample_path']}: values outside TimeMark domain {bad[:5]}")
        hist = {}
        for v in vals:
            hist[v] = hist.get(v, 0) + 1
        if n < pins.MIN_VALUES or len(hist) < pins.DEGEN_MIN_DISTINCT or max(hist.values()) / n >= pins.DEGEN_MODE_SHARE:
            errors.append(f"{r['sample_path']}: degenerate sample")
        emitted[(r["intersection_id"], r["date_utc"], r["signal_group"])] = blob
    blobs = list(emitted.values())
    if len(set(blobs)) != len(blobs):
        errors.append("byte-identical samples present")

    # manifest totals
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != pins.SERIES_ID:
        errors.append("manifest primary series mismatch")
    else:
        if prim[0]["sample_count"] != len(rows):
            errors.append(f"manifest sample_count {prim[0]['sample_count']} != {len(rows)}")
        tb = sum(r["sample_size_bytes"] for r in rows)
        if prim[0]["total_size_bytes"] != tb:
            errors.append(f"manifest total_size_bytes {prim[0]['total_size_bytes']} != {tb}")
    sizes = sorted(r["value_count"] for r in rows)
    if sizes[len(sizes) // 2] < 1000 or sum(sizes) < 10000:
        errors.append("below floor")

    # independent re-derivation
    if not quick:
        tasks = []
        for (iid, day), counts in sorted(pins.HOURLY_COUNTS.items()):
            paths = [(os.path.join(dl, pins.shard_name(iid, day, h)), n) for h, n in enumerate(counts)]
            tasks.append((iid, day, paths, sum(counts)))
        procs = min(len(tasks), max(1, (os.cpu_count() or 2) - 1))
        with multiprocessing.Pool(procs) as pool:
            results = pool.map(rederive_day, tasks, chunksize=1)
        expected = {}
        for iid, day, samples in results:
            for g, blob in samples.items():
                expected[(iid, day, g)] = blob
        if set(expected) != set(emitted):
            errors.append(f"sample set differs: missing {sorted(set(expected) - set(emitted))[:5]} "
                          f"extra {sorted(set(emitted) - set(expected))[:5]}")
        for k in sorted(set(expected) & set(emitted)):
            if expected[k] != emitted[k]:
                errors.append(f"bytes differ for {k}")
        print(f"re-derived {len(expected)} samples from {len(tasks)} intersection-days")

    if errors:
        for e in errors[:50]:
            print("VERIFY FAIL:", e)
        raise SystemExit(1)
    print(f"verify ok: samples={len(rows)} values={sum(sizes)} bytes={sum(r['sample_size_bytes'] for r in rows)} "
          f"median_values={sizes[len(sizes) // 2]}")


if __name__ == "__main__":
    try:
        main()
    except VerifyError as exc:
        raise SystemExit(f"VERIFY FAIL: {exc}")
