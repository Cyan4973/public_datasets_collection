#!/usr/bin/env python3
"""Independent verification of the nmrXiv P62 Bruker 800 MHz FID samples.

Does not import the build code or the ZIP helper. Walks the downloaded member
tree, re-parses every acqus with its own reader, re-derives the expected sample
set and names, re-decodes each source fid with struct and byte-compares it with
the emitted sample, and checks the index, the acqus YMAX_a/YMIN_a, value
statistics, duplicates and the manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "nmrxiv_p62_bruker_800mhz_fid_i32"
COMMON = {"DTYPA": "0", "BYTORDA": "0", "PARMODE": "0", "INSTRUM": "<spect>", "SOLVENT": "<CDCl3>", "GRPDLY": "76"}
SERIES = {
    "bruker800_1h_zg30_fid_i32": {"NUC1": "<1H>", "PULPROG": "<zg30>", "TD": "65536", "NS": "32", "SW_h": "16025.641025641"},
    "bruker800_13c_zgzrse_fid_i32": {"NUC1": "<13C>", "PULPROG": "<zgzrse>", "TD": "102400", "SW_h": "50000"},
}
EXPECTED = {"bruker800_1h_zg30_fid_i32": 18, "bruker800_13c_zgzrse_fid_i32": 18}
# Every acqus in the 1-D experiments must fall in one of these buckets.
EXPECTED_TALLY = {"bruker800_1h_zg30_fid_i32": 18, "bruker800_13c_zgzrse_fid_i32": 18, "solvent:<CD3CN>": 6, "pulsecal.2": 15}


def read_acqus(path: Path) -> dict:
    text = path.read_text(encoding="latin-1")
    params = dict(re.findall(r"^##\$(\w+)=[ \t]*([^\r\n]*?)[ \t]*$", text, flags=re.M))
    m = re.search(r"^##TITLE=.*?Version[ \t]+([0-9][0-9a-z.]*)", text, flags=re.M | re.I)
    params["_topspin"] = m.group(1) if m else ""
    return params


def read_cd_names(cd: bytes) -> dict[str, tuple[int, int]]:
    """Own minimal central-directory walk: member name -> (crc32, uncompressed size)."""
    out: dict[str, tuple[int, int]] = {}
    pos = 0
    while pos < len(cd):
        if cd[pos:pos + 4] != b"PK\x01\x02":
            raise ValueError(f"bad central-directory signature at {pos}")
        crc, _csize, usize, nlen, xlen, clen = struct.unpack_from("<IIIHHH", cd, pos + 16)
        name = cd[pos + 46:pos + 46 + nlen].decode("utf-8")
        if name in out:
            raise ValueError(f"duplicate member name {name}")
        out[name] = (crc, usize)
        pos += 46 + nlen + xlen + clen
    return out


def name_for(fid: Path, members: Path) -> str:
    rel = fid.relative_to(members).parts  # ('data', <folder...>, <expno>, 'fid')
    folder = " / ".join(rel[1:-2])
    num = {int(x) for x in re.findall(r"Compound[ _](\d+)", folder)}
    code = set(re.findall(r"YAC_(\d[A-Z])\b", folder.replace("_NMReDATA", " NMReDATA")))
    if len(num) != 1 or len(code) != 1:
        raise ValueError(f"cannot name {fid}")
    return "C%02d_YAC_%s__%s" % (num.pop(), code.pop(), rel[-2])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    members = root / "downloads" / DATASET_ID / "members"
    errors: list[str] = []

    expected: dict[str, tuple[str, Path, dict]] = {}
    tally: dict[str, int] = {}
    # Candidate 1-D experiments come from the archive's central directory (not
    # from the local tree: excluded experiments have no local fid by design).
    cd_names = read_cd_names((root / "downloads" / DATASET_ID / "zip" / "central_directory.bin").read_bytes())
    dirs = {n.rsplit("/", 1)[0] for n in cd_names if n.endswith("/fid")}
    cand = sorted(d for d in dirs if f"{d}/acqus" in cd_names and f"{d}/ser" not in cd_names and f"{d}/acqu2s" not in cd_names)
    print(f"cd_members {len(cd_names)} fid_dirs {len(dirs)} one_d_candidates {len(cand)}")
    if len(cand) != sum(EXPECTED_TALLY.values()):
        errors.append(f"{len(cand)} 1-D candidates in the central directory, expected {sum(EXPECTED_TALLY.values())}")
    for d in cand:
        rel = "/".join([x for x in d.split("/") if x][1:])
        acq = members / rel / "acqus"
        exp = acq.parent
        if not acq.is_file():
            errors.append(f"missing local acqus for candidate {d}")
            continue
        raw = acq.read_bytes()
        if (zlib.crc32(raw), len(raw)) != cd_names[f"{d}/acqus"]:
            errors.append(f"{acq}: CRC32/size differ from the central directory")
        p = read_acqus(acq)
        series = next((s for s, r in SERIES.items() if p.get("NUC1") == r["NUC1"] and p.get("PULPROG") == r["PULPROG"]), None)
        if series is None:
            key = p.get("PULPROG", "?").strip("<>")
        elif p.get("SOLVENT") != COMMON["SOLVENT"]:
            key = f"solvent:{p.get('SOLVENT')}"
        else:
            key = series
            bad = {k: p.get(k) for k, v in {**COMMON, **SERIES[series]}.items() if p.get(k) != v}
            if p["_topspin"] != "3.2.b.71":
                bad["topspin"] = p["_topspin"]
            if bad:
                errors.append(f"{acq}: selected experiment violates invariants {bad}")
            name = name_for(exp / "fid", members)
            if name in expected:
                errors.append(f"duplicate sample name {name}")
            expected[name] = (series, exp / "fid", p)
            fid_raw = (exp / "fid").read_bytes() if (exp / "fid").is_file() else b""
            if (zlib.crc32(fid_raw), len(fid_raw)) != cd_names[f"{d}/fid"]:
                errors.append(f"{exp / 'fid'}: missing or CRC32/size differ from the central directory")
        tally[key] = tally.get(key, 0) + 1
    if tally != EXPECTED_TALLY:
        errors.append(f"acqus tally {tally} != {EXPECTED_TALLY}")

    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    seen, digests, crcs = set(), set(), set()
    totals = {s: 0 for s in SERIES}
    counts = {s: 0 for s in SERIES}
    stats = {s: [0, 0, 1 << 40, -(1 << 40)] for s in SERIES}  # values, |v|>32767, min, max
    for row in rows:
        sid = row.get("sample_id")
        if sid in seen:
            errors.append(f"duplicate sample id {sid}")
        seen.add(sid)
        if sid not in expected:
            errors.append(f"unexpected sample {sid}")
            continue
        series, src_path, p = expected[sid]
        td = int(p["TD"])
        for key, want in (("dataset_id", DATASET_ID), ("series_id", series), ("numeric_kind", "int"), ("bit_width", 32),
                          ("endianness", "little"), ("element_size_bytes", 4), ("value_count", td), ("sample_size_bytes", 4 * td),
                          ("sample_path", f"samples/{DATASET_ID}/{series}/{sid}.i32")):
            if row.get(key) != want:
                errors.append(f"{sid}: index {key}={row.get(key)!r} want {want!r}")
        src = src_path.read_bytes()
        if len(src) < 4 * td:
            errors.append(f"{sid}: source fid has {len(src)} bytes < 4*TD")
            continue
        crc = f"{zlib.crc32(src) & 0xFFFFFFFF:08x}"
        if crc != row.get("source_crc32"):
            errors.append(f"{sid}: source CRC32 differs from the index")
        crcs.add(crc)
        values = struct.unpack(f"<{td}i", src[: 4 * td])
        sample = (root / row["sample_path"]).read_bytes()
        if sample != struct.pack(f"<{td}i", *values):
            errors.append(f"{sid}: sample bytes differ from the decoded source fid")
            continue
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row.get("sha256"):
            errors.append(f"{sid}: sha256 mismatch")
        digests.add(digest)
        vmin, vmax = min(values), max(values)
        if (vmin, vmax) != (row.get("min"), row.get("max")):
            errors.append(f"{sid}: index min/max mismatch")
        if (vmin, vmax) != (int(p["YMIN_a"]), int(p["YMAX_a"])):
            errors.append(f"{sid}: min/max differ from acqus YMIN_a/YMAX_a")
        distinct = len(set(values))
        if distinct < td // 4:
            errors.append(f"{sid}: degenerate ({distinct} distinct values)")
        big = sum(1 for v in values if v > 32767 or v < -32768)
        if big < td // 20 or max(-vmin, vmax) < 1 << 18:
            errors.append(f"{sid}: hollow at 32 bits ({big} values beyond int16, peak {max(-vmin, vmax)})")
        st = stats[series]
        st[0] += td
        st[1] += big
        st[2], st[3] = min(st[2], vmin), max(st[3], vmax)
        totals[series] += len(sample)
        counts[series] += 1
    missing = sorted(set(expected) - seen)
    if missing:
        errors.append(f"{len(missing)} expected samples missing, e.g. {missing[:3]}")
    if len(digests) != len(rows) or len(crcs) != len(rows):
        errors.append("duplicate sample payloads or source members")
    if counts != EXPECTED:
        errors.append(f"per-series counts {counts} != {EXPECTED}")
    for s in SERIES:
        on_disk = list((root / "samples" / DATASET_ID / s).glob("*"))
        if len(on_disk) != counts[s]:
            errors.append(f"{s}: {len(on_disk)} files on disk vs {counts[s]} index rows")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    by_id = {s["id"]: s for s in manifest["series"]}
    for s in SERIES:
        m = by_id.get(s)
        if m is None:
            errors.append(f"manifest series {s} missing")
            continue
        if m["sample_count"] != counts[s] or m["total_size_bytes"] != totals[s]:
            errors.append(f"manifest {s}: {m['sample_count']}/{m['total_size_bytes']} != realized {counts[s]}/{totals[s]}")

    for key in sorted(tally):
        print(f"acqus_tally {tally[key]:4d} {key}")
    for s, st in stats.items():
        print(f"{s}: samples={counts[s]} bytes={totals[s]} values={st[0]} min={st[2]} max={st[3]} frac_beyond_int16={st[1] / max(st[0], 1):.3f}")
    if errors:
        for e in errors[:40]:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify ok")


if __name__ == "__main__":
    main()
