#!/usr/bin/env python3
"""Independently re-derive every function-day sample from the Azure Functions
Trace 2019 tar.xz and check sample bytes, index, ingest stats, skip lists and
manifest totals.

Independent of the builder: a raw lzma.LZMADecompressor (FORMAT_XZ) fed in
1 MiB chunks drives a hand-written ustar/pax/GNU-longname walker (no tarfile);
rows are split from the selected members' bytes with bytes.split, counts are
parsed with int() on bytes, the modal value comes from a plain dict tally and
the samples are packed with struct '<1440H'. Exact-duplicate removal is
re-derived with its own payload -> first-occurrence map in (day, source_row)
order and checked against filtered/<id>/skipped_duplicate_rows.tsv.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import re
import struct
import tomllib
from pathlib import Path

SERIES_ID = "invocations_per_minute_u16"
MINUTES = 1440
PACK = struct.Struct("<%dH" % MINUTES)
TRIGGERS = {b"http", b"timer", b"event", b"queue", b"storage", b"orchestration", b"others"}
HEX64 = re.compile(rb"^[0-9a-f]{64}$")
MEMBER_RE = re.compile(r"^invocations_per_function_md\.anon\.d(\d\d)\.csv$")
HEADER = b",".join([b"HashOwner", b"HashApp", b"HashFunction", b"Trigger"]
                   + [str(i).encode() for i in range(1, MINUTES + 1)])


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def octal(field: bytes) -> int:
    text = field.rstrip(b"\0 ").strip()
    return int(text, 8) if text else 0


def iter_tar(path: Path, wanted):
    """Yield (name, size, typeflag, payload-or-None) walking the tar stream."""
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    buf = bytearray()
    state = "header"
    cur: dict = {}
    long_name = None
    pax_name = None
    zero_blocks = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if chunk:
                if dec.eof:
                    fail("data after the end of the xz stream")
                buf += dec.decompress(chunk)
            elif not dec.eof:
                fail("truncated xz stream")
            while True:
                if state == "header":
                    if len(buf) < 512:
                        break
                    block = bytes(buf[:512])
                    del buf[:512]
                    if block == b"\0" * 512:
                        zero_blocks += 1
                        continue
                    if zero_blocks:
                        fail("tar data after end-of-archive marker")
                    if octal(block[148:156]) != sum(block[:148]) + 8 * 32 + sum(block[156:]):
                        fail("tar header checksum mismatch")
                    name = block[:100].split(b"\0", 1)[0].decode("utf-8")
                    if block[257:263] == b"ustar\0":  # POSIX prefix field (GNU tar uses it for atime/ctime)
                        prefix = block[345:500].split(b"\0", 1)[0].decode("utf-8")
                        if prefix:
                            name = prefix + "/" + name
                    flag = block[156:157]
                    if flag not in (b"L", b"x", b"g"):
                        if long_name is not None:
                            name, long_name = long_name, None
                        if pax_name is not None:
                            name, pax_name = pax_name, None
                    size = octal(block[124:136])
                    keep = flag in (b"L", b"x") or (flag in (b"0", b"\0") and wanted(name))
                    cur = {"name": name, "size": size, "flag": flag, "keep": keep,
                           "data": bytearray(), "left": size, "pad": (-size) % 512}
                    state = "body"
                elif state == "body":
                    if cur["left"]:
                        if not buf:
                            break
                        take = min(len(buf), cur["left"])
                        if cur["keep"]:
                            cur["data"] += buf[:take]
                        del buf[:take]
                        cur["left"] -= take
                        if cur["left"]:
                            continue
                    state = "pad"
                else:  # pad
                    if len(buf) < cur["pad"]:
                        break
                    del buf[:cur["pad"]]
                    state = "header"
                    flag, data = cur["flag"], bytes(cur["data"])
                    if flag == b"L":
                        long_name = data.split(b"\0", 1)[0].decode("utf-8")
                    elif flag == b"x":
                        for rec in data.decode("utf-8").split("\n"):
                            if " path=" in rec:
                                pax_name = rec.split(" path=", 1)[1]
                    elif flag != b"g":
                        yield cur["name"], cur["size"], flag, (data if cur["keep"] else None)
            if not chunk:
                break
    if state != "header" or buf:
        fail("tar stream ends inside a member")
    if dec.unused_data:
        fail("trailing bytes after xz stream")
    if zero_blocks < 2:
        fail("missing tar end-of-archive marker")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--first-day", type=int, required=True)
    ap.add_argument("--last-day", type=int, required=True)
    ap.add_argument("--max-mode-share-percent", type=int, required=True)
    ap.add_argument("--expect-invocation-files", type=int, required=True)
    ap.add_argument("--min-samples", type=int, default=1000)
    args = ap.parse_args()

    data_root = Path(args.data_root)
    samples_dir = data_root / "samples" / args.dataset_id / SERIES_ID
    index_path = data_root / "index" / args.dataset_id / "samples.jsonl"
    stats_path = data_root / "filtered" / args.dataset_id / "ingest_stats.json"
    modal_path = data_root / "filtered" / args.dataset_id / "skipped_modal_rows.tsv"
    dup_path = data_root / "filtered" / args.dataset_id / "skipped_duplicate_rows.tsv"
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    index = {}
    for line in index_path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["sample_path"] in index:
            fail(f"duplicate index path {row['sample_path']}")
        index[row["sample_path"]] = row

    wanted_days = set(range(args.first_day, args.last_day + 1))

    def wanted(name: str) -> bool:
        m = MEMBER_RE.match(name)
        return bool(m) and int(m.group(1)) in wanted_days

    expected_paths: set[str] = set()
    modal_lines: list[str] = []
    over_list: list[dict] = []
    members: list[dict] = []
    per_day: dict[str, dict] = {}
    kept_zero = kept_values = 0
    max_kept = 0
    over_255 = 0
    first_seen: dict[bytes, str] = {}
    copies: dict[str, int] = {}
    first_trigger: dict[str, str] = {}
    dup_lines: list[str] = []
    kept_hist: dict[int, int] = {}
    kept_trig: dict[str, int] = {}
    seen_days = set()
    for name, size, flag, data in iter_tar(Path(args.source), wanted):
        members.append({"name": name, "size": size})
        if data is None:
            continue
        day = int(MEMBER_RE.match(name).group(1))
        seen_days.add(day)
        tag = f"d{day:02d}"
        lines = data.split(b"\n")
        if lines[-1] != b"" or lines[0] != HEADER:
            fail(f"{name}: bad header or final newline")
        rows = kept = over = modal = dup = dup_same_day = 0
        for row_no, line in enumerate(lines[1:-1], start=1):
            parts = line.split(b",")
            if len(parts) != MINUTES + 4:
                fail(f"{tag} row {row_no}: field count {len(parts)}")
            if not all(HEX64.match(p) for p in parts[:3]) or parts[3] not in TRIGGERS:
                fail(f"{tag} row {row_no}: bad key columns")
            values = []
            for p in parts[4:]:
                if not p or not p.isdigit():
                    fail(f"{tag} row {row_no}: bad count {p!r}")
                values.append(int(p))
            rows += 1
            top = max(values)
            func = parts[2][:16].decode()
            trig = parts[3].decode()
            if top > 65535:
                over += 1
                over_list.append({"day": tag, "source_row": row_no, "max": top})
                continue
            tally: dict[int, int] = {}
            for v in values:
                tally[v] = tally.get(v, 0) + 1
            best = sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            if best[1] * 100 >= args.max_mode_share_percent * MINUTES:
                modal += 1
                modal_lines.append(f"{tag}\t{row_no}\t{trig}\t{func}\t{best[0]}\t{best[1]}")
                continue
            payload = PACK.pack(*values)
            sname = f"{tag}_r{row_no:06d}.u16"
            prior = first_seen.get(payload)
            if prior is not None:
                dup += 1
                if prior[:3] == tag:
                    dup_same_day += 1
                copies[prior] += 1
                dup_lines.append(f"{tag}\t{row_no}\t{trig}\t{func}\t{prior}")
                continue
            first_seen[payload] = sname
            copies[sname] = 1
            first_trigger[sname] = trig
            kept += 1
            kept_trig[trig] = kept_trig.get(trig, 0) + 1
            for v, c in tally.items():
                kept_hist[v] = kept_hist.get(v, 0) + c
            rel = f"samples/{args.dataset_id}/{SERIES_ID}/{sname}"
            expected_paths.add(rel)
            irow = index.get(rel)
            if irow is None:
                fail(f"missing index row for {rel}")
            disk = (data_root / rel).read_bytes()
            if disk != payload:
                fail(f"sample bytes differ: {rel}")
            zeros = tally.get(0, 0)
            exp = {"dataset_id": args.dataset_id, "series_id": SERIES_ID, "numeric_kind": "uint",
                   "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                   "sample_size_bytes": 2 * MINUTES, "value_count": MINUTES, "day": tag,
                   "source_row": row_no, "trigger": trig, "hash_function": func,
                   "hash_owner": parts[0][:16].decode(), "hash_app": parts[1][:16].decode(),
                   "min": min(values), "max": top, "sum": sum(values), "zero_count": zeros,
                   "distinct": len(tally), "mode_value": best[0], "mode_count": best[1],
                   "sha256": hashlib.sha256(payload).hexdigest()}
            for key, value in exp.items():
                if irow.get(key) != value:
                    fail(f"{rel}: index {key}={irow.get(key)!r} expected {value!r}")
            if len(tally) < 2:
                fail(f"{rel}: constant sample emitted")
            kept_zero += zeros
            kept_values += MINUTES
            max_kept = max(max_kept, top)
            over_255 += sum(c for v, c in tally.items() if v > 255)
        if rows != kept + over + modal + dup:
            fail(f"{tag}: row accounting does not add up")
        per_day[tag] = {"rows": rows, "kept": kept, "over": over, "modal": modal, "dup": dup, "dup_same_day": dup_same_day}
        print(f"{tag}: rows={rows} kept={kept} over_u16={over} modal={modal} dup={dup} dup_same_day={dup_same_day}",
              flush=True)

    if seen_days != wanted_days:
        fail(f"selected days missing from archive: {sorted(wanted_days - seen_days)}")
    if sum(1 for m in members if MEMBER_RE.match(m["name"])) != args.expect_invocation_files:
        fail("unexpected number of invocation files in archive")
    if [(m["name"], m["size"]) for m in members] != [(m["name"], m["size"]) for m in stats["archive_members"]]:
        fail("archive member list differs from ingest_stats.json")

    if set(index) != expected_paths:
        fail(f"index has {len(set(index) - expected_paths)} unexpected rows")
    on_disk = {f"samples/{args.dataset_id}/{SERIES_ID}/{p.name}" for p in samples_dir.iterdir()}
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {len(on_disk - expected_paths)} stray, {len(expected_paths - on_disk)} missing")

    for tag, d in per_day.items():
        s = stats["per_day"][tag]
        if (s["rows"], s["kept"], s["skipped_over_u16"], s["skipped_modal"], s["skipped_exact_duplicate"],
                s["skipped_exact_duplicate_of_same_day"]) != (d["rows"], d["kept"], d["over"], d["modal"], d["dup"],
                                                              d["dup_same_day"]):
            fail(f"{tag}: per-day counters differ from ingest_stats.json")
    if [(o["day"], o["source_row"], o["max"]) for o in stats["skipped_over_u16"]] != \
            [(o["day"], o["source_row"], o["max"]) for o in over_list]:
        fail("skipped_over_u16 list differs")
    disk_modal = modal_path.read_text(encoding="utf-8").splitlines()
    if disk_modal[1:] != modal_lines:
        fail("skipped_modal_rows.tsv differs from re-derived list")
    disk_dup = dup_path.read_text(encoding="utf-8").splitlines()
    if disk_dup[0] != "day\tsource_row\ttrigger\thash_function_prefix\tfirst_sample_name" or disk_dup[1:] != dup_lines:
        fail("skipped_duplicate_rows.tsv differs from re-derived list")
    if (stats["rows_skipped_exact_duplicate"] != len(dup_lines)
            or stats["rows_skipped_exact_duplicate_of_same_day"] != sum(d["dup_same_day"] for d in per_day.values())
            or stats["kept_distinct_vectors"] != len(first_seen) or len(first_seen) != len(expected_paths)):
        fail("duplicate-row statistics differ")
    top_rep = sorted(copies.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    if [(r["first_sample_name"], r["copies"], r["trigger"]) for r in stats["most_repeated_vectors"]] != \
            [(k, c, first_trigger[k]) for k, c in top_rep]:
        fail("most_repeated_vectors differs")
    if stats["rows_total"] != sum(d["rows"] for d in per_day.values()) or stats["rows_kept"] != len(expected_paths) \
            or stats["rows_skipped_modal"] != len(modal_lines) or stats["rows_skipped_over_u16"] != len(over_list):
        fail("ingest_stats row totals differ")
    if kept_values and round(kept_zero / kept_values, 6) != stats["zero_fraction_kept"]:
        fail("kept zero fraction differs")
    if stats["kept_values_over_255"] != over_255 or stats["kept_max"] != max_kept:
        fail("kept range statistics differ")
    if stats["kept_values_over_4095"] != sum(c for v, c in kept_hist.items() if v > 4095):
        fail("kept_values_over_4095 differs")
    top10 = sorted(kept_hist.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    if [tuple(x) for x in stats["kept_value_top10_share"]] != [(v, round(c / kept_values, 6)) for v, c in top10]:
        fail("kept_value_top10_share differs")
    if stats["kept_trigger_counts"] != dict(sorted(kept_trig.items())):
        fail("kept_trigger_counts differs")
    if stats["sample_count"] != len(expected_paths) or stats["total_size_bytes"] != len(expected_paths) * 2 * MINUTES:
        fail("ingest_stats sample_count/total_size_bytes differ")
    shas = [r["sha256"] for r in index.values()]
    if len(set(shas)) != len(shas):
        fail("two index rows share a sha256")
    disk_digests = set()
    for p in samples_dir.iterdir():
        digest = hashlib.sha256(p.read_bytes()).digest()
        if digest in disk_digests:
            fail(f"byte-identical sample files: {p.name}")
        disk_digests.add(digest)

    n = len(expected_paths)
    if n < args.min_samples:
        fail(f"only {n} samples")
    if max_kept <= 255:
        fail("no kept value needs more than 8 bits")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest lacks the series")
    if series[0]["sample_count"] != n or series[0]["total_size_bytes"] != n * 2 * MINUTES:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != {n}/{n * 2 * MINUTES}")
    print(f"verify ok samples={n} bytes={n * 2 * MINUTES} zero_fraction_kept={kept_zero / kept_values:.6f} "
          f"max={max_kept} values_over_255={over_255} skipped_exact_duplicates={len(dup_lines)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
