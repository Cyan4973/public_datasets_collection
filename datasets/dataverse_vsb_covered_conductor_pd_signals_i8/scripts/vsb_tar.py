#!/usr/bin/env python3
"""Decoder and builder for the VSB-TUO covered-conductor PD recipe.

Pure standard library. The download step fetches a fixed byte-range prefix of
each part*.tar.gz (an outer gzip around a GNU/ustar tar whose members are
<measID>_<phase>.bin.gz). This module:

  selftest                      walker self-test on synthetic truncated tar.gz
  check-metadata JSON SOURCES   Dataverse version 1.1 JSON vs pinned sources
  check-prefix FILE PART MIN    a downloaded prefix decodes to >= MIN members
  build ...                     emit one int8 sample per complete member

Each kept member must gunzip to exactly 800,000 bytes, which are written
unchanged (one signed int8 ADC code per byte; no rescaling).
"""
from __future__ import annotations

import collections
import csv
import gzip
import hashlib
import io
import json
import math
import os
import re
import sys
import tarfile
import zlib

SIGNAL_BYTES = 800_000
MEMBER_RE = re.compile(r"^(part[1-4]_[12]_[AB])/([0-9]+)_([123])\.bin\.gz$")
PART_RE = re.compile(r"^(part[1-4]_[12]_[AB])\.tar\.gz$")
EXPECTED_VERSION = (1, 1)
EXPECTED_LICENSE = "CC BY 4.0"


def _octal(field: bytes) -> int:
    text = field.rstrip(b"\0 ").strip()
    if not text:
        return 0
    if field[0] & 0x80:  # GNU base-256 size encoding
        value = field[0] & 0x7F
        for byte in field[1:]:
            value = (value << 8) | byte
        return value
    return int(text.decode("ascii"), 8)


def inflate_prefix(data: bytes) -> bytes:
    """Decompress a truncated outer gzip stream (no trailer required)."""
    if data[:3] != b"\x1f\x8b\x08":
        raise ValueError("prefix does not start with a gzip deflate header")
    dec = zlib.decompressobj(31)
    out = dec.decompress(data)
    if dec.eof and dec.unused_data:
        raise ValueError("outer gzip has a second member inside the prefix; unexpected layout")
    return out


def walk_tar(tar: bytes):
    """Yield (name, typeflag, payload_or_None) for each header in a tar byte prefix.

    payload is None when the member data runs past the end of the prefix (the
    trailing partial member); iteration stops after it. Header checksums are
    verified. GNU long-name ('L') headers are honoured; pax ('x', 'g') headers
    are skipped.
    """
    off = 0
    long_name = None
    n = len(tar)
    while off + 512 <= n:
        header = tar[off:off + 512]
        if header == b"\0" * 512:
            return
        stored = _octal(header[148:156])
        calc = sum(header[:148]) + 8 * 32 + sum(header[156:])
        if stored != calc:
            raise ValueError(f"tar header checksum mismatch at offset {off}")
        typeflag = header[156:157].decode("latin-1") or "0"
        size = _octal(header[124:136])
        name = header[0:100].split(b"\0", 1)[0].decode("utf-8")
        if header[257:262] == b"ustar" and header[257:265] != b"ustar  \0":
            prefix = header[345:500].split(b"\0", 1)[0].decode("utf-8")
            if prefix:
                name = prefix + "/" + name
        start = off + 512
        end = start + size
        complete = end <= n
        if typeflag == "L":
            if not complete:
                return
            long_name = tar[start:end].split(b"\0", 1)[0].decode("utf-8")
        elif typeflag in ("x", "g"):
            if not complete:
                return
        else:
            if long_name is not None:
                name, long_name = long_name, None
            yield name, typeflag, (tar[start:end] if complete else None)
            if not complete:
                return
        off = start + ((size + 511) // 512) * 512


def decode_members(prefix: bytes, part_stem: str):
    """Return (kept, skipped) for one downloaded prefix.

    kept: list of dicts with meas_id, phase, member, gz_size, signal (bytes).
    skipped: list of (name, reason).
    """
    tar = inflate_prefix(prefix)
    kept, skipped = [], []
    for name, typeflag, payload in walk_tar(tar):
        if typeflag == "5":
            skipped.append((name, "directory"))
            continue
        if payload is None:
            skipped.append((name, "trailing_partial_member"))
            continue
        m = MEMBER_RE.match(name)
        if typeflag not in ("0", "\0") or not m:
            skipped.append((name, f"not_a_signal_member type={typeflag!r}"))
            continue
        if m.group(1) != part_stem:
            raise ValueError(f"member {name} is not under {part_stem}/")
        signal = gzip.decompress(payload)  # verifies CRC32 and ISIZE
        if len(signal) != SIGNAL_BYTES:
            raise ValueError(f"member {name} gunzips to {len(signal)} bytes, expected {SIGNAL_BYTES}")
        kept.append({
            "member": name,
            "meas_id": int(m.group(2)),
            "phase": int(m.group(3)),
            "gz_size": len(payload),
            "signal": signal,
        })
    return kept, skipped


def signal_stats(signal: bytes) -> dict:
    counts = collections.Counter(signal)
    total = len(signal)
    values = sorted(((b - 256 if b > 127 else b), c) for b, c in counts.items())
    lo, hi = values[0][0], values[-1][0]

    def pct(q: float) -> int:
        target = q * total
        acc = 0
        for v, c in values:
            acc += c
            if acc >= target:
                return v
        return hi

    entropy = -sum(c / total * math.log2(c / total) for c in counts.values())
    # 50 Hz fundamental amplitude (one cycle per record = DFT bin 1), stride 16.
    step = 16
    npts = total // step
    re_acc = im_acc = 0.0
    for i in range(npts):
        b = signal[i * step]
        v = b - 256 if b > 127 else b
        ang = 2.0 * math.pi * i / npts
        re_acc += v * math.cos(ang)
        im_acc -= v * math.sin(ang)
    fundamental = 2.0 * math.hypot(re_acc, im_acc) / npts
    return {
        "min": lo,
        "max": hi,
        "p001": pct(0.001),
        "p999": pct(0.999),
        "distinct": len(counts),
        "top_code_share": round(max(counts.values()) / total, 6),
        "n_at_minus128": counts.get(0x80, 0),
        "n_ge_122": sum(c for v, c in values if v >= 122),
        "h0_bits": round(entropy, 4),
        "fundamental_amp": round(fundamental, 3),
    }


# ---------------------------------------------------------------- selftest

def _make_member_bytes(rng_seed: int) -> bytes:
    out = bytearray(SIGNAL_BYTES)
    x = rng_seed
    for i in range(SIGNAL_BYTES):
        x = (1103515245 * x + 12345) & 0x7FFFFFFF
        base = int(20 * math.sin(2 * math.pi * i / SIGNAL_BYTES))
        noise = (x >> 16) % 5 - 2
        out[i] = (base + noise) & 0xFF
    return bytes(out)


def selftest() -> None:
    signals = {f"{100 + k}_{1 + k % 3}": _make_member_bytes(k + 1) for k in range(4)}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tf:
        d = tarfile.TarInfo("part1_1_A/")
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        junk = b"not a signal\n"
        info = tarfile.TarInfo("part1_1_A/README.txt")
        info.size = len(junk)
        tf.addfile(info, io.BytesIO(junk))
        for key, sig in signals.items():
            gz = gzip.compress(sig, compresslevel=6)
            info = tarfile.TarInfo(f"part1_1_A/{key}.bin.gz")
            info.size = len(gz)
            tf.addfile(info, io.BytesIO(gz))
        long = "part1_1_A/" + "x" * 120 + ".txt"
        info = tarfile.TarInfo(long)
        info.size = 3
        tf.addfile(info, io.BytesIO(b"abc"))
    tar_bytes = buf.getvalue()
    outer = gzip.compress(tar_bytes, compresslevel=6)

    # Full stream: all four signals, README and long-name file skipped.
    kept, skipped = decode_members(outer, "part1_1_A")
    assert [f"{k['meas_id']}_{k['phase']}" for k in kept] == list(signals), kept
    for k in kept:
        assert k["signal"] == signals[f"{k['meas_id']}_{k['phase']}"]
    reasons = [r for _, r in skipped]
    assert reasons[0] == "directory" and any("not_a_signal" in r for r in reasons), skipped
    assert any(n.endswith("x" * 120 + ".txt") for n, _ in skipped), skipped

    # Truncate the outer gzip inside the third signal member: only two kept,
    # the third reported as trailing partial.
    third_end = tar_bytes.find(b"part1_1_A/102_3.bin.gz")
    assert third_end > 0
    for cut_tar in (third_end + 512 + 1000, third_end + 100):
        comp = zlib.compressobj(6, zlib.DEFLATED, 31)
        stream = comp.compress(tar_bytes) + comp.flush()
        # Find the smallest outer prefix that inflates past cut_tar bytes.
        lo, hi = 20, len(stream)
        while lo < hi:
            mid = (lo + hi) // 2
            if len(inflate_prefix(stream[:mid])) >= cut_tar:
                hi = mid
            else:
                lo = mid + 1
        kept, skipped = decode_members(stream[:lo], "part1_1_A")
        assert [f"{k['meas_id']}_{k['phase']}" for k in kept] == ["100_1", "101_2"], kept
        if cut_tar > third_end + 512:
            assert skipped[-1][1] == "trailing_partial_member", skipped
    # Wrong inner size must be fatal.
    bad = io.BytesIO()
    with tarfile.open(fileobj=bad, mode="w", format=tarfile.GNU_FORMAT) as tf:
        gz = gzip.compress(b"\x01" * 1000)
        info = tarfile.TarInfo("part1_1_A/5_1.bin.gz")
        info.size = len(gz)
        tf.addfile(info, io.BytesIO(gz))
    try:
        decode_members(gzip.compress(bad.getvalue()), "part1_1_A")
    except ValueError:
        pass
    else:
        raise AssertionError("short inner member was not rejected")
    # Corrupted header checksum must be fatal.
    corrupt = bytearray(tar_bytes)
    corrupt[600] ^= 0x01  # inside the README header name field
    try:
        decode_members(gzip.compress(bytes(corrupt)), "part1_1_A")
    except ValueError:
        pass
    else:
        raise AssertionError("corrupted header was not rejected")
    st = signal_stats(signals["100_1"])
    assert 18.0 < st["fundamental_amp"] < 22.0, st
    print("selftest ok: walker, truncation, long names, size and checksum guards")


# ---------------------------------------------------------------- metadata

def load_sources(path: str) -> list[dict]:
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != 16:
        raise SystemExit(f"FATAL: sources.tsv has {len(rows)} rows, expected 16")
    for r in rows:
        if not PART_RE.match(r["part_file"]):
            raise SystemExit(f"FATAL: bad part name {r['part_file']}")
    return rows


def check_metadata(json_path: str, sources_path: str) -> None:
    with open(json_path, "rb") as fh:
        doc = json.load(fh)
    if doc.get("status") != "OK":
        raise SystemExit("FATAL: Dataverse JSON status is not OK")
    v = doc["data"]
    got = (v.get("versionNumber"), v.get("versionMinorNumber"))
    if got != EXPECTED_VERSION or v.get("versionState") != "RELEASED":
        raise SystemExit(f"FATAL: version {got} {v.get('versionState')} != {EXPECTED_VERSION} RELEASED")
    lic = (v.get("license") or {}).get("name")
    if lic != EXPECTED_LICENSE:
        raise SystemExit(f"FATAL: license {lic!r} != {EXPECTED_LICENSE!r}")
    files = {f["dataFile"]["id"]: f for f in v["files"]}
    for r in load_sources(sources_path):
        f = files.get(int(r["datafile_id"]))
        if f is None:
            raise SystemExit(f"FATAL: datafile {r['datafile_id']} missing from version JSON")
        df = f["dataFile"]
        if (df["filename"], str(df["filesize"]), df["md5"]) != (r["part_file"], r["size_bytes"], r["md5"]):
            raise SystemExit(f"FATAL: datafile {r['datafile_id']} metadata drift: {df['filename']} {df['filesize']} {df['md5']}")
        if f.get("restricted"):
            raise SystemExit(f"FATAL: datafile {r['datafile_id']} is restricted")
    fv = [f for f in v["files"] if f["dataFile"]["filename"] == "feature_vector.csv"]
    if len(fv) != 1:
        raise SystemExit("FATAL: feature_vector.csv not listed")
    print(f"metadata ok: version {got[0]}.{got[1]} RELEASED, license {lic}, 16 pinned parts unchanged, unrestricted")


def check_prefix(path: str, part_file: str, min_members: int) -> None:
    stem = PART_RE.match(part_file).group(1)
    with open(path, "rb") as fh:
        data = fh.read()
    kept, skipped = decode_members(data, stem)
    if len(kept) < min_members:
        raise SystemExit(f"FATAL: {part_file} prefix holds {len(kept)} complete signals (< {min_members})")
    other = [s for s in skipped if s[1] not in ("directory", "trailing_partial_member")]
    print(f"prefix ok: {part_file} complete_signals={len(kept)} skipped_other={len(other)}")


# ---------------------------------------------------------------- build

def load_labels(csv_path: str, wanted: set) -> dict:
    labels = {}
    with open(csv_path, newline="", encoding="utf-8") as fh:
        header = fh.readline().strip().split(";")
        if header[:3] != ["id_measurement", "phase", "annotation"]:
            raise SystemExit(f"FATAL: unexpected feature_vector.csv header {header[:3]}")
        for line in fh:
            a, b, c = line.split(";", 3)[:3]
            key = (int(a), int(b))
            if key in wanted:
                if key in labels and labels[key] != int(c):
                    raise SystemExit(f"FATAL: conflicting labels for {key}")
                labels[key] = int(c)
    return labels


def build(args: list[str]) -> None:
    (sources_path, prefix_dir, labels_csv, data_root, dataset_id, series_id,
     prefix_bytes, pins_path) = args
    prefix_bytes = int(prefix_bytes)
    sample_rel_dir = f"samples/{dataset_id}/{series_id}"
    sample_dir = os.path.join(data_root, sample_rel_dir)
    filtered_dir = os.path.join(data_root, "filtered", dataset_id)
    index_dir = os.path.join(data_root, "index", dataset_id)
    for d in (sample_dir, filtered_dir, index_dir):
        os.makedirs(d, exist_ok=True)
    for old in os.listdir(sample_dir):
        if old.endswith(".bin"):
            os.remove(os.path.join(sample_dir, old))

    records = []
    seen_keys = {}
    seen_hash = {}
    skipped_total = collections.Counter()
    for src in load_sources(sources_path):
        part_file = src["part_file"]
        stem = PART_RE.match(part_file).group(1)
        path = os.path.join(prefix_dir, f"{stem}.prefix{prefix_bytes}.tar.gz")
        with open(path, "rb") as fh:
            data = fh.read()
        if len(data) != prefix_bytes:
            raise SystemExit(f"FATAL: {path} has {len(data)} bytes, expected {prefix_bytes}")
        kept, skipped = decode_members(data, stem)
        for _, reason in skipped:
            skipped_total[reason.split(" ")[0]] += 1
        for k in kept:
            key = (k["meas_id"], k["phase"])
            if key in seen_keys:
                raise SystemExit(f"FATAL: signal {key} appears in {seen_keys[key]} and {part_file}")
            seen_keys[key] = part_file
            digest = hashlib.sha256(k["signal"]).hexdigest()
            if digest in seen_hash:
                raise SystemExit(f"FATAL: {k['member']} duplicates {seen_hash[digest]} byte-for-byte")
            seen_hash[digest] = k["member"]
            fname = f"{stem}__{k['meas_id']}_{k['phase']}.bin"
            with open(os.path.join(sample_dir, fname), "wb") as fh:
                fh.write(k["signal"])
            rec = {"part_file": part_file, "member": k["member"], "meas_id": k["meas_id"],
                   "phase": k["phase"], "gz_size": k["gz_size"], "sha256": digest,
                   "file": fname}
            rec.update(signal_stats(k["signal"]))
            records.append(rec)
        print(f"part {part_file}: kept={len(kept)} skipped={len(skipped)}")

    labels = load_labels(labels_csv, set(seen_keys))
    for rec in records:
        rec["annotation"] = labels.get((rec["meas_id"], rec["phase"]))

    if pins_path and os.path.exists(pins_path):
        with open(pins_path, newline="") as fh:
            pins = {(r["part_file"], r["member"]): r["sha256"] for r in csv.DictReader(fh, delimiter="\t")}
        got = {(r["part_file"], r["member"]): r["sha256"] for r in records}
        if got != pins:
            missing = sorted(set(pins) - set(got))[:5]
            extra = sorted(set(got) - set(pins))[:5]
            diff = sorted(k for k in set(got) & set(pins) if got[k] != pins[k])[:5]
            raise SystemExit(f"FATAL: members differ from pinned list missing={missing} extra={extra} sha_diff={diff}")
        print(f"pinned member list matched: {len(pins)} sha256 values")
    else:
        print("note: no pinned member list present; skipping pin check")

    fields = ["part_file", "member", "meas_id", "phase", "annotation", "gz_size", "sha256", "min", "max",
              "p001", "p999", "distinct", "top_code_share", "n_at_minus128", "n_ge_122", "h0_bits",
              "fundamental_amp"]
    with open(os.path.join(filtered_dir, "members.tsv"), "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(fields)
        for rec in records:
            w.writerow(["" if rec[f] is None else rec[f] for f in fields])

    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for rec in records:
            row = {
                "dataset_id": dataset_id,
                "series_id": series_id,
                "sample_path": f"{sample_rel_dir}/{rec['file']}",
                "numeric_kind": "int",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": SIGNAL_BYTES,
                "value_count": SIGNAL_BYTES,
                "min": rec["min"],
                "max": rec["max"],
                "sha256": rec["sha256"],
                "part_file": rec["part_file"],
                "source_member": rec["member"],
                "meas_id": rec["meas_id"],
                "phase": rec["phase"],
                "annotation": rec["annotation"],
            }
            fh.write(json.dumps(row, sort_keys=False) + "\n")

    n = len(records)
    amps = sorted(r["fundamental_amp"] for r in records)
    clipped = sum(1 for r in records if r["n_at_minus128"] or r["n_ge_122"])
    clip_vals = sum(r["n_at_minus128"] + r["n_ge_122"] for r in records)
    ann = collections.Counter(r["annotation"] for r in records)
    multi = collections.Counter(r["meas_id"] for r in records)
    summary = {
        "samples": n,
        "total_bytes": n * SIGNAL_BYTES,
        "parts": len({r["part_file"] for r in records}),
        "per_part": dict(collections.Counter(r["part_file"] for r in records)),
        "distinct_meas_ids": len(multi),
        "meas_ids_with_multiple_phases": sum(1 for c in multi.values() if c > 1),
        "annotation_counts": {str(k): v for k, v in sorted(ann.items(), key=lambda kv: str(kv[0]))},
        "samples_touching_rail": clipped,
        "rail_value_share": round(clip_vals / max(1, n * SIGNAL_BYTES), 8),
        "fundamental_amp_min_median_max": [amps[0], amps[n // 2], amps[-1]] if n else [],
        "h0_bits_min_max": [min(r["h0_bits"] for r in records), max(r["h0_bits"] for r in records)] if n else [],
        "skipped": dict(skipped_total),
    }
    with open(os.path.join(filtered_dir, "build_summary.json"), "w") as fh:
        json.dump(summary, fh, indent=2)
        fh.write("\n")
    print("build_summary " + json.dumps(summary))


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    cmd = sys.argv[1]
    if cmd == "selftest":
        selftest()
    elif cmd == "check-metadata":
        check_metadata(sys.argv[2], sys.argv[3])
    elif cmd == "check-prefix":
        check_prefix(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    elif cmd == "build":
        build(sys.argv[2:])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
