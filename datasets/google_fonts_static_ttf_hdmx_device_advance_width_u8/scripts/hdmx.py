#!/usr/bin/env python3
"""TrueType 'hdmx' (horizontal device metrics) widths extractor, pure stdlib.

Subcommands:
  selftest          parse synthetic hdmx/maxp tables (valid and corrupted)
  check-downloads   validate downloaded fonts + license texts against scripts/fonts.tsv
  build             write one uint8 widths stream per kept font + index + stats
  verify            re-derive everything from the downloads and compare

hdmx layout (big-endian): uint16 version (0), int16 numRecords,
uint32 sizeDeviceRecord, then numRecords DeviceRecords of
{uint8 pixelSize, uint8 maxWidth, uint8 widths[maxp.numGlyphs], pad to 4}.
The primary stream is the concatenation of widths[] of all records in stored
(ascending pixelSize) order; pixelSize, maxWidth and the padding are dropped.
"""
import argparse
import difflib
import hashlib
import json
import os
import statistics
import struct
import sys

DATASET_ID = "google_fonts_static_ttf_hdmx_device_advance_width_u8"
SERIES_ID = "hdmx_device_advance_width_u8"
COMMIT = "ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9"
MIN_VALUES = 1000
MIN_DISTINCT = 8
# A font is a near-duplicate of an earlier kept font with the same ppem list when
# at least this fraction of its glyph columns (the widths of glyph g at every
# stored ppem) match that font's columns in order (difflib matching blocks, so
# inserted/removed glyphs do not break the alignment). Identical hdmx tables
# score 1.0. Columns alone are not compared across the whole corpus because
# any glyph with a common advance (e.g. 500/1000 em) yields the same column in
# unrelated fonts.
# Measured gap (acceptance review): across all kept font pairs the aligned
# glyph-column match (difflib over common ppems) is at most 0.236, except
# ofl/carroisgothicsc/CarroisGothicSC-Regular vs CarroisGothic-Regular (0.746;
# 80.5% of width bytes identical) and ofl/b612mono/B612Mono-Regular vs
# B612Mono-Bold (0.736; 94.0% identical, monospaced). Any threshold between
# about 0.3 and 0.7 drops exactly these two; 0.5 sits in the middle of the gap.
NEAR_DUP_FRACTION = 0.5


def glyph_columns(records):
    ppems = bytes(p for p, _m, _w in records)
    n = len(records[0][2])
    return ppems, [bytes(w[g] for _p, _m, w in records) for g in range(n)]


def aligned_match_fraction(cols, other) -> float:
    sm = difflib.SequenceMatcher(None, cols, other, autojunk=False)
    return sum(b.size for b in sm.get_matching_blocks()) / len(cols)

FONTS_TSV_FIELDS = [
    "path", "local_name", "size_bytes", "git_blob_sha1", "license_path",
    "license_local_name", "license_blob_sha1", "license_kind", "num_glyphs",
    "hdmx_offset", "hdmx_length", "hdmx_checksum", "hdmx_sha256",
    "num_records", "value_count",
]


class HdmxError(ValueError):
    pass


def pad4(n: int) -> int:
    return (n + 3) & ~3


def read_table_directory(data: bytes) -> dict:
    """Return {tag: (checksum, offset, length)} from an sfnt header."""
    if len(data) < 12:
        raise HdmxError("short sfnt header")
    version = data[:4]
    if version not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
        raise HdmxError(f"not a single sfnt font (version {version!r})")
    num_tables = struct.unpack(">H", data[4:6])[0]
    if num_tables == 0 or num_tables > 200:
        raise HdmxError(f"implausible numTables {num_tables}")
    need = 12 + 16 * num_tables
    if len(data) < need:
        raise HdmxError(f"table directory needs {need} bytes, have {len(data)}")
    tables = {}
    for i in range(num_tables):
        tag, checksum, offset, length = struct.unpack(">4sIII", data[12 + 16 * i:28 + 16 * i])
        tag = tag.decode("latin1")
        if tag in tables:
            raise HdmxError(f"duplicate table {tag}")
        tables[tag] = (checksum, offset, length)
    return tables


def maxp_num_glyphs(maxp: bytes) -> int:
    if len(maxp) < 6:
        raise HdmxError("short maxp")
    version = struct.unpack(">I", maxp[:4])[0]
    if version not in (0x00005000, 0x00010000):
        raise HdmxError(f"bad maxp version {version:#x}")
    n = struct.unpack(">H", maxp[4:6])[0]
    if n == 0:
        raise HdmxError("numGlyphs == 0")
    return n


def parse_hdmx(table: bytes, num_glyphs: int):
    """Strictly parse an hdmx table; return list of (pixelSize, maxWidth, widths bytes)
    and the count of non-zero padding bytes (informational)."""
    if len(table) < 8:
        raise HdmxError("short hdmx header")
    version, num_records, size_rec = struct.unpack(">HhI", table[:8])
    if version != 0:
        raise HdmxError(f"hdmx version {version} != 0")
    if num_records <= 0:
        raise HdmxError(f"hdmx numRecords {num_records} <= 0")
    expected_size = pad4(num_glyphs + 2)
    if size_rec != expected_size:
        raise HdmxError(f"sizeDeviceRecord {size_rec} != pad4(numGlyphs+2) = {expected_size}")
    need = 8 + num_records * size_rec
    if len(table) < need:
        raise HdmxError(f"hdmx length {len(table)} < required {need}")
    extra = table[need:]
    if len(extra) >= 4 or any(extra):
        raise HdmxError(f"hdmx has {len(extra)} unexpected trailing bytes")
    records = []
    nonzero_pad = 0
    prev = -1
    for r in range(num_records):
        base = 8 + r * size_rec
        pixel_size = table[base]
        max_width = table[base + 1]
        widths = table[base + 2:base + 2 + num_glyphs]
        pad = table[base + 2 + num_glyphs:base + size_rec]
        nonzero_pad += sum(1 for b in pad if b)
        if pixel_size <= prev:
            raise HdmxError(f"pixelSize not strictly ascending at record {r} ({prev} -> {pixel_size})")
        prev = pixel_size
        if max(widths) != max_width:
            raise HdmxError(f"record {r} (ppem {pixel_size}): max(widths) {max(widths)} != maxWidth {max_width}")
        records.append((pixel_size, max_width, bytes(widths)))
    return records, nonzero_pad


def table_checksum(data: bytes) -> int:
    data = data + b"\0" * (pad4(len(data)) - len(data))
    return sum(struct.unpack(f">{len(data) // 4}I", data)) & 0xFFFFFFFF


def font_hdmx(font: bytes):
    """Return dict with num_glyphs, records, nonzero_pad, hdmx table bytes and pins."""
    tables = read_table_directory(font)
    for tag in ("maxp", "hdmx"):
        if tag not in tables:
            raise HdmxError(f"missing {tag} table")
    _, moff, mlen = tables["maxp"]
    hck, hoff, hlen = tables["hdmx"]
    if moff + mlen > len(font) or hoff + hlen > len(font):
        raise HdmxError("table extends beyond end of file")
    num_glyphs = maxp_num_glyphs(font[moff:moff + mlen])
    raw = font[hoff:hoff + hlen]
    records, nonzero_pad = parse_hdmx(raw, num_glyphs)
    return {
        "num_glyphs": num_glyphs,
        "records": records,
        "nonzero_pad": nonzero_pad,
        "hdmx": raw,
        "hdmx_offset": hoff,
        "hdmx_length": hlen,
        "hdmx_checksum": hck,
        "hdmx_checksum_computed": table_checksum(raw),
        "hdmx_sha256": hashlib.sha256(raw).hexdigest(),
    }


def widths_stream(records) -> bytes:
    return b"".join(w for _p, _m, w in records)


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


# ---------------------------------------------------------------- selftest

def _synthetic_font(num_glyphs, records, size_rec=None, version=0, trailing=b"", pad_byte=0):
    size_rec = pad4(num_glyphs + 2) if size_rec is None else size_rec
    hdmx = struct.pack(">HhI", version, len(records), size_rec)
    for ppem, widths in records:
        rec = bytes([ppem, max(widths)]) + bytes(widths)
        rec += bytes([pad_byte]) * (size_rec - len(rec))
        hdmx += rec
    hdmx += trailing
    maxp = struct.pack(">IH", 0x00005000, num_glyphs)
    tables = [(b"hdmx", hdmx), (b"maxp", maxp)]
    off = 12 + 16 * len(tables)
    head = struct.pack(">IHHHH", 0x00010000, len(tables), 32, 1, 0)
    body = b""
    dirs = b""
    for tag, data in tables:
        dirs += struct.pack(">4sIII", tag, table_checksum(data), off + len(body), len(data))
        body += data + b"\0" * (pad4(len(data)) - len(data))
    return head + dirs + body


def selftest() -> None:
    w9 = [5, 0, 3, 4, 9, 7, 2]
    w10 = [6, 0, 3, 4, 10, 8, 2]
    w12 = [7, 0, 4, 5, 12, 9, 3]
    font = _synthetic_font(7, [(9, w9), (10, w10), (12, w12)])
    info = font_hdmx(font)
    assert info["num_glyphs"] == 7
    assert [r[0] for r in info["records"]] == [9, 10, 12]
    assert [r[1] for r in info["records"]] == [9, 10, 12]
    assert widths_stream(info["records"]) == bytes(w9 + w10 + w12)
    assert info["hdmx_checksum"] == info["hdmx_checksum_computed"]
    assert info["nonzero_pad"] == 0
    # numGlyphs + 2 already a multiple of 4 -> no padding
    w = [1, 2, 3, 4, 5, 6]
    info = font_hdmx(_synthetic_font(6, [(8, w), (11, [2, 3, 4, 5, 6, 7])]))
    assert widths_stream(info["records"]) == bytes(w + [2, 3, 4, 5, 6, 7])
    # non-zero padding is tolerated (dropped) but counted
    info = font_hdmx(_synthetic_font(7, [(9, w9)], pad_byte=0xAA))
    assert info["nonzero_pad"] == 3 and widths_stream(info["records"]) == bytes(w9)
    bad = {
        "version": _synthetic_font(7, [(9, w9)], version=1),
        "size_rec": _synthetic_font(7, [(9, w9)], size_rec=16),
        "order": _synthetic_font(7, [(10, w10), (9, w9)]),
        "dup_ppem": _synthetic_font(7, [(9, w9), (9, w9)]),
        "trailing": _synthetic_font(7, [(9, w9)], trailing=b"\0\0\0\0"),
    }
    for name, f in bad.items():
        try:
            font_hdmx(f)
        except HdmxError:
            continue
        raise AssertionError(f"selftest: corrupted case {name} was accepted")
    # maxWidth mismatch
    f = bytearray(_synthetic_font(7, [(9, w9)]))
    tables = read_table_directory(bytes(f))
    f[tables["hdmx"][1] + 9] = 8  # maxWidth byte of record 0
    try:
        font_hdmx(bytes(f))
        raise AssertionError("selftest: maxWidth mismatch accepted")
    except HdmxError:
        pass
    # truncated table
    try:
        parse_hdmx(_synthetic_font(7, [(9, w9)])[44:60], 7)
        raise AssertionError("selftest: truncated hdmx accepted")
    except HdmxError:
        pass
    assert git_blob_sha1(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    print("selftest ok")


# ---------------------------------------------------------------- shared

def load_fonts_tsv(path: str):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != FONTS_TSV_FIELDS:
            raise SystemExit(f"unexpected fonts.tsv header: {header}")
        for line in fh:
            vals = line.rstrip("\n").split("\t")
            row = dict(zip(header, vals))
            for k in ("size_bytes", "num_glyphs", "hdmx_offset", "hdmx_length",
                      "hdmx_checksum", "num_records", "value_count"):
                row[k] = int(row[k])
            rows.append(row)
    return rows


def license_ok(kind: str, text: str) -> bool:
    if kind == "OFL":
        return "SIL Open Font License" in text and "Version 1.1" in text
    if kind == "OFL-1.0":
        # ofl/jomolhari ships the earlier SIL OFL 1.0 (22 November 2005), pinned explicitly.
        return "SIL Open Font License, Version 1.0" in text and "SIL OPEN FONT LICENSE Version 1.0" in text
    if kind == "Apache-2.0":
        return "Apache License" in text and "Version 2.0" in text
    return False


def check_downloads(fonts_tsv: str, download_dir: str, write_sums: bool) -> int:
    rows = load_fonts_tsv(fonts_tsv)
    errors = 0
    sums = []
    seen_lic = set()
    for row in rows:
        fp = os.path.join(download_dir, row["local_name"])
        try:
            data = open(fp, "rb").read()
            if len(data) != row["size_bytes"]:
                raise HdmxError(f"size {len(data)} != {row['size_bytes']}")
            if git_blob_sha1(data) != row["git_blob_sha1"]:
                raise HdmxError("git blob SHA-1 mismatch")
            info = font_hdmx(data)
            for k in ("num_glyphs", "hdmx_offset", "hdmx_length", "hdmx_checksum", "hdmx_sha256"):
                if info[k] != row[k]:
                    raise HdmxError(f"{k} {info[k]} != pinned {row[k]}")
            sums.append(f"{hashlib.sha256(data).hexdigest()}  {row['local_name']}")
        except (OSError, HdmxError) as exc:
            print(f"INVALID {row['local_name']}: {exc}", file=sys.stderr)
            if os.path.exists(fp) and not isinstance(exc, FileNotFoundError):
                os.remove(fp)
            errors += 1
        lp = os.path.join(download_dir, row["license_local_name"])
        if lp in seen_lic:
            continue
        seen_lic.add(lp)
        try:
            ldata = open(lp, "rb").read()
            if git_blob_sha1(ldata) != row["license_blob_sha1"]:
                raise HdmxError("license git blob SHA-1 mismatch")
            if not license_ok(row["license_kind"], ldata.decode("utf-8", "replace")):
                raise HdmxError(f"license text does not match {row['license_kind']}")
            sums.append(f"{hashlib.sha256(ldata).hexdigest()}  {row['license_local_name']}")
        except (OSError, HdmxError) as exc:
            print(f"INVALID {row['license_local_name']}: {exc}", file=sys.stderr)
            if os.path.exists(lp) and not isinstance(exc, FileNotFoundError):
                os.remove(lp)
            errors += 1
    if errors:
        raise SystemExit(f"check-downloads: {errors} invalid or missing files (deleted; re-run download.sh)")
    if write_sums:
        with open(os.path.join(download_dir, "SHA256SUMS"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(sorted(sums, key=lambda s: s.split("  ", 1)[1])) + "\n")
    print(f"check-downloads ok: {len(rows)} fonts, {len(seen_lic)} license texts")
    return len(rows)


def derive(rows, download_dir: str):
    """Decode every pinned font in fonts.tsv order and make keep/drop decisions."""
    kept, dropped = [], []
    kept_cols = []  # (path, ppem list, glyph columns) of kept fonts
    for row in rows:
        data = open(os.path.join(download_dir, row["local_name"]), "rb").read()
        info = font_hdmx(data)
        recs = info["records"]
        stream = widths_stream(recs)
        if len(recs) != row["num_records"] or len(stream) != row["value_count"]:
            raise SystemExit(f"{row['path']}: decode differs from pinned record/value counts")
        ppems, cols = glyph_columns(recs)
        entry = {
            "path": row["path"],
            "num_glyphs": info["num_glyphs"],
            "num_records": len(recs),
            "ppem_min": recs[0][0],
            "ppem_max": recs[-1][0],
            "value_count": len(stream),
            "nonzero_pad_bytes": info["nonzero_pad"],
            "hdmx_sha256": info["hdmx_sha256"],
        }
        if len(stream) < MIN_VALUES:
            entry["reason"] = f"fewer than {MIN_VALUES} values"
            dropped.append(entry)
            continue
        if len(set(stream)) < MIN_DISTINCT:
            entry["reason"] = (f"degenerate: {len(set(stream))} distinct widths < {MIN_DISTINCT} "
                               f"(monospaced font with few ppem sizes)")
            dropped.append(entry)
            continue
        dup = None
        for kpath, kppems, kcols in kept_cols:
            if kppems != ppems:
                continue
            frac = aligned_match_fraction(cols, kcols)
            if frac >= NEAR_DUP_FRACTION:
                dup = (kpath, frac)
                break
        if dup:
            entry["reason"] = (f"near-duplicate of kept {dup[0]}: {dup[1]:.4f} of glyph columns "
                               f"match in order (threshold {NEAR_DUP_FRACTION})")
            dropped.append(entry)
            continue
        kept_cols.append((row["path"], ppems, cols))
        entry["stream"] = stream
        entry["sha256"] = hashlib.sha256(stream).hexdigest()
        kept.append(entry)
    return kept, dropped


def sample_name(path: str) -> str:
    fam, name = path.split("/")[1:3]
    return f"{fam}__{name[:-4]}.u8.bin"


def build(args) -> None:
    rows = load_fonts_tsv(args.fonts_tsv)
    kept, dropped = derive(rows, args.download_dir)
    out_dir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, f))
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    data_root = os.path.abspath(args.data_root)
    with open(args.index, "w", encoding="utf-8") as idx:
        for e in kept:
            fp = os.path.join(out_dir, sample_name(e["path"]))
            with open(fp, "wb") as fh:
                fh.write(e["stream"])
            s = e["stream"]
            rec = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": os.path.relpath(os.path.abspath(fp), data_root),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(s),
                "value_count": len(s),
                "min": min(s),
                "max": max(s),
                "sha256": e["sha256"],
                "source_path": e["path"],
                "source_url": f"https://raw.githubusercontent.com/google/fonts/{COMMIT}/{e['path']}",
                "num_glyphs": e["num_glyphs"],
                "num_records": e["num_records"],
                "ppem_min": e["ppem_min"],
                "ppem_max": e["ppem_max"],
            }
            idx.write(json.dumps(rec, sort_keys=True) + "\n")
    stats = make_stats(rows, kept, dropped)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("dropped", "kept")}, sort_keys=True))


def make_stats(rows, kept, dropped):
    counts = sorted(e["value_count"] for e in kept)
    hist = [0] * 256
    for e in kept:
        for b in e["stream"]:
            hist[b] += 1
    return {
        "dataset_id": DATASET_ID,
        "commit": COMMIT,
        "pinned_fonts": len(rows),
        "kept_fonts": len(kept),
        "dropped_fonts": len(dropped),
        "total_values": sum(counts),
        "median_values": statistics.median(counts) if counts else 0,
        "min_values": counts[0] if counts else 0,
        "max_values": counts[-1] if counts else 0,
        "distinct_values": sum(1 for h in hist if h),
        "max_value": max((i for i, h in enumerate(hist) if h), default=0),
        "zero_fraction": hist[0] / max(1, sum(counts)),
        "top_value_fraction": max(hist) / max(1, sum(counts)),
        "kept": [{k: v for k, v in e.items() if k != "stream"} for e in kept],
        "dropped": dropped,
    }


def parse_manifest_series(path: str):
    """Minimal TOML scan for the primary series sample_count/total_size_bytes."""
    out, cur = {}, None
    for line in open(path, encoding="utf-8"):
        s = line.strip()
        if s == "[[series]]":
            cur = {}
            continue
        if s.startswith("[") and s != "[[series]]":
            cur = None
            continue
        if cur is not None and "=" in s:
            k, v = [x.strip() for x in s.split("=", 1)]
            cur[k] = v.strip('"')
            if k == "id":
                out[cur["id"]] = cur
    return out


def verify(args) -> None:
    rows = load_fonts_tsv(args.fonts_tsv)
    check_downloads(args.fonts_tsv, args.download_dir, write_sums=False)
    kept, dropped = derive(rows, args.download_dir)
    if not kept:
        raise SystemExit("verify: no kept fonts")
    index = [json.loads(l) for l in open(args.index, encoding="utf-8")]
    if len(index) != len(kept):
        raise SystemExit(f"verify: index has {len(index)} rows, re-derived {len(kept)}")
    data_root = os.path.abspath(args.data_root)
    total = 0
    distinct_all = set()
    for rec, e in zip(index, kept):
        if rec["source_path"] != e["path"]:
            raise SystemExit(f"verify: order mismatch {rec['source_path']} vs {e['path']}")
        fp = os.path.join(data_root, rec["sample_path"])
        data = open(fp, "rb").read()
        if data != e["stream"]:
            raise SystemExit(f"verify: sample bytes differ for {e['path']}")
        if hashlib.sha256(data).hexdigest() != rec["sha256"]:
            raise SystemExit(f"verify: sha256 mismatch for {fp}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                     ("sample_size_bytes", len(data)), ("value_count", len(data)),
                     ("min", min(data)), ("max", max(data))):
            if rec.get(k) != v:
                raise SystemExit(f"verify: index field {k}={rec.get(k)!r} != {v!r} for {fp}")
        distinct = set(data)
        if len(distinct) < MIN_DISTINCT:
            raise SystemExit(f"verify: degenerate sample {fp} ({len(distinct)} distinct values)")
        if max(data) == 0:
            raise SystemExit(f"verify: all-zero sample {fp}")
        distinct_all |= distinct
        total += len(data)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(out_dir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in index):
        raise SystemExit("verify: stray or missing files in the samples directory")
    stats = json.load(open(args.stats, encoding="utf-8"))
    expect = make_stats(rows, kept, dropped)
    if stats != json.loads(json.dumps(expect)):
        raise SystemExit("verify: ingest_stats.json differs from re-derivation")
    series = parse_manifest_series(args.manifest).get(SERIES_ID)
    if series is None:
        raise SystemExit("verify: series missing from manifest")
    if int(series["sample_count"]) != len(index) or int(series["total_size_bytes"]) != total:
        raise SystemExit(f"verify: manifest sample_count/total_size_bytes {series['sample_count']}/"
                         f"{series['total_size_bytes']} != realized {len(index)}/{total}")
    if total < 100_000:
        raise SystemExit("verify: below the 100 KB floor")
    print(f"verify ok: {len(index)} samples, {total} values, {len(distinct_all)} distinct values, "
          f"median {expect['median_values']} values/sample, {len(dropped)} fonts dropped")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-downloads")
    c.add_argument("--fonts-tsv", required=True)
    c.add_argument("--download-dir", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--fonts-tsv", required=True)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--samples-dir", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-downloads":
        check_downloads(args.fonts_tsv, args.download_dir, write_sums=True)
    elif args.cmd == "build":
        build(args)
    else:
        verify(args)


if __name__ == "__main__":
    main()
