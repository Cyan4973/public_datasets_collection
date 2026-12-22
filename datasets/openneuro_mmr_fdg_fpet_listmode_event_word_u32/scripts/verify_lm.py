#!/usr/bin/env python3
"""Independent verification for openneuro_mmr_fdg_fpet_listmode_event_word_u32.

Does not import the build module. Re-derives each sample from the downloaded
listmode window with struct.iter_unpack, compares byte-for-byte, and checks
PETLINK semantics, degeneracy, floors, index rows and manifest totals.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "openneuro_mmr_fdg_fpet_listmode_event_word_u32"
SERIES_ID = "event_word_u32"
OFFSET = 4 * 1024 ** 3
LENGTH = 16 * 1024 ** 2
N_PROJ, N_VIEWS, N_SINO = 344, 252, 4084
N_BINS = N_PROJ * N_VIEWS * N_SINO
MIN_EVENTS = 3_900_000
PF_LO, PF_HI = 0.55, 0.90
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    print(f"VERIFY FAIL: {msg}")
    sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--pins", required=True)
    a = ap.parse_args()
    root = a.data_root
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series event_word_u32")
    ms = prim[0]
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"]) != ("uint", 32, "little"):
        fail("manifest series type mismatch")

    pins = []
    with open(a.pins) as fh:
        for line in fh:
            if line.strip() and not line.startswith("#"):
                f = line.rstrip("\n").split("\t")
                pins.append((f[0], f[1], int(f[2]), f[3]))
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        rows = [json.loads(l) for l in fh if l.strip()]
    if len(rows) != len(pins):
        fail(f"{len(rows)} index rows for {len(pins)} pinned acquisitions")
    by_subj = {r.get("subject"): r for r in rows}
    if sorted(by_subj) != sorted(p[0] for p in pins):
        fail("index subjects do not match pins")

    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir) if f.endswith(".bin"))
    if len(on_disk) != len(rows):
        fail(f"{len(on_disk)} sample files on disk, {len(rows)} index rows")

    total_bytes = 0
    counts = []
    digests = set()
    for subj, group, bf_size, etag in pins:
        r = by_subj[subj]
        for k in REQUIRED:
            if k not in r:
                fail(f"{subj}: index row lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 32, "little", 4):
            fail(f"{subj}: index type fields wrong")
        if (r["window_byte_offset"], r["window_byte_length"], r["source_etag"], r["source_size_bytes"],
                r["administration_group"]) != (OFFSET, LENGTH, etag, bf_size, group):
            fail(f"{subj}: index window/source fields do not match pins")
        stem = f"{subj}_run-001_listmode"
        wpath = os.path.join(root, "downloads", DATASET_ID, "windows", f"{stem}.off{OFFSET}.len{LENGTH}.bin")
        with open(wpath, "rb") as fh:
            raw = fh.read()
        if len(raw) != LENGTH:
            fail(f"{subj}: window size {len(raw)}")
        wsha = hashlib.sha256(raw).hexdigest()
        if wsha != r["window_sha256"]:
            fail(f"{subj}: window sha256 differs from index")
        with open(wpath + ".ok") as fh:
            if fh.read().strip() != wsha:
                fail(f"{subj}: window sha256 differs from download record")

        ev = []
        tags = [0, 0, 0, 0]
        last_ms = -1
        n_ms = 0
        for (w,) in struct.iter_unpack("<I", raw):
            if w >> 31 == 0:
                ev.append(w)
            else:
                c = (w >> 29) & 3
                tags[c] += 1
                if c == 0:
                    t = w & 0x1FFFFFFF
                    if t <= last_ms:
                        fail(f"{subj}: elapsed-ms tags not strictly increasing")
                    last_ms = t
                    n_ms += 1
        if n_ms == 0:
            fail(f"{subj}: no elapsed-ms tag")
        n = len(ev)
        if n < MIN_EVENTS:
            fail(f"{subj}: {n} events < {MIN_EVENTS}")
        if n + sum(tags) != LENGTH // 4:
            fail(f"{subj}: word accounting")
        payload = struct.pack(f"<{n}I", *ev)
        spath = os.path.join(root, r["sample_path"])
        with open(spath, "rb") as fh:
            sample = fh.read()
        if sample != payload:
            fail(f"{subj}: sample bytes differ from independent re-derivation")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != r["sha256"] or sha in digests:
            fail(f"{subj}: sample sha256 mismatch or duplicate sample")
        digests.add(sha)
        if r["value_count"] != n or r["sample_size_bytes"] != 4 * n or os.path.getsize(spath) != 4 * n:
            fail(f"{subj}: value_count/sample_size_bytes mismatch")
        if r["min"] != min(ev) or r["max"] != max(ev):
            fail(f"{subj}: min/max mismatch")

        # PETLINK semantics
        prompts = sum(1 for w in ev if w & 0x40000000)
        pf = prompts / n
        if not PF_LO <= pf <= PF_HI or prompts != r["prompt_count"]:
            fail(f"{subj}: prompt fraction {pf:.4f} / count mismatch")
        addrs = [w & 0x3FFFFFFF for w in ev]
        amax = max(addrs)
        if amax >= N_BINS:
            fail(f"{subj}: bin address {amax} >= {N_BINS}")
        radial = set(x % N_PROJ for x in addrs)
        sino = set(x // (N_PROJ * N_VIEWS) for x in addrs)
        views = set((x // N_PROJ) % N_VIEWS for x in addrs)
        if len(radial) < 300 or len(views) < N_VIEWS or len(sino) < 4000:
            fail(f"{subj}: address coverage radial={len(radial)} views={len(views)} sinograms={len(sino)}")

        # degeneracy
        srt = sorted(ev)
        distinct = 1
        run = best = 1
        for x, y in zip(srt, srt[1:]):
            if x == y:
                run += 1
                best = max(best, run)
            else:
                distinct += 1
                run = 1
        nondec = sum(1 for x, y in zip(ev, ev[1:]) if y >= x) / (n - 1)
        if distinct < n // 2 or best > n // 1000 or not 0.3 < nondec < 0.7:
            fail(f"{subj}: degenerate (distinct={distinct} top={best} nondec={nondec:.3f})")
        print(f"{subj} [{group}] OK events={n} prompt_fraction={pf:.4f} distinct={distinct} top={best} "
              f"nondec={nondec:.3f} radial={len(radial)} sinograms={len(sino)} tags(time,dt,gantry,ctrl)={tags}")
        total_bytes += 4 * n
        counts.append(n)

    counts.sort()
    median = counts[len(counts) // 2]
    if sum(counts) < 10_000 or median < 1_000:
        fail("acceptance floors")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify OK: samples={len(rows)} total_bytes={total_bytes} total_values={sum(counts)} median_values={median}")


if __name__ == "__main__":
    main()
