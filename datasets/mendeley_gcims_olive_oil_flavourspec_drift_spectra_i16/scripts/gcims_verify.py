"""Verify: re-derive every sample independently of the build path.

Reader B: the standard-library zipfile module opened on a sparse view of the
original 3,339,745,846-byte zip in which only the downloaded central-directory
tail and the 21 downloaded member spans are mapped at their original offsets
(zipfile parses the EOCD/central directory itself, re-derives the selection,
inflates each member and checks its CRC-32).
Decoder B: regex header parsing and payload located from the parsed header
length; statistics recomputed with different formulations. Every sample is
byte-compared and every index/ingest statistic and manifest total re-checked.
"""
from __future__ import annotations

import collections
import hashlib
import io
import json
import os
import re
import sys
import tomllib
import zipfile
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gcims_pins as P  # noqa: E402


class SparseZip(io.RawIOBase):
    """Read-only file object of a given total size with only some byte ranges mapped."""

    def __init__(self, size: int, regions: list[tuple[int, bytes]]):
        super().__init__()
        self.size = size
        self.regions = sorted(regions, key=lambda r: r[0])
        self.pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        base = {0: 0, 1: self.pos, 2: self.size}[whence]
        self.pos = max(0, base + offset)
        return self.pos

    def readinto(self, buf) -> int:
        want = min(len(buf), self.size - self.pos)
        if want <= 0:
            return 0
        for start, data in self.regions:
            if start <= self.pos < start + len(data):
                rel = self.pos - start
                chunk = data[rel:rel + want]
                buf[:len(chunk)] = chunk
                self.pos += len(chunk)
                return len(chunk)
        raise OSError(f"read of unmapped zip offset {self.pos}")


HEADER_RE = re.compile(r"^(?P<k>[A-Za-z][A-Za-z ]*?) +=[ ]+(?P<v>.*)$")


def decode_b(raw: bytes, fname: str) -> bytes:
    text_len = raw.index(b"\x00")
    lines = raw[:text_len].decode("cp1252").split("\n")
    if lines[-1] != "":
        raise SystemExit(f"{fname}: header not newline-terminated")
    fields = {}
    for line in lines[:-1]:
        m = HEADER_RE.match(line)
        if not m:
            raise SystemExit(f"{fname}: unparsable header line {line!r}")
        fields[m["k"]] = m["v"]
    if list(fields) != P.HEADER_KEYS:
        raise SystemExit(f"{fname}: header keys {list(fields)}")
    for k, v in P.EXPECTED_HEADER.items():
        if fields[k] != v:
            raise SystemExit(f"{fname}: {k} = {fields[k]!r}")
    if not P.timestamp_matches(fields["Timestamp"], fname):
        raise SystemExit(f"{fname}: timestamp {fields['Timestamp']}")
    rows, cols = int(fields["Chunks count"]), int(fields["Chunk sample count"])
    header_len = len("\n".join(lines).encode("cp1252")) + 1  # text + NUL
    payload = raw[header_len:]
    if len(payload) != rows * cols * 2 or (rows, cols) != (P.CHUNKS, P.SAMPLES_PER_CHUNK):
        raise SystemExit(f"{fname}: payload {len(payload)} for {rows}x{cols}")
    return payload


def stats_b(payload: bytes) -> dict:
    a = array("h", payload)
    if sys.byteorder == "big":
        a.byteswap()
    n = len(a)
    srt = sorted(a)
    neg = next((i for i, v in enumerate(srt) if v >= 0), n)
    lo_big = next((i for i, v in enumerate(srt) if v >= -255), n)
    hi_big = n - next((i for i, v in enumerate(reversed(srt)) if v <= 255), n)
    distinct = len(set(srt))
    mode_n = max(collections.Counter(srt).values())
    cols = P.SAMPLES_PER_CHUNK
    w0, w1 = P.RIP_WINDOW
    rip_rows, row_max = 0, []
    for r in range(0, n, cols):
        row = a[r:r + cols]
        win = max(row[w0:w1 + 1])
        before = max(row[:w0])
        after = max(row[w1 + 1:])
        if win > before and win >= after:
            rip_rows += 1
        row_max.append(max(win, before, after))
    row_max.sort()
    return {
        "value_count": n, "min": srt[0], "max": srt[-1], "distinct": distinct,
        "mode_share": round(mode_n / n, 6),
        "n_abs_gt_255": lo_big + (n - hi_big), "n_negative": neg,
        "sum": sum(a), "rip_row_share": round(rip_rows / len(row_max), 6),
        "median_row_max": row_max[len(row_max) // 2], "min_row_max": row_max[0],
    }


def main() -> None:
    data_root = Path(os.environ["DATA_ROOT"])
    dl = Path(os.environ["DOWNLOAD_DIR"])
    samples_root = Path(os.environ["SAMPLES_DIR"])
    index_path = Path(os.environ["INDEX_DIR"]) / "samples.jsonl"
    stats_path = Path(os.environ["FILTER_DIR"]) / "ingest_stats.json"
    recipe_dir = Path(os.environ["RECIPE_DIR"])

    tail = (dl / "fr9t5fkkvz-3.cd_tail.bin").read_bytes()
    if hashlib.sha256(tail).hexdigest() != P.CD_TAIL_SHA256:
        raise SystemExit("central-directory tail sha256 mismatch")
    regions = [(P.CD_OFFSET, tail)]
    for country, oil, fname, offset, span, *_ in P.SELECTION:
        data = (dl / "members" / P.span_filename(country, oil, fname)).read_bytes()
        if len(data) != span:
            raise SystemExit(f"{fname}: span length")
        regions.append((offset, data))
    zf = zipfile.ZipFile(SparseZip(P.ZIP_SIZE, regions))
    infos = zf.infolist()
    if len(infos) != P.ZIP_ENTRIES:
        raise SystemExit(f"zipfile sees {len(infos)} entries")

    # Re-derive the selection with zipfile's view of the central directory.
    by = collections.defaultdict(lambda: collections.defaultdict(list))
    for zi in infos:
        country, oil, fname = zi.filename.removeprefix(P.MEMBER_PREFIX).split("/")
        by[country][oil].append((fname, zi))
    derived = []
    for country in P.COUNTRIES:
        oils = sorted(by[country])
        # evenly spaced folder indices: floor(k * (N - 1) / 6 + 1/2), k = 0..6
        picks = [(2 * k * (len(oils) - 1) + 6) // 12 for k in range(P.PER_COUNTRY)]
        if len(set(picks)) != P.PER_COUNTRY:
            raise SystemExit(f"{country}: duplicate folder picks {picks}")
        for i in picks:
            fname, zi = min(by[country][oils[i]], key=lambda t: t[0])
            derived.append((country, oils[i], fname, zi))
    if [(c, o, f) for c, o, f, _ in derived] != [tuple(r[:3]) for r in P.SELECTION]:
        raise SystemExit("zipfile-derived selection differs from pins")

    index_rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index_rows) != P.SAMPLE_COUNT:
        raise SystemExit(f"index has {len(index_rows)} rows")
    ingest = json.loads(stats_path.read_text(encoding="utf-8"))
    per_sample = {s["sample"]: s for s in ingest["per_sample"]}
    out_dir = samples_root / P.SERIES_ID
    expected_files = {P.sample_stem(*r[:3]) + ".bin" for r in P.SELECTION}
    actual_files = {p.name for p in out_dir.iterdir()}
    if actual_files != expected_files:
        raise SystemExit(f"sample directory mismatch: extra={sorted(actual_files - expected_files)} "
                         f"missing={sorted(expected_files - actual_files)}")

    hashes, total, all_vals, all_big, all_neg = set(), 0, 0, 0, 0
    for (country, oil, fname, zi), row in zip(derived, index_rows):
        raw = zf.read(zi)  # zipfile checks the CRC-32
        if len(raw) != zi.file_size:
            raise SystemExit(f"{fname}: size")
        payload = decode_b(raw, fname)
        stem = P.sample_stem(country, oil, fname)
        sample_path = out_dir / f"{stem}.bin"
        if sample_path.read_bytes() != payload:
            raise SystemExit(f"{stem}: sample bytes differ from independent decode")
        st = stats_b(payload)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in hashes:
            raise SystemExit(f"{stem}: duplicate payload")
        hashes.add(digest)
        expect_row = {
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID,
            "sample_path": sample_path.relative_to(data_root).as_posix(),
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(payload),
            "value_count": len(payload) // 2, "sample_shape": [P.CHUNKS, P.SAMPLES_PER_CHUNK],
            "min": st["min"], "max": st["max"], "sha256": digest,
            "country": country, "oil_id": oil, "run_timestamp": P.timestamp_from_fname(fname),
            "source_member": zi.filename,
        }
        for k, v in expect_row.items():
            if row.get(k) != v:
                raise SystemExit(f"{stem}: index {k}={row.get(k)!r} expected {v!r}")
        ps = per_sample.get(stem)
        if ps is None:
            raise SystemExit(f"{stem}: missing from ingest stats")
        for k in ("value_count", "min", "max", "distinct", "mode_share", "n_abs_gt_255",
                  "n_negative", "sum", "rip_row_share", "median_row_max", "min_row_max"):
            if ps[k] != st[k]:
                raise SystemExit(f"{stem}: ingest {k}={ps[k]} recomputed {st[k]}")
        if (st["min"] == st["max"] or st["distinct"] < P.MIN_DISTINCT or st["mode_share"] > P.MAX_MODE_SHARE
                or st["rip_row_share"] < P.MIN_RIP_ROW_SHARE or st["median_row_max"] < P.MIN_RIP_MEDIAN):
            raise SystemExit(f"{stem}: degenerate or misaligned run {st}")
        total += len(payload)
        all_vals += st["value_count"]
        all_big += st["n_abs_gt_255"]
        all_neg += st["n_negative"]
        print(f"  ok {stem}: min={st['min']} max={st['max']} distinct={st['distinct']} "
              f"|v|>255={st['n_abs_gt_255'] / st['value_count']:.4%} neg={st['n_negative'] / st['value_count']:.4%}")

    if total != P.TOTAL_SAMPLE_BYTES:
        raise SystemExit(f"total bytes {total}")
    if (ingest["samples"], ingest["total_bytes"], ingest["values"]) != (P.SAMPLE_COUNT, total, all_vals):
        raise SystemExit("ingest summary totals mismatch")
    if (ingest["frac_abs_gt_255"], ingest["frac_negative"]) != (round(all_big / all_vals, 6), round(all_neg / all_vals, 6)):
        raise SystemExit("ingest summary fractions mismatch")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primaries) != 1 or primaries[0]["id"] != P.SERIES_ID:
        raise SystemExit("manifest must declare exactly the one primary series")
    s = primaries[0]
    if (s["sample_count"], s["total_size_bytes"]) != (P.SAMPLE_COUNT, total):
        raise SystemExit(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                         f"!= realized {P.SAMPLE_COUNT}/{total}")
    print(f"verify ok samples={P.SAMPLE_COUNT} bytes={total} values={all_vals} "
          f"|v|>255={all_big / all_vals:.4%} neg={all_neg / all_vals:.4%}")


if __name__ == "__main__":
    main()
