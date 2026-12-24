#!/usr/bin/env python3
"""Independent re-derivation and checks for the WhisperSpeech EnCodec token recipe.

Deliberately shares no parsing code with atoks.py: members are walked with the
standard-library tarfile module (which resolves PAX 'path=' records itself),
NPY headers are matched with a strict regex, and values are decoded with
struct. The selection rule is re-implemented from the README/manifest text:

  complete regular '*.atoks.npy' members in tar order; NPY '<i2', C order,
  shape (4, T), all values 0..1023 (else fatal); exclude T < 1000, row 0 or
  row 1 with < 32 distinct codes, and exact duplicate bodies; row 0 ->
  encodec_cb0_i16, row 1 -> encodec_cb1_i16.

Then every sample file and index field is compared, and the output is checked
for constant samples, duplicates, range, floors and manifest totals.
"""
import argparse
import hashlib
import io
import json
import os
import re
import struct
import sys
import tarfile
import tomllib

DATASET_ID = "hf_collabora_whisperspeech_librilight_encodec_rvq_codes_i16"
RANGE_BYTES = 2097152
NPY_RE = re.compile(
    rb"\x93NUMPY\x01\x00(?P<hl>..)\{'descr': '<i2', 'fortran_order': False, 'shape': \(4, (?P<t>[0-9]+)\), \} *\n",
    re.S)
MEMBER_RE = re.compile(r"^large/([0-9]+)/([^/]+)/([^/]+)\.atoks\.npy$")
SERIES = {"encodec_cb0_i16": 0, "encodec_cb1_i16": 1}
MIN_SPEAKERS = 80


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def members_of(buf):
    """Complete regular members (name, bytes) of a leading tar range, via tarfile."""
    out = []
    tf = tarfile.open(fileobj=io.BytesIO(buf), mode="r:")
    truncated = None
    while True:
        try:
            m = tf.next()
        except (tarfile.TarError, EOFError) as exc:
            # a header (or PAX record + header) cut by the range end; must be within the last
            # member-sized stretch of the range, checked by the caller via the offset
            truncated = f"<header cut at {tf.offset}: {exc}>"
            if len(buf) - tf.offset > 64 * 1024:
                raise
            break
        if m is None:
            break
        if m.offset_data + m.size > len(buf):
            truncated = m.name
            break
        if m.isreg():
            out.append((m.name, buf[m.offset_data:m.offset_data + m.size]))
    return out, truncated


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--shards", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--no-manifest-totals", action="store_true", help="skip manifest count check (dev only)")
    args = ap.parse_args()

    manifest = tomllib.load(open(args.manifest, "rb"))
    mseries = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(mseries) != set(SERIES):
        fail(f"manifest primary series {sorted(mseries)} != {sorted(SERIES)}")

    shards = []
    with open(args.shards, encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            if line.strip():
                subset, num, rpath, size, sha = line.rstrip("\n").split("\t")
                shards.append((subset, num, rpath))
    if len(shards) != 100:
        fail(f"expected 100 pinned shards, found {len(shards)}")

    sums = {}
    with open(os.path.join(args.downloads, "ranges.sha256"), encoding="utf-8") as fh:
        for line in fh:
            digest, name = line.split()
            sums[name] = digest

    expected = []  # list of (series_id, rel_path, raw, meta)
    seen = set()
    speakers = set()
    per_shard_kept = {}
    for subset, num, rpath in shards:
        tag = f"{subset}-{num}"
        local = os.path.basename(rpath).replace(".tar.gz", ".head2MiB.tar")
        buf = open(os.path.join(args.downloads, local), "rb").read()
        if len(buf) != RANGE_BYTES:
            fail(f"{local}: {len(buf)} bytes")
        if hashlib.sha256(buf).hexdigest() != sums.get(local):
            fail(f"{local}: SHA-256 differs from ranges.sha256 recorded at download")
        mems, truncated = members_of(buf)
        # truncated is None only when the range ends exactly on a member boundary
        ordinal = -1
        kept = 0
        for name, data in mems:
            if not name.endswith(".atoks.npy"):
                continue
            ordinal += 1
            mm = MEMBER_RE.match(name)
            if not mm:
                fail(f"{local}: unexpected member {name}")
            speaker = mm.group(1)
            if (subset == "large-6454") != (speaker == "6454"):
                fail(f"{local}: speaker {speaker} in subset {subset}")
            h = NPY_RE.match(data)
            if not h:
                fail(f"{local}: {name}: NPY header not '<i2' C-order (4, T)")
            hl = struct.unpack("<H", h.group("hl"))[0]
            if 10 + hl != h.end():
                fail(f"{local}: {name}: header length mismatch")
            t = int(h.group("t"))
            body = data[h.end():]
            if len(body) != 8 * t:
                fail(f"{local}: {name}: body {len(body)} != 8*{t}")
            vals = struct.unpack(f"<{4 * t}h", body)
            if min(vals) < 0 or max(vals) > 1023:
                fail(f"{local}: {name}: value outside 0..1023")
            if t > 2250:
                fail(f"{local}: {name}: T={t} exceeds 30 s at 75 Hz")
            if t < 1000:
                continue
            r0 = vals[0:t]
            r1 = vals[t:2 * t]
            if len(set(r0)) < 32 or len(set(r1)) < 32:
                continue
            dig = hashlib.sha256(body).hexdigest()
            if dig in seen:
                continue
            seen.add(dig)
            kept += 1
            speakers.add(speaker)
            stem = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{ordinal:05d}_{speaker}_{mm.group(3)}")
            for sid, k in sorted(SERIES.items(), key=lambda kv: kv[1]):
                raw = body[2 * t * k:2 * t * (k + 1)]
                row = vals[k * t:(k + 1) * t]
                expected.append((sid, f"samples/{DATASET_ID}/{sid}/{tag}/{stem}.bin", raw,
                                 {"value_count": t, "min": min(row), "max": max(row),
                                  "distinct": len(set(row)), "source_member": name,
                                  "speaker": speaker, "member_ordinal": ordinal}))
        per_shard_kept[tag] = kept
        if kept < 20:
            fail(f"{local}: only {kept} kept chunks")

    rows = [json.loads(line) for line in open(args.index, encoding="utf-8") if line.strip()]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} rows, re-derivation expects {len(expected)}")
    for row, (sid, rel, raw, meta) in zip(rows, expected):
        if row["series_id"] != sid or row["sample_path"] != rel:
            fail(f"index row {row['sample_path']} != expected {rel}")
        if (row["dataset_id"], row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != \
                (DATASET_ID, "int", 16, "little", 2):
            fail(f"{rel}: bad type fields")
        if row["sample_size_bytes"] != len(raw) or row["value_count"] != meta["value_count"]:
            fail(f"{rel}: size fields")
        for key in ("min", "max", "distinct", "source_member", "speaker", "member_ordinal"):
            if row[key] != meta[key]:
                fail(f"{rel}: index {key}={row[key]!r} expected {meta[key]!r}")
        if row["sha256"] != hashlib.sha256(raw).hexdigest():
            fail(f"{rel}: index sha256")
        with open(os.path.join(args.data_root, rel), "rb") as fh:
            if fh.read() != raw:
                fail(f"{rel}: sample bytes differ from re-derived row")

    on_disk = set()
    for sid in SERIES:
        base = os.path.join(args.data_root, "samples", DATASET_ID, sid)
        for dp, _, fns in os.walk(base):
            for fn in fns:
                on_disk.add(os.path.relpath(os.path.join(dp, fn), args.data_root))
    if on_disk != {e[1] for e in expected}:
        fail(f"sample tree has {len(on_disk ^ {e[1] for e in expected})} stray or missing files")

    report = {}
    for sid in SERIES:
        es = [e for e in expected if e[0] == sid]
        counts = sorted(e[3]["value_count"] for e in es)
        size = sum(len(e[2]) for e in es)
        if any(e[3]["distinct"] < 2 for e in es):
            fail(f"{sid}: constant sample")
        hashes = [hashlib.sha256(e[2]).hexdigest() for e in es]
        if len(set(hashes)) != len(hashes):
            fail(f"{sid}: duplicate samples")
        gmin = min(e[3]["min"] for e in es)
        gmax = max(e[3]["max"] for e in es)
        if gmin > 5 or gmax < 1018:
            fail(f"{sid}: global range {gmin}..{gmax} does not span the 1024-entry codebook")
        if counts[0] < 1000 or counts[len(counts) // 2] < 1000:
            fail(f"{sid}: sample below 1,000 values")
        if not args.no_manifest_totals:
            if mseries[sid]["sample_count"] != len(es) or mseries[sid]["total_size_bytes"] != size:
                fail(f"{sid}: manifest sample_count/total_size_bytes {mseries[sid]['sample_count']}/"
                     f"{mseries[sid]['total_size_bytes']} != realized {len(es)}/{size}")
        report[sid] = {"samples": len(es), "bytes": size, "values": size // 2,
                       "median_values": counts[len(counts) // 2], "min": gmin, "max": gmax}
    # the two series must cover the same chunks
    c0 = [e[3]["source_member"] for e in expected if e[0] == "encodec_cb0_i16"]
    c1 = [e[3]["source_member"] for e in expected if e[0] == "encodec_cb1_i16"]
    if c0 != c1:
        fail("codebook series do not cover the same chunks")
    if len(speakers) < MIN_SPEAKERS:
        fail(f"only {len(speakers)} distinct speakers (< {MIN_SPEAKERS})")
    stats = json.load(open(args.stats, encoding="utf-8"))
    if stats.get("distinct_speakers") != len(speakers) or stats.get("kept_chunks") != len(c0):
        fail("ingest_stats.json disagrees with re-derivation")
    if {s["tag"]: s["kept"] for s in stats["shards"]} != per_shard_kept:
        fail("ingest_stats.json per-shard kept counts disagree")
    print(json.dumps({"verify": "ok", "series": report, "distinct_speakers": len(speakers),
                      "kept_chunks": len(c0)}, sort_keys=True))


if __name__ == "__main__":
    main()
