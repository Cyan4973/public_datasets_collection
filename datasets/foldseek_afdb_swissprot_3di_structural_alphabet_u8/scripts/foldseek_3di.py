#!/usr/bin/env python3
"""Foldseek AFDB Swiss-Prot 3Di structural-alphabet codes -> uint8 samples.

Subcommands (pure standard library):
  verify-members  check the six extracted members against pinned size/sha256
  extract  stream the pinned afdb_swissprot.tar.gz ('r|gz') and write only the
           six MMseqs-database members this recipe uses; check pinned sizes and
           sha256 values (called by download.sh)
  build    decode afdb_swissprot_ss with its .index/.dbtype and the .lookup;
           emit one uint8 sample per protein with >= MIN_LEN residues
  verify   independently re-derive every sample (seek-based reads, separate
           parser) and check bytes, alphabet, floors, degeneracy and manifest
  selftest build a synthetic MMseqs database + tarball and run extract/build/
           verify logic on it
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "foldseek_afdb_swissprot_3di_structural_alphabet_u8"
SERIES_ID = "foldseek_3di_state_u8"
MIN_LEN = 1000
# Foldseek 3Di alphabet: 20 states written with the amino-acid letters.
ALPHABET = frozenset(b"ACDEFGHIKLMNPQRSTVWY")
# Every lookup name must match NAME_RE (canonical or UniProt isoform model).
NAME_RE = re.compile(r"^AF-([A-Z0-9]+(?:-[0-9]+)?)-F1-model_v6$")
# Selection: canonical Swiss-Prot entries only. Isoform models
# (AF-<acc>-<n>-F1-model_v6) of one gene are near-duplicate 3Di strings of the
# canonical entry, so they are skipped to keep one sample per protein.
CANONICAL_RE = re.compile(r"^AF-([A-Z0-9]+)-F1-model_v6$")

# Pinned members of afdb_swissprot.tar.gz (upload Tue, 07 Oct 2025 11:39:42 GMT,
# etag 8df3daa78179a1e5911701eb2b97e7d3-186, afdb_swissprot.version = "v6\t2025_03").
MEMBERS = {
    "afdb_swissprot_ss": (218602219, "fd5629f64ab806376cfc3bc6319f8615311e2b502f8fee300fbb54b668eb9971"),
    "afdb_swissprot_ss.index": (13563621, "69fbbe738b4d783506bf24660d022a6302e8a0ba38136debd19c1a57ec8ebba5"),
    "afdb_swissprot_ss.dbtype": (4, "df3f619804a92fdb4057192dc43dd748ea778adc52bc498ce80524c014b81119"),
    "afdb_swissprot.index": (13563621, "69fbbe738b4d783506bf24660d022a6302e8a0ba38136debd19c1a57ec8ebba5"),
    "afdb_swissprot.dbtype": (4, "df3f619804a92fdb4057192dc43dd748ea778adc52bc498ce80524c014b81119"),
    "afdb_swissprot.lookup": (24344409, "e120da91a796fb7aef1ed992b7771ea81be8b9f8b3535b092210270489763f54"),
}
EXPECTED_ENTRIES = 590183


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------- extract
def cmd_extract(args) -> int:
    tarball = Path(args.tarball)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    members = MEMBERS if not args.unpinned else {k: (None, None) for k in MEMBERS}
    seen: set[str] = set()
    names: list[str] = []
    with tarfile.open(tarball, mode="r|gz") as tf:
        for m in tf:
            names.append(m.name)
            name = m.name[2:] if m.name.startswith("./") else m.name
            if name not in members:
                continue
            if not m.isreg():
                raise SystemExit(f"member {m.name!r} is not a regular file")
            if name in seen:
                raise SystemExit(f"duplicate member {m.name!r}")
            size, _ = members[name]
            if size is not None and m.size != size:
                raise SystemExit(f"member {name} size {m.size} != pinned {size}")
            src = tf.extractfile(m)
            assert src is not None
            part = out / (name + ".part")
            h = hashlib.sha256()
            n = 0
            with part.open("wb") as dst:
                for chunk in iter(lambda: src.read(1 << 22), b""):
                    dst.write(chunk)
                    h.update(chunk)
                    n += len(chunk)
            if n != m.size:
                raise SystemExit(f"member {name} truncated: {n} of {m.size}")
            _, digest = members[name]
            if digest is not None and h.hexdigest() != digest:
                part.unlink()
                raise SystemExit(f"member {name} sha256 {h.hexdigest()} != pinned {digest}")
            part.replace(out / name)
            seen.add(name)
            print(f"extracted {name} bytes={n} sha256={h.hexdigest()}")
    missing = sorted(set(members) - seen)
    if missing:
        raise SystemExit(f"tarball lacks members {missing}; members seen: {names}")
    print(f"tar members seen ({len(names)}): {' '.join(names)}")
    # Semantic validation of what was extracted.
    db = open_db(out, None if args.unpinned else EXPECTED_ENTRIES)
    print(f"validated entries={len(db['index'])} kept>={MIN_LEN}: "
          f"{sum(1 for _, _, L in db['index'] if L - 2 >= MIN_LEN)}")
    return 0


def cmd_verify_members(args) -> int:
    out = Path(args.out_dir)
    for name, (size, digest) in MEMBERS.items():
        f = out / name
        if not f.is_file() or f.stat().st_size != size:
            raise SystemExit(f"member {name} missing or wrong size")
        got = sha256_file(f)
        if got != digest:
            raise SystemExit(f"member {name} sha256 {got} != pinned {digest}")
    print(f"all {len(MEMBERS)} members match pinned size and sha256")
    return 0


# ------------------------------------------------------------------- build
def read_dbtype(path: Path) -> int:
    raw = path.read_bytes()
    if len(raw) != 4:
        raise SystemExit(f"{path.name}: dbtype must be 4 bytes, got {len(raw)}")
    return struct.unpack("<i", raw)[0]


def parse_index(path: Path) -> list[tuple[int, int, int]]:
    rows = []
    with path.open("r", encoding="ascii") as f:
        for ln, line in enumerate(f, 1):
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 3:
                raise SystemExit(f"{path.name}:{ln}: expected 3 tab fields")
            rows.append((int(parts[0]), int(parts[1]), int(parts[2])))
    return rows


def parse_lookup(path: Path) -> dict[int, str]:
    out: dict[int, str] = {}
    with path.open("r", encoding="ascii") as f:
        for ln, line in enumerate(f, 1):
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 3:
                raise SystemExit(f"{path.name}:{ln}: expected 3 tab fields")
            key = int(parts[0])
            if key in out:
                raise SystemExit(f"{path.name}:{ln}: duplicate key {key}")
            out[key] = parts[1]
    return out


def open_db(mdir: Path, pinned_count: int | None) -> dict:
    """Load and structurally validate the _ss database (build-side parser)."""
    for name in ("afdb_swissprot_ss.dbtype", "afdb_swissprot.dbtype"):
        dbtype = read_dbtype(mdir / name)
        # MMseqs2 stores the extended flags (bit 0 = zstd COMPRESSED) in the
        # upper 16 bits; base type 0 = amino-acid sequence alphabet.
        base, ext = dbtype & 0xFFFF, (dbtype >> 16) & 0xFFFF
        if base != 0:
            raise SystemExit(f"{name}: base dbtype {base} != 0 (sequence)")
        if ext != 0:
            # The pinned snapshot is uncompressed (dbtype 00000000). A
            # compressed/indexed variant would need per-entry zstd decoding:
            # refuse instead of guessing.
            raise SystemExit(f"{name}: extended dbtype flags {ext:#x} set (compressed?); not supported")
    index = parse_index(mdir / "afdb_swissprot_ss.index")
    aa_index = parse_index(mdir / "afdb_swissprot.index")
    if pinned_count is not None and len(index) != pinned_count:
        raise SystemExit(f"index has {len(index)} entries, expected {pinned_count}")
    if index != aa_index:
        # Same keys, offsets and lengths => every 3Di string has exactly the
        # residue count of its amino-acid sequence.
        raise SystemExit("_ss.index differs from the amino-acid .index (3Di/aa length mismatch)")
    keys = [k for k, _, _ in index]
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise SystemExit("index keys not strictly increasing")
    ss_size = (mdir / "afdb_swissprot_ss").stat().st_size
    pos = 0
    for k, off, length in index:
        if off != pos or length < 3:
            raise SystemExit(f"key {k}: non-contiguous or empty entry (off={off} len={length})")
        pos = off + length
    if pos != ss_size:
        raise SystemExit(f"index covers {pos} bytes, data file has {ss_size}")
    lookup = parse_lookup(mdir / "afdb_swissprot.lookup")
    if set(lookup) != set(keys):
        raise SystemExit("lookup keys differ from index keys")
    accs = {}
    for k, name in lookup.items():
        m = NAME_RE.match(name)
        if not m:
            raise SystemExit(f"lookup key {k}: unexpected name {name!r}")
        if m.group(1) in accs:
            raise SystemExit(f"duplicate accession {m.group(1)}")
        accs[m.group(1)] = k
    return {"index": index, "lookup": lookup}


def iter_entries(mdir: Path, db: dict):
    data = (mdir / "afdb_swissprot_ss").read_bytes()
    for k, off, length in db["index"]:
        e = data[off:off + length]
        if not e.endswith(b"\n\x00"):
            raise SystemExit(f"key {k}: entry does not end with '\\n\\0'")
        body = e[:-2]
        bad = set(body) - ALPHABET
        if bad:
            raise SystemExit(f"key {k}: bytes outside the 3Di alphabet: {sorted(bad)}")
        name = db["lookup"][k]
        m = CANONICAL_RE.match(name)
        yield k, (m.group(1) if m else None), NAME_RE.match(name).group(1), body


def paths(args):
    root = Path(args.repo_root)
    data = Path(args.data_dir)
    data = data if data.is_absolute() else root / data
    return {
        "data": data,
        "members": data / "downloads" / DATASET_ID / "members",
        "samples": data / "samples" / DATASET_ID / SERIES_ID,
        "index": data / "index" / DATASET_ID / "samples.jsonl",
        "filtered": data / "filtered" / DATASET_ID,
    }


def cmd_build(args) -> int:
    p = paths(args)
    pinned = None if args.unpinned else EXPECTED_ENTRIES
    if not args.unpinned:
        for name, (size, digest) in MEMBERS.items():
            f = p["members"] / name
            if not f.is_file() or f.stat().st_size != size:
                raise SystemExit(f"missing or wrong-size member {f}; run download.sh")
    db = open_db(p["members"], pinned)
    sdir = p["samples"]
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.u8"):
        old.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    rows = []
    lens_all = []
    sym = collections.Counter()
    below = 0
    iso_skipped = 0
    iso_short = 0
    for k, acc, full_acc, body in iter_entries(p["members"], db):
        lens_all.append(len(body))
        if len(body) < MIN_LEN:
            below += 1
            if acc is None:
                iso_short += 1
            continue
        if acc is None:  # UniProt isoform model: not emitted
            iso_skipped += 1
            continue
        out = sdir / f"{acc}.u8"
        out.write_bytes(body)
        sym.update(body)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(p["data"])),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(body),
            "value_count": len(body),
            "min": min(body),
            "max": max(body),
            "distinct_values": len(set(body)),
            "accession": acc,
            "afdb_model": db["lookup"][k],
            "mmseqs_key": k,
            "sha256": hashlib.sha256(body).hexdigest(),
        })
    with p["index"].open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    kept = sorted(r["value_count"] for r in rows)
    stats = {
        "entries_total": len(lens_all),
        "entries_kept": len(rows),
        "entries_canonical_kept": len(rows),
        "entries_isoform_skipped": iso_skipped,
        "entries_isoform_below_min_len": iso_short,
        "entries_below_min_len": below,
        "min_len": MIN_LEN,
        "kept_values": sum(kept),
        "kept_len_min": kept[0] if kept else 0,
        "kept_len_median": kept[len(kept) // 2] if kept else 0,
        "kept_len_max": kept[-1] if kept else 0,
        "symbol_counts": {chr(c): v for c, v in sorted(sym.items())},
    }
    (p["filtered"] / "build_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "symbol_counts"}))
    return 0


# ------------------------------------------------------------------ verify
def cmd_verify(args) -> int:
    """Independent re-derivation: seek-based reads, own index/lookup parsing."""
    p = paths(args)
    mdir = p["members"]
    errors: list[str] = []
    if not args.unpinned:
        for name, (size, digest) in MEMBERS.items():
            f = mdir / name
            if not f.is_file() or f.stat().st_size != size or sha256_file(f) != digest:
                errors.append(f"member {name} missing or not matching pinned sha256")
        if errors:
            raise SystemExit("\n".join(errors))
    for name in ("afdb_swissprot_ss.dbtype", "afdb_swissprot.dbtype"):
        if (mdir / name).read_bytes() != b"\x00\x00\x00\x00":
            raise SystemExit(f"{name} is not the uncompressed sequence dbtype 0")
    if (mdir / "afdb_swissprot_ss.index").read_bytes() != (mdir / "afdb_swissprot.index").read_bytes():
        raise SystemExit("3Di index != amino-acid index")
    names = {}
    for line in (mdir / "afdb_swissprot.lookup").read_text(encoding="ascii").splitlines():
        key, name, _ = line.split("\t")
        names[key] = name
    expected = []  # (relpath, bytes)
    with (mdir / "afdb_swissprot_ss").open("rb") as f:
        for line in (mdir / "afdb_swissprot_ss.index").read_text(encoding="ascii").splitlines():
            key, off, length = line.split("\t")
            off, length = int(off), int(length)
            nres = length - 2
            if nres < MIN_LEN:
                continue
            f.seek(off)
            raw = f.read(length)
            if len(raw) != length or raw[-2:] != b"\n\x00":
                raise SystemExit(f"key {key}: bad terminator or short read")
            body = raw[:nres]
            if not set(body) <= ALPHABET:
                raise SystemExit(f"key {key}: non-3Di byte")
            name = names[key]
            if not (name.startswith("AF-") and name.endswith("-F1-model_v6")):
                raise SystemExit(f"key {key}: unexpected model name {name}")
            acc = name[3:-len("-F1-model_v6")]
            if "-" in acc:  # UniProt isoform model (AF-<acc>-<n>-F1): excluded
                continue
            expected.append((f"samples/{DATASET_ID}/{SERIES_ID}/{acc}.u8", body))
    rows = [json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(expected):
        raise SystemExit(f"index rows {len(rows)} != expected {len(expected)}")
    on_disk = sorted(x.name for x in p["samples"].glob("*"))
    if len(on_disk) != len(expected):
        raise SystemExit(f"{len(on_disk)} files in sample dir, expected {len(expected)}")
    bases = collections.Counter(rel.rsplit("/", 1)[1][:-3].split("-")[0] for rel, _ in expected)
    shared = [b for b, c in bases.items() if c > 1]
    if shared:
        raise SystemExit(f"{len(shared)} base accessions emitted more than once, e.g. {shared[:5]}")
    if any("-" in x for x in on_disk):
        raise SystemExit("isoform-named sample file present")
    digests = collections.Counter()
    pooled = collections.Counter()
    total = 0
    sizes = []
    required = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                "endianness", "element_size_bytes", "sample_size_bytes", "value_count")
    for row, (rel, body) in zip(rows, expected):
        for fld in required:
            if fld not in row:
                raise SystemExit(f"index row lacks {fld}")
        if row["sample_path"] != rel:
            raise SystemExit(f"order/name mismatch: {row['sample_path']} vs {rel}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            raise SystemExit(f"bad type fields in {rel}")
        data = (p["data"] / rel).read_bytes()
        if data != body:
            raise SystemExit(f"{rel}: bytes differ from source entry")
        if row["sample_size_bytes"] != len(data) or row["value_count"] != len(data):
            raise SystemExit(f"{rel}: size fields wrong")
        if row.get("sha256") != hashlib.sha256(data).hexdigest():
            raise SystemExit(f"{rel}: sha256 field wrong")
        if row.get("min") != min(data) or row.get("max") != max(data):
            raise SystemExit(f"{rel}: min/max fields wrong")
        if len(set(data)) < 2:
            raise SystemExit(f"{rel}: constant sample")
        digests[row["sha256"]] += 1
        pooled.update(data)
        total += len(data)
        sizes.append(len(data))
    sizes.sort()
    median = sizes[len(sizes) // 2] if sizes else 0
    if total < 10000 and total < 100 * 1024:
        raise SystemExit("below aggregate floor")
    if median < 1000:
        raise SystemExit(f"median sample {median} < 1000")
    top_share = max(pooled.values()) / total
    if top_share >= 0.8:
        raise SystemExit(f"pooled top symbol share {top_share:.3f} >= 0.8")
    if len(pooled) < 15:
        raise SystemExit(f"only {len(pooled)} distinct 3Di states in the pooled stream")
    dup = sum(v - 1 for v in digests.values())
    if dup > 0.05 * len(rows):
        raise SystemExit(f"{dup} byte-identical duplicate samples (> 5%)")
    if not args.unpinned:
        man = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
        ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
        if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
            raise SystemExit(f"manifest counts {ser['sample_count']}/{ser['total_size_bytes']} "
                             f"!= realized {len(rows)}/{total}")
    print(json.dumps({"samples": len(rows), "total_bytes": total, "median": median,
                      "max": sizes[-1], "distinct_states": len(pooled),
                      "pooled_top_share": round(top_share, 4), "duplicates": dup}))
    print("verify OK")
    return 0


# ---------------------------------------------------------------- selftest
def cmd_selftest(args) -> int:
    import io
    import random
    import shutil
    work = Path(args.work)
    if work.exists():
        shutil.rmtree(work)
    rnd = random.Random(7)
    letters = sorted(ALPHABET)
    ss = bytearray(); idx = []; lk = []
    truth = {}
    iso_long = 0
    for i in range(40):
        key = 10 + i * 7
        n = rnd.choice([5, 999, 1000, 1001, 1500, 2700])
        acc = f"Q{i:05d}"
        if i in (3, 4, 17):
            # isoform models: i=3 and 17 forced long (>= MIN_LEN), never emitted
            acc = f"Q{i - 1:05d}-{i}"
            n = 1200 if i != 4 else 7
            iso_long += n >= MIN_LEN
        body = bytes(rnd.choice(letters) for _ in range(n))
        idx.append(f"{key}\t{len(ss)}\t{n + 2}\n")
        ss += body + b"\n\x00"
        lk.append(f"{key}\tAF-{acc}-F1-model_v6\t{key}\n")
        if n >= MIN_LEN and "-" not in acc:
            truth[acc] = body
    assert iso_long == 2
    files = {
        "afdb_swissprot": b"junk-aa",
        "afdb_swissprot_ca": b"junk-ca",
        "afdb_swissprot_ss": bytes(ss),
        "afdb_swissprot_ss.index": "".join(idx).encode(),
        "afdb_swissprot.index": "".join(idx).encode(),
        "afdb_swissprot_ss.dbtype": b"\0\0\0\0",
        "afdb_swissprot.dbtype": b"\0\0\0\0",
        "afdb_swissprot.lookup": "".join(lk).encode(),
    }
    tarpath = work / "t.tar.gz"
    work.mkdir(parents=True)
    order = list(files)
    rnd.shuffle(order)  # members in arbitrary order
    with tarfile.open(tarpath, "w:gz") as tf:
        for name in order:
            ti = tarfile.TarInfo(name); ti.size = len(files[name])
            tf.addfile(ti, io.BytesIO(files[name]))
    data = work / "data"
    mdir = data / "downloads" / DATASET_ID / "members"
    ns = argparse.Namespace(tarball=str(tarpath), out_dir=str(mdir), unpinned=True)
    cmd_extract(ns)
    for name in MEMBERS:
        assert (mdir / name).read_bytes() == files[name], name
    assert not (mdir / "afdb_swissprot_ca").exists()
    bn = argparse.Namespace(repo_root=str(work), data_dir=str(data), unpinned=True, manifest="")
    cmd_build(bn)
    cmd_verify(bn)
    got = {x.stem: x.read_bytes() for x in (data / "samples" / DATASET_ID / SERIES_ID).glob("*.u8")}
    assert got == truth, "sample mismatch"
    assert not any("-" in a for a in got), "isoform entry emitted"
    st = json.loads((data / "filtered" / DATASET_ID / "build_stats.json").read_text())
    assert st["entries_isoform_skipped"] == 2 and st["entries_canonical_kept"] == len(truth), st
    # negative: corrupt one byte to a non-alphabet value -> build must fail
    bad = bytearray(files["afdb_swissprot_ss"]); bad[3] = ord("B")
    (mdir / "afdb_swissprot_ss").write_bytes(bytes(bad))
    try:
        cmd_build(bn)
    except SystemExit as e:
        print(f"negative test ok: {e}")
    else:
        raise AssertionError("alphabet violation not detected")
    # negative: compressed dbtype flag -> refuse
    (mdir / "afdb_swissprot_ss").write_bytes(files["afdb_swissprot_ss"])
    (mdir / "afdb_swissprot_ss.dbtype").write_bytes(struct.pack("<i", 1 << 16))
    try:
        cmd_build(bn)
    except SystemExit as e:
        print(f"negative test ok: {e}")
    else:
        raise AssertionError("compressed dbtype not refused")
    print(f"selftest OK: {len(truth)} samples of 40 entries")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract"); e.add_argument("--tarball", required=True)
    e.add_argument("--out-dir", required=True); e.add_argument("--unpinned", action="store_true")
    vm = sub.add_parser("verify-members"); vm.add_argument("--out-dir", required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True); s.add_argument("--data-dir", required=True)
        s.add_argument("--manifest", default=""); s.add_argument("--unpinned", action="store_true")
    t = sub.add_parser("selftest"); t.add_argument("--work", required=True)
    args = ap.parse_args()
    return {"extract": cmd_extract, "build": cmd_build, "verify": cmd_verify,
            "selftest": cmd_selftest, "verify-members": cmd_verify_members}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
