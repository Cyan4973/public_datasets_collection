#!/usr/bin/env python3
"""Independent verification for github_sigrok_dumps_logic_analyzer_sample_words_u8.

Re-derives the capture selection and every word stream straight from the pinned
tarball with its own srzip reader (it does not import scripts/srzip.py), then
checks samples, index rows and manifest totals.
"""
from __future__ import annotations

import collections
import hashlib
import io
import json
import re
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "github_sigrok_dumps_logic_analyzer_sample_words_u8"
SERIES_ID = "logic_sample_word_u8"
COMMIT = "0ad13477abc959d37fc9a5acbd23901c371c9c76"
MIN_WORDS, MAX_WORDS = 1000, 4 * 1024 * 1024
MAX_TOP_SHARE, MIN_DISTINCT = 0.99, 3
EXCLUDED_PREFIXES = ("jtag/olimex_stm32-h103/", "mcs48/hp3478a/")
# Not instrument measurements: synthetic / simulated / demo-driver / change-per-sample event list.
PROVENANCE_PREFIXES = ("graycode/synthetic/", "misc/demo/", "aud/audgen-",
                       "uart/midi/artifically_generated/", "jtag/ejtag/")
PROVENANCE_PATHS = {"sdcard/spi_mode/write_single_block/data_transfer_complete_simulated.sr"}


def provenance_excluded(rel: str) -> bool:
    return rel.startswith(PROVENANCE_PREFIXES) or rel in PROVENANCE_PATHS
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def device_section(text: str) -> dict[str, str] | None:
    """Return the key/values of [device 1] if it is the only device section."""
    sections, cur = {}, None
    for line in text.splitlines():
        line = line.strip()
        m = re.fullmatch(r"\[(.+)\]", line)
        if m:
            cur = m.group(1).strip()
            sections[cur] = {}
        elif cur is not None and "=" in line:
            k, v = line.split("=", 1)
            sections[cur][k.strip()] = v.strip()
    devices = [s for s in sections if s.startswith("device")]
    if devices != ["device 1"]:
        return None
    return sections["device 1"]


def rederive(blob: bytes) -> tuple[str, bytes | None]:
    zf = zipfile.ZipFile(io.BytesIO(blob))
    dev = device_section(zf.read("metadata").decode("utf-8", "replace"))
    if dev is None or dev.get("capturefile") != "logic-1" or dev.get("unitsize") != "1":
        return "regime", None
    if not 1 <= int(dev.get("total probes", "0")) <= 8:
        return "regime", None
    nums = sorted(int(n[len("logic-1-"):]) for n in zf.namelist() if re.fullmatch(r"logic-1-\d+", n))
    if "logic-1" in zf.namelist() and not nums:
        names = ["logic-1"]
    elif nums and nums == list(range(1, len(nums) + 1)) and "logic-1" not in zf.namelist():
        names = [f"logic-1-{i}" for i in nums]
    else:
        return "malformed", None
    size = sum(zf.getinfo(n).file_size for n in names)
    if size < MIN_WORDS:
        return "too_short", None
    if size > MAX_WORDS:
        return "over_cap", None
    words = b"".join(zf.read(n) for n in names)
    counts = collections.Counter(words)
    if max(counts.values()) / len(words) >= MAX_TOP_SHARE:
        return "degenerate", None
    if len(counts) < MIN_DISTINCT:
        return "degenerate", None
    return "keep", words


def main() -> None:
    tarball, data_root, recipe_dir = Path(sys.argv[1]), Path(sys.argv[2]).resolve(), Path(sys.argv[3])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    pinned = {}
    with (recipe_dir / "sources.tsv").open(encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            p, sha = line.rstrip("\n").split("\t")
            pinned[p] = sha

    candidates = {}
    prefix = f"sigrok-dumps-{COMMIT}/"
    with tarfile.open(tarball, "r:gz") as tf:
        for m in tf:
            if not (m.isfile() and m.name.endswith(".sr")):
                continue
            rel = m.name[len(prefix):]
            blob = tf.extractfile(m).read()
            sha = hashlib.sha1(b"blob %d\0" % len(blob) + blob).hexdigest()
            if pinned.get(rel) != sha:
                fail(f"{rel}: tarball blob does not match pinned inventory")
            if rel.startswith(EXCLUDED_PREFIXES) or provenance_excluded(rel):
                continue
            try:
                status, words = rederive(blob)
            except (zipfile.BadZipFile, KeyError, ValueError):
                continue
            if status == "keep":
                candidates[rel] = words
        if tf.pax_headers.get("comment") != COMMIT:
            fail("tarball pax comment does not equal pinned commit")

    # exact-duplicate and same-directory sub-range removal, as documented
    expected, seen = {}, set()
    for rel in sorted(candidates):
        digest = hashlib.sha256(candidates[rel]).hexdigest()
        if digest not in seen:
            seen.add(digest)
            expected[rel] = candidates[rel]
    # sub-range drops are evaluated against the pre-drop set, matching build.
    dropped = set()
    for rel, w in expected.items():
        d = rel.rsplit("/", 1)[0]
        for other, ow in expected.items():
            if other != rel and other.rsplit("/", 1)[0] == d and len(ow) > len(w) and ow.find(w) >= 0:
                dropped.add(rel)
                break
    expected = {k: v for k, v in expected.items() if k not in dropped}

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_src = {}
    for row in rows:
        missing = INDEX_KEYS - row.keys()
        if missing:
            fail(f"index row missing {sorted(missing)}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"bad index typing for {row['sample_path']}")
        by_src[row["source_path"]] = row
    if set(by_src) != set(expected):
        extra = sorted(set(by_src) - set(expected))[:5]
        lost = sorted(set(expected) - set(by_src))[:5]
        fail(f"selection mismatch: index-only={extra} expected-only={lost}")
    if len(rows) != len(by_src):
        fail("duplicate source rows in index")
    for rel in by_src:
        if provenance_excluded(rel) or rel.startswith(EXCLUDED_PREFIXES):
            fail(f"excluded capture present in index: {rel}")

    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*.u8")}
    listed = {Path(r["sample_path"]).name for r in rows}
    if on_disk != listed:
        fail(f"sample files and index differ: {sorted(on_disk ^ listed)[:5]}")

    total, sizes, probe_hist = 0, [], collections.Counter()
    for rel, words in sorted(expected.items()):
        row = by_src[rel]
        path = data_root / row["sample_path"]
        data = path.read_bytes()
        if data != words:
            fail(f"{row['sample_path']} differs from re-derived stream of {rel}")
        if row["sample_size_bytes"] != len(data) or row["value_count"] != len(data):
            fail(f"size fields wrong for {rel}")
        if row.get("sha256") != hashlib.sha256(data).hexdigest():
            fail(f"sha256 field wrong for {rel}")
        counts = collections.Counter(data)
        if len(counts) < MIN_DISTINCT or max(counts.values()) / len(data) >= MAX_TOP_SHARE:
            fail(f"degenerate sample {rel}")
        if row["min"] != min(counts) or row["max"] != max(counts) or row["distinct_words"] != len(counts):
            fail(f"stats fields wrong for {rel}")
        if rel.startswith(EXCLUDED_PREFIXES):
            fail(f"license-excluded capture emitted: {rel}")
        if provenance_excluded(rel):
            fail(f"synthetic/simulated capture emitted: {rel}")
        total += len(data)
        sizes.append(len(data))
        probe_hist[row["enabled_probe_count"]] += 1

    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total > 1_000_000_000 or median < 1000 or total < 100_000:
        fail(f"floors/cap violated total={total} median={median}")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one logic_sample_word_u8 series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    print(json.dumps({"verify": "ok", "samples": len(rows), "total_bytes": total, "median_values": median,
                      "enabled_probe_histogram": dict(sorted(probe_hist.items()))}))


if __name__ == "__main__":
    main()
