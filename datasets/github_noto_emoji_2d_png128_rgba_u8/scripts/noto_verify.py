#!/usr/bin/env python3
"""Independent verifier for github_noto_emoji_2d_png128_rgba_u8.

Re-derives every sample from the local PNGs with separate code (own chunk
walker, flat-buffer unfilter, own statistics), byte-compares each sample,
re-derives the exclusion lists, checks every index field, the sample
directory, the manifest counts and the degenerate-sample rules.

usage: noto_verify.py DATA_ROOT MANIFEST FILES_TSV
"""

from __future__ import annotations

import hashlib
import json
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "github_noto_emoji_2d_png128_rgba_u8"
SERIES_ID = "noto_2d_emoji_rgba_u8"
COMMIT = "99701e07d3d1fe1bdbcdb14964547f0fd592966f"
SIDE = 128
NBYTES = SIDE * SIDE * 4
FILL = 0.80
EXPECTED_FILES = 1711
AGGREGATE_SHA256 = "921b79c0caec54d96060c8bc0a5b0bfd37ed0bd0658ca8daf100f0a1d7c36468"  # keep in sync with scripts/noto.py


class OutOfScope(Exception):
    pass


def blob_id(data: bytes) -> str:
    h = hashlib.sha1()
    h.update(f"blob {len(data)}".encode("ascii") + b"\0")
    h.update(data)
    return h.hexdigest()


def walk(data: bytes):
    """Yield (type, body) for each chunk, checking CRC and framing."""
    assert data.startswith(b"\x89PNG\r\n\x1a\n"), "signature"
    i = 8
    n = len(data)
    last = None
    while i < n:
        length = int.from_bytes(data[i:i + 4], "big")
        kind = data[i + 4:i + 8]
        body = data[i + 8:i + 8 + length]
        crc = int.from_bytes(data[i + 8 + length:i + 12 + length], "big")
        if len(body) != length or zlib.crc32(body, zlib.crc32(kind)) != crc:
            raise ValueError(f"chunk {kind!r} truncated or CRC mismatch")
        i += 12 + length
        last = kind
        yield kind, body
        if kind == b"IEND":
            break
    if last != b"IEND" or i != n:
        raise ValueError("stream does not end exactly at IEND")


def paeth(a: int, b: int, c: int) -> int:
    pa = abs(b - c)
    pb = abs(a - c)
    pc = abs(a + b - 2 * c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode(data: bytes) -> bytes:
    chunks = list(walk(data))
    kind0, ihdr = chunks[0]
    if kind0 != b"IHDR" or len(ihdr) != 13:
        raise ValueError("IHDR not first")
    w = int.from_bytes(ihdr[0:4], "big")
    h = int.from_bytes(ihdr[4:8], "big")
    depth, ctype, comp, filt, lace = ihdr[8], ihdr[9], ihdr[10], ihdr[11], ihdr[12]
    if comp or filt or lace > 1:
        raise ValueError("bad IHDR methods")
    if w != SIDE or h != SIDE:
        raise OutOfScope(f"geometry {w}x{h}")
    if ctype != 6 or depth != 8:
        raise OutOfScope(f"colour_type {ctype} bit_depth {depth}")
    if lace:
        raise OutOfScope("Adam7 interlaced")
    kinds = [k for k, _ in chunks]
    if kinds.count(b"IHDR") != 1 or b"PLTE" in kinds or b"tRNS" in kinds:
        raise ValueError("bad critical chunk set")
    for k in kinds:
        if k[:1].isupper() and k not in (b"IHDR", b"IDAT", b"IEND"):
            raise ValueError(f"unknown critical chunk {k!r}")
    first = kinds.index(b"IDAT")
    run = first
    while run < len(kinds) and kinds[run] == b"IDAT":
        run += 1
    if b"IDAT" in kinds[run:]:
        raise ValueError("IDAT chunks not consecutive")
    d = zlib.decompressobj()
    raw = d.decompress(b"".join(body for k, body in chunks if k == b"IDAT"))
    if not d.eof or d.unused_data:
        raise ValueError("zlib stream incomplete or trailing data")
    stride = SIDE * 4
    if len(raw) != SIDE * (stride + 1):
        raise ValueError("inflated length")
    px = bytearray(SIDE * stride)
    for y in range(SIDE):
        f = raw[y * (stride + 1)]
        src = y * (stride + 1) + 1
        dst = y * stride
        for x in range(stride):
            v = raw[src + x]
            left = px[dst + x - 4] if x >= 4 else 0
            up = px[dst + x - stride] if y else 0
            ul = px[dst + x - stride - 4] if (y and x >= 4) else 0
            if f == 0:
                p = 0
            elif f == 1:
                p = left
            elif f == 2:
                p = up
            elif f == 3:
                p = (left + up) // 2
            elif f == 4:
                p = paeth(left, up, ul)
            else:
                raise ValueError(f"filter {f}")
            px[dst + x] = (v + p) % 256
    return bytes(px)


def stats_of(px: bytes) -> dict:
    hist = [0] * 256
    for v in px:
        hist[v] += 1
    npx = SIDE * SIDE
    transparent = 0
    opaque = 0
    hidden = 0
    colours = set()
    for i in range(0, NBYTES, 4):
        r, g, b, a = px[i], px[i + 1], px[i + 2], px[i + 3]
        colours.add((r, g, b, a))
        if a == 0:
            transparent += 1
            if r or g or b:
                hidden += 1
        elif a == 255:
            opaque += 1
    top = max(hist)
    mode = hist.index(top)
    present = [v for v in range(256) if hist[v]]
    tz = transparent / npx
    mf = top / NBYTES
    return {
        "alpha_zero_fraction": round(tz, 6),
        "alpha_opaque_fraction": round(opaque / npx, 6),
        "modal_byte_value": mode,
        "modal_byte_fraction": round(mf, 6),
        "distinct_byte_values": len(present),
        "distinct_rgba_colours": len(colours),
        "transparent_pixels_with_nonzero_rgb": hidden,
        "high_fill_flag": tz > FILL or mf > FILL,
        "min": present[0],
        "max": present[-1],
    }


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


TONES = ("1f3fb", "1f3fc", "1f3fd", "1f3fe", "1f3ff")
LS_TREE_ENTRIES = 3787
TONE_ONLY_REPRESENTATIVES = 13


def check_selection(frozen: list[list[str]], excluded_tsv: Path) -> dict:
    """Re-derive the whole file selection from the frozen ls-tree data
    (files.tsv + excluded.tsv together list every 2D/png/128 entry)."""
    lines = excluded_tsv.read_text(encoding="ascii").splitlines()
    if lines[0] != "name\tgit_blob_sha1\treason\tsame_as":
        fail("excluded.tsv header")
    excl = [line.split("\t") for line in lines[1:]]
    listing = {}
    for name, blob in [(r[0], r[1]) for r in frozen] + [(r[0], r[1]) for r in excl]:
        if name in listing:
            fail(f"{name} listed twice across files.tsv/excluded.tsv")
        listing[name] = blob
    if len(frozen) + len(excl) != LS_TREE_ENTRIES or len(listing) != LS_TREE_ENTRIES:
        fail(f"{len(frozen)} kept + {len(excl)} excluded != {LS_TREE_ENTRIES} ls-tree entries")

    def seq(name: str) -> tuple[str, ...]:
        return tuple(name[7:-4].split("_"))

    def has_tone(name: str) -> bool:
        return any(c in TONES for c in seq(name))

    def stripped(name: str) -> tuple[str, ...]:
        return tuple(c for c in seq(name) if c not in TONES)

    want = {}  # name -> (reason, same_as); reason None = kept
    owner = {}
    for name in sorted(n for n in listing if n.startswith("emoji_u")):
        b = listing[name]
        if b in owner:
            want[name] = ("duplicate_blob_alias", owner[b])
        else:
            owner[b] = name
    for name in listing:
        if not name.startswith("emoji_u"):
            if listing[name] not in owner:
                fail(f"hyphen-named {name} has no emoji_u twin")
            want[name] = ("hyphen_named_copy", owner[listing[name]])
    groups: dict[tuple[str, ...], list[str]] = {}
    for name in owner.values():
        groups.setdefault(stripped(name), []).append(name)
    reps = []
    for key, members in groups.items():
        plain = [m for m in members if not has_tone(m)]
        if len(plain) > 1:
            fail(f"base {key} has several modifier-free files")
        keeper = plain[0] if plain else min(members)
        if not plain:
            reps.append(keeper)
        for m in members:
            want[m] = (None, None) if m == keeper else ("skin_tone_variant", keeper)

    kept = sorted(n for n, (r, _) in want.items() if r is None)
    if kept != [r[0] for r in frozen]:
        fail("files.tsv differs from the re-derived selection")
    for name, blob, reason, same in excl:
        if want.get(name) != (reason, same):
            fail(f"excluded.tsv row {name}: {reason}/{same}, re-derived {want.get(name)}")
    tone_kept = [n for n in kept if has_tone(n)]
    if sorted(tone_kept) != sorted(reps) or len(reps) != TONE_ONLY_REPRESENTATIVES:
        fail(f"kept files with a tone modifier: {len(tone_kept)}, expected the {TONE_ONLY_REPRESENTATIVES} tone-only representatives")
    kept_set = set(kept)
    for name, blob, reason, same in excl:
        if reason == "skin_tone_variant":
            same_base = [k for k in groups[stripped(name)] if k in kept_set]
            if same_base != [same]:
                fail(f"{name}: base keeps {same_base}, expected exactly [{same}]")
    counts: dict[str, int] = {}
    for r in excl:
        counts[r[2]] = counts.get(r[2], 0) + 1
    return {"excluded_by_reason": counts, "tone_only_representatives": len(reps)}


def main() -> int:
    data_root, manifest_path, files_tsv = (Path(a) for a in sys.argv[1:4])
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare the primary series exactly once")
    series = series[0]
    frozen = [line.split("\t") for line in files_tsv.read_text(encoding="ascii").splitlines()]
    if len(frozen) != EXPECTED_FILES:
        fail(f"files.tsv has {len(frozen)} rows")
    selection = check_selection(frozen, files_tsv.parent / "excluded.tsv")
    print(f"selection_ok kept={len(frozen)} {selection}", flush=True)

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_source = {}
    for row in rows:
        if row["source_file"] in by_source:
            fail(f"duplicate index row {row['source_file']}")
        by_source[row["source_file"]] = row

    png_dir = data_root / "downloads" / DATASET_ID / "png128"
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    expected_rows = []
    out_of_scope = []
    duplicates = []
    first_by_digest = {}
    agg = hashlib.sha256()
    for k, (name, blob) in enumerate(frozen, 1):
        data = (png_dir / name).read_bytes()
        if blob_id(data) != blob:
            fail(f"{name}: git blob mismatch")
        try:
            px = decode(data)
        except OutOfScope as exc:
            out_of_scope.append({"source_file": name, "reason": str(exc)})
            continue
        digest = hashlib.sha256(px).hexdigest()
        if digest in first_by_digest:
            duplicates.append({"source_file": name, "same_raster_as": first_by_digest[digest]})
            continue
        first_by_digest[digest] = name
        st = stats_of(px)
        if st["distinct_byte_values"] < 2 or st["alpha_zero_fraction"] >= 1.0 or st["distinct_rgba_colours"] < 3:
            fail(f"{name}: degenerate raster {st}")
        source = f"2D/png/128/{name}"
        row = by_source.get(source)
        if row is None:
            fail(f"{source} decoded fine but has no index row")
        out_name = name.replace(".png", ".bin")
        expect = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{out_name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": NBYTES,
            "value_count": NBYTES,
            "sample_shape": [SIDE, SIDE, 4],
            "source_git_blob_sha1": blob,
            "source_commit": COMMIT,
            "codepoints": name[7:-4].split("_"),
            "sha256": digest,
        }
        expect.update(st)
        for key, value in expect.items():
            if row.get(key) != value:
                fail(f"{source}: index {key}={row.get(key)!r}, re-derived {value!r}")
        sample = (data_root / row["sample_path"]).read_bytes()
        if sample != px:
            fail(f"{source}: sample bytes differ from re-decoded raster")
        agg.update(f"{out_name}\t{digest}\n".encode("ascii"))
        expected_rows.append(source)
        if k % 500 == 0:
            print(f"verified {k}/{len(frozen)}", flush=True)

    if sorted(expected_rows) != sorted(by_source):
        fail("index rows do not match the re-derived sample set")
    on_disk = sorted(p.name for p in series_dir.iterdir())
    if on_disk != sorted(Path(by_source[s]["sample_path"]).name for s in expected_rows):
        fail("sample directory contents differ from index")
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    ingest = json.loads(stats_path.read_text(encoding="utf-8"))
    if ingest["excluded_pixel_format"] != out_of_scope:
        fail("excluded_pixel_format list differs from re-derivation")
    if ingest["duplicate_decoded_rasters"] != duplicates:
        fail("duplicate_decoded_rasters list differs from re-derivation")
    n = len(expected_rows)
    if series["sample_count"] != n or series["total_size_bytes"] != n * NBYTES:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} != realized {n}/{n * NBYTES}")
    if ingest["aggregate_sha256"] != agg.hexdigest():
        fail("ingest_stats aggregate_sha256 differs from re-derivation")
    if AGGREGATE_SHA256 is not None and agg.hexdigest() != AGGREGATE_SHA256:
        fail(f"aggregate sha256 {agg.hexdigest()} != pinned {AGGREGATE_SHA256}")
    high = sum(1 for s in expected_rows if by_source[s]["high_fill_flag"])
    mean_tz = sum(by_source[s]["alpha_zero_fraction"] for s in expected_rows) / n
    print(
        f"verify_ok samples={n} bytes={n * NBYTES} out_of_scope={len(out_of_scope)} duplicates={len(duplicates)} "
        f"high_fill={high} alpha_zero_mean={mean_tz:.4f} aggregate_sha256={agg.hexdigest()}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
