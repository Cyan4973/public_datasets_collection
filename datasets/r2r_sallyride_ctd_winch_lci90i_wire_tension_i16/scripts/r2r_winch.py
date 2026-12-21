#!/usr/bin/env python3
"""R/V Sally Ride CTD-winch (Markey CAST-6-125, LCI-90i) wire-tension recipe helper.

Subcommands
  check   validate downloaded R2R bags (license, device, member list, sizes, md5)
  build   stream each bag, decode LCI-90i 'RD' records of every daily
          hydro-winch-fwd log, keep logs with at least one real cast
          (max |payout| >= 100 m) and emit tension as little-endian int16
  verify  independently re-derive every sample with a separate line-based
          parser and compare bytes, index rows and manifest totals
  selftest  exercise both record parsers on a synthetic log

Pure standard library. Payload archives are streamed ('r|gz'); nothing is
extracted to disk.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import os
import re
import sys
import tarfile
import tomllib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "r2r_sallyride_ctd_winch_lci90i_wire_tension_i16"
SERIES_ID = "sallyride_ctd_winch_wire_tension_i16"
LICENSES = {"Creative Commons - Public Domain Mark 1.0"}
DEVICE_PREFIX = "Markey CAST-6"
MEMBER_RE = re.compile(r"^data/hydro-winch-fwd_\d{14}\.raw$")
MIN_MAX_ABS_PAYOUT_M = 100.0
MAX_MALFORMED_FRACTION = 0.01
MIN_RECORDS = 1000

# One LCI-90i 'RD' (read data) record as logged by the SIO winch logger:
#   NNRD,YYYY-MM-DDThh:mm:ss.fff,TTTTTTTT,SSSSSSSS,PPPPPP.P,CCCC<CR>
# tension (lbs) and speed (m/min) are 8-character signed integers, payout (m)
# is an 8-character signed fixed-point decimal. CCCC is the decimal sum of
# all bytes from NN up to and including the comma before CCCC.
# The logger prefixes each line with a host epoch and binary framing bytes,
# so the record is matched as the tail of a '\n'-terminated line.
RECORD_RE = re.compile(
    rb"(\d\dRD,\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3},"
    rb"(-\d{7}|\d{8}),(?:-\d{7}|\d{8}),(-\d{5}\.\d|\d{6}\.\d),)(\d{1,5})\r$",
    re.MULTILINE,
)


# ----------------------------------------------------------------------------
# paths and tables


def data_root(repo_root: Path, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else repo_root / p


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:] if line.strip()]


def load_tables(recipe_dir: Path):
    sources = read_tsv(recipe_dir / "sources.tsv")
    members = read_tsv(recipe_dir / "members.tsv")
    by_cruise: dict[str, list[dict]] = {}
    for m in members:
        by_cruise.setdefault(m["cruise_id"], []).append(m)
    for s in sources:
        assert len(by_cruise[s["cruise_id"]]) == int(s["member_count"]), s["cruise_id"]
        assert sum(int(m["size_bytes"]) for m in by_cruise[s["cruise_id"]]) == int(
            s["payload_oxum"].split(".")[0]
        ), s["cruise_id"]
    return sources, by_cruise


def bag_path(root: Path, src: dict) -> Path:
    return root / "downloads" / DATASET_ID / f"{src['cruise_id']}_{src['fileset_id']}_winch.tar.gz"


def sample_rel(src: dict, member_path: str) -> str:
    stem = Path(member_path).name.removesuffix(".raw")
    return f"samples/{DATASET_ID}/{SERIES_ID}/{src['cruise_id']}__{stem}.i16le.bin"


# ----------------------------------------------------------------------------
# bag streaming


def iter_bag(path: Path, src: dict, members: list[dict]):
    """Yield (member_row, payload_bytes) for every data member after checking
    bag-info, file-info, sizes and md5 against the pinned tables."""
    expected = {m["member_path"]: m for m in members}
    prefix = f"{src['cruise_id']}/{src['fileset_id']}/"
    seen_info = False
    seen_fileinfo = False
    seen: set[str] = set()
    with tarfile.open(path, mode="r|gz") as tf:
        for ti in tf:
            if not ti.name.startswith(prefix):
                raise SystemExit(f"{path.name}: unexpected member {ti.name}")
            rel = ti.name[len(prefix):]
            if ti.isdir():
                continue
            if not ti.isfile():
                raise SystemExit(f"{path.name}: non-regular member {ti.name}")
            payload = tf.extractfile(ti).read()
            if rel == "bag-info.txt":
                info = dict(
                    line.split(": ", 1) for line in payload.decode("utf-8").splitlines() if ": " in line
                )
                lic = info.get("R2R-License", "")
                dev = info.get("R2R-DeviceModel", "")
                checks = {
                    "license": lic in LICENSES,
                    "device": dev.startswith(DEVICE_PREFIX),
                    "cruise": info.get("R2R-CruiseID") == src["cruise_id"],
                    "fileset": info.get("R2R-FilesetID") == src["fileset_id"],
                    "type": info.get("R2R-DeviceType") == "winch",
                    "raw": info.get("R2R-ProcessType", "").startswith("0"),
                    "oxum": info.get("Payload-Oxum") == src["payload_oxum"],
                }
                bad = [k for k, ok in checks.items() if not ok]
                if bad:
                    raise SystemExit(f"{path.name}: bag-info check failed {bad}: license={lic!r} device={dev!r}")
                seen_info = True
            elif rel == "file-info.txt":
                listed = {}
                for line in payload.decode("utf-8").splitlines():
                    if line.strip():
                        _fid, md5, p, size = line.split("\t")
                        listed[p] = (int(size), md5)
                want = {p: (int(m["size_bytes"]), m["md5"]) for p, m in expected.items()}
                if listed != want:
                    raise SystemExit(f"{path.name}: file-info.txt differs from pinned members.tsv")
                seen_fileinfo = True
            elif rel.startswith("data/"):
                if not (seen_info and seen_fileinfo):
                    raise SystemExit(f"{path.name}: data member before bag-info/file-info")
                if not MEMBER_RE.match(rel) or rel not in expected:
                    raise SystemExit(f"{path.name}: unexpected data member {rel} (not a pinned hydro-winch-fwd log)")
                m = expected[rel]
                if len(payload) != int(m["size_bytes"]):
                    raise SystemExit(f"{path.name}: size mismatch {rel}")
                if hashlib.md5(payload).hexdigest() != m["md5"]:
                    raise SystemExit(f"{path.name}: md5 mismatch {rel}")
                seen.add(rel)
                yield m, payload
    if seen != set(expected):
        raise SystemExit(f"{path.name}: missing members {sorted(set(expected) - seen)}")


# ----------------------------------------------------------------------------
# build-side parser (regex)


def parse_regex(payload: bytes):
    """Return (tension array('h'), stats dict)."""
    tension = array.array("h")
    append = tension.append
    max_abs_payout = 0.0
    valid = 0
    bad_checksum = 0
    out_of_range = 0
    for m in RECORD_RE.finditer(payload):
        body = m.group(1)
        if sum(body) != int(m.group(4)):
            bad_checksum += 1
            continue
        t = int(m.group(2))
        if not -32768 <= t <= 32767:
            out_of_range += 1
            continue
        p = abs(float(m.group(3)))
        if p > max_abs_payout:
            max_abs_payout = p
        append(t)
        valid += 1
    rd_lines = payload.count(b"RD,")
    stats = {
        "valid_records": valid,
        "rd_tokens": rd_lines,
        "bad_checksum": bad_checksum,
        "out_of_range": out_of_range,
        "max_abs_payout_m": round(max_abs_payout, 1),
    }
    return tension, stats


def to_le_bytes(arr: array.array) -> bytes:
    if sys.byteorder != "little":
        arr = array.array(arr.typecode, arr)
        arr.byteswap()
    return arr.tobytes()


def decide(stats: dict) -> tuple[bool, str]:
    if stats["valid_records"] < MIN_RECORDS:
        return False, "too_few_records"
    malformed = stats["rd_tokens"] - stats["valid_records"]
    if malformed > MAX_MALFORMED_FRACTION * stats["valid_records"]:
        raise SystemExit(f"malformed fraction too high: {stats}")
    if stats["max_abs_payout_m"] < MIN_MAX_ABS_PAYOUT_M:
        return False, "no_cast_max_abs_payout_below_100m"
    return True, "kept"


def build_cruise(args):
    root, recipe_dir, cruise = args
    sources, by_cruise = load_tables(recipe_dir)
    src = next(s for s in sources if s["cruise_id"] == cruise)
    out = []
    for m, payload in iter_bag(bag_path(root, src), src, by_cruise[cruise]):
        tension, stats = parse_regex(payload)
        keep, reason = decide(stats)
        row = {"cruise_id": cruise, "fileset_id": src["fileset_id"], "member_path": m["member_path"],
               "member_md5": m["md5"], "member_size_bytes": int(m["size_bytes"]), "decision": reason, **stats}
        if keep:
            raw = to_le_bytes(tension)
            rel = sample_rel(src, m["member_path"])
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(".part")
            tmp.write_bytes(raw)
            os.replace(tmp, dst)
            row.update({"sample_path": rel, "value_count": len(tension), "sample_size_bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                        "min": min(tension), "max": max(tension), "distinct": len(set(tension))})
        out.append(row)
        print(f"{cruise} {m['member_path']} {reason} valid={stats['valid_records']} "
              f"bad_ck={stats['bad_checksum']} max|payout|={stats['max_abs_payout_m']}", flush=True)
    return out


def cmd_build(a):
    repo, recipe = Path(a.repo_root), Path(a.recipe_dir)
    root = data_root(repo, a.data_dir)
    sources, _ = load_tables(recipe)
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    if sample_dir.exists():
        for f in sample_dir.iterdir():
            f.unlink()
    jobs = [(root, recipe, s["cruise_id"]) for s in sources]
    with ProcessPoolExecutor(max_workers=min(len(jobs), os.cpu_count() or 1)) as ex:
        results = [r for rows in ex.map(build_cruise, jobs) for r in rows]
    results.sort(key=lambda r: (r["cruise_id"], r["member_path"]))
    fdir = root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    with open(fdir / "member_stats.jsonl", "w") as fh:
        for r in results:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    kept = [r for r in results if "sample_path" in r]
    idir = root / "index" / DATASET_ID
    idir.mkdir(parents=True, exist_ok=True)
    with open(idir / "samples.jsonl", "w") as fh:
        for r in kept:
            fh.write(json.dumps({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": r["sample_path"],
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": r["sample_size_bytes"],
                "value_count": r["value_count"], "cruise_id": r["cruise_id"],
                "fileset_id": r["fileset_id"], "source_member": r["member_path"],
                "source_member_md5": r["member_md5"], "max_abs_payout_m": r["max_abs_payout_m"],
                "bad_checksum_records_dropped": r["bad_checksum"], "min": r["min"], "max": r["max"],
                "sha256": r["sha256"],
            }, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in kept)
    print(f"members={len(results)} kept={len(kept)} values={sum(r['value_count'] for r in kept)} "
          f"bytes={total} dropped_no_cast={sum(1 for r in results if r['decision'].startswith('no_cast'))} "
          f"dropped_short={sum(1 for r in results if r['decision'] == 'too_few_records')}")


# ----------------------------------------------------------------------------
# verify-side parser (line based, no regex)


def _signed_digits(f: bytes, width: int, frac: bool = False) -> bool:
    if len(f) != width:
        return False
    body = f[1:] if f[:1] == b"-" else f
    if frac:
        return len(body) >= 3 and body[-2:-1] == b"." and body[:-2].isdigit() and body[-1:].isdigit()
    return body.isdigit()


def _timestamp_ok(ts: bytes) -> bool:
    if len(ts) != 23:
        return False
    for i, ch in enumerate(ts):
        sep = {4: 45, 7: 45, 10: 84, 13: 58, 16: 58, 19: 46}.get(i)
        if sep is not None:
            if ch != sep:
                return False
        elif not 48 <= ch <= 57:
            return False
    return True


def parse_lines(payload: bytes):
    tension = array.array("h")
    max_abs_payout = 0.0
    valid = 0
    for line in payload.split(b"\n"):
        if not line.endswith(b"\r"):
            continue
        k = line.rfind(b"RD,")
        if k < 2:
            continue
        rec = line[k - 2 : -1]
        parts = rec.split(b",")
        if len(parts) != 6 or not parts[0][:2].isdigit() or parts[0][2:] != b"RD":
            continue
        if not (_timestamp_ok(parts[1]) and _signed_digits(parts[2], 8) and _signed_digits(parts[3], 8)
                and _signed_digits(parts[4], 8, frac=True) and parts[5].isdigit() and 1 <= len(parts[5]) <= 5):
            continue
        if sum(rec[: len(rec) - len(parts[5])]) != int(parts[5]):
            continue
        t = int(parts[2])
        if not -32768 <= t <= 32767:
            continue
        max_abs_payout = max(max_abs_payout, abs(float(parts[4])))
        tension.append(t)
        valid += 1
    return tension, valid, round(max_abs_payout, 1)


def verify_cruise(args):
    root, recipe_dir, cruise = args
    sources, by_cruise = load_tables(recipe_dir)
    src = next(s for s in sources if s["cruise_id"] == cruise)
    out = []
    for m, payload in iter_bag(bag_path(root, src), src, by_cruise[cruise]):
        tension, valid, maxp = parse_lines(payload)
        keep = valid >= MIN_RECORDS and maxp >= MIN_MAX_ABS_PAYOUT_M
        row = {"cruise_id": cruise, "member_path": m["member_path"], "keep": keep, "valid": valid, "maxp": maxp}
        if keep:
            raw = to_le_bytes(tension)
            row["sha256"] = hashlib.sha256(raw).hexdigest()
            row["size"] = len(raw)
            row["sample_path"] = sample_rel(src, m["member_path"])
            vals = tension
            n = len(vals)
            mean = sum(vals) / n
            var = sum((v - mean) ** 2 for v in vals) / n
            row.update({"min": min(vals), "max": max(vals), "distinct": len(set(vals)), "std": var ** 0.5})
        out.append(row)
        print(f"verify {cruise} {m['member_path']} keep={keep} valid={valid} max|payout|={maxp}", flush=True)
    return out


def cmd_verify(a):
    repo, recipe = Path(a.repo_root), Path(a.recipe_dir)
    root = data_root(repo, a.data_dir)
    sources, _ = load_tables(recipe)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    jobs = [(root, recipe, s["cruise_id"]) for s in sources]
    with ProcessPoolExecutor(max_workers=min(len(jobs), os.cpu_count() or 1)) as ex:
        results = [r for rows in ex.map(verify_cruise, jobs) for r in rows]
    expected = {r["sample_path"]: r for r in results if r["keep"]}
    errors = []
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    indexed = {r["sample_path"]: r for r in rows}
    if len(indexed) != len(rows):
        errors.append("duplicate sample_path rows in index")
    if set(indexed) != set(expected):
        errors.append(f"index/sample set differs: extra={sorted(set(indexed) - set(expected))[:5]} "
                      f"missing={sorted(set(expected) - set(indexed))[:5]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir()}
    if on_disk != set(expected):
        errors.append("files on disk differ from re-derived sample set")
    hashes = set()
    for rel, e in expected.items():
        p = root / rel
        if not p.exists():
            continue
        raw = p.read_bytes()
        h = hashlib.sha256(raw).hexdigest()
        if h != e["sha256"] or len(raw) != e["size"]:
            errors.append(f"{rel}: bytes differ from independent re-derivation")
        ix = indexed.get(rel, {})
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                     ("sample_size_bytes", len(raw)), ("value_count", len(raw) // 2), ("sha256", h),
                     ("min", e["min"]), ("max", e["max"])):
            if ix.get(k) != v:
                errors.append(f"{rel}: index {k}={ix.get(k)!r} expected {v!r}")
        if e["distinct"] < 50 or e["std"] < 10 or e["max"] - e["min"] < 300:
            errors.append(f"{rel}: degenerate tension series {e}")
        if len(raw) // 2 < MIN_RECORDS:
            errors.append(f"{rel}: below 1000 values")
        if h in hashes:
            errors.append(f"{rel}: duplicate sample content")
        hashes.add(h)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    total = sum(e["size"] for e in expected.values())
    if len(series) != 1:
        errors.append("manifest must declare exactly one tension series")
    else:
        s = series[0]
        if s["sample_count"] != len(expected) or s["total_size_bytes"] != total:
            errors.append(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
                          f"!= realized {len(expected)} / {total}")
    if total > 1_000_000_000:
        errors.append("primary output exceeds 1 GB")
    cruises = {e["sample_path"].split("/")[-1].split("__")[0] for e in expected.values()}
    if cruises != {s["cruise_id"] for s in sources}:
        errors.append(f"not every pinned cruise contributes samples: {sorted(cruises)}")
    values = sum(e["size"] // 2 for e in expected.values())
    sizes = sorted(e["size"] // 2 for e in expected.values())
    median = sizes[len(sizes) // 2] if sizes else 0
    print(f"verify members={len(results)} samples={len(expected)} values={values} bytes={total} "
          f"median_values={median} cruises={sorted(cruises)}")
    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify OK")


# ----------------------------------------------------------------------------
# check (download validation)


def check_cruise(args):
    root, recipe_dir, cruise = args
    sources, by_cruise = load_tables(recipe_dir)
    src = next(s for s in sources if s["cruise_id"] == cruise)
    n = 0
    for _m, _payload in iter_bag(bag_path(root, src), src, by_cruise[cruise]):
        n += 1
    return cruise, n


def cmd_check(a):
    repo, recipe = Path(a.repo_root), Path(a.recipe_dir)
    root = data_root(repo, a.data_dir)
    sources, _ = load_tables(recipe)
    wanted = [s for s in sources if not a.cruise or s["cruise_id"] == a.cruise]
    jobs = [(root, recipe, s["cruise_id"]) for s in wanted]
    with ProcessPoolExecutor(max_workers=max(1, min(len(jobs), os.cpu_count() or 1))) as ex:
        for cruise, n in ex.map(check_cruise, jobs):
            print(f"check {cruise}: bag-info license/device OK, {n} hydro-winch-fwd members size+md5 OK", flush=True)


# ----------------------------------------------------------------------------
# selftest


def cmd_selftest(_a):
    def rec(t, s, p, nn=b"01"):
        body = nn + b"RD,2017-08-02T03:48:23.050," + t + b"," + s + b"," + p + b","
        return body + str(sum(body)).encode()

    lines = [
        b"1501620579.908 38\r\n",
        b"1501620579.917 \x1e\x01" + rec(b"00000078", b"-0000000", b"-00011.6") + b"\r\n",
        b"1501620579.967 \x1e\x01" + rec(b"-0000189", b"00000029", b"-00502.2") + b"\r\n",
        b"1501620580.017 \x1e\x01" + rec(b"00005125", b"-0000060", b"000515.2") + b"\r\n",
        b"1501620580.067 \x1e\x01" + rec(b"00000500", b"00000000", b"000010.0")[:-1] + b"9\r\n",  # bad checksum
        b"1501620580.117 \x1e\x0101RD,2017-08-01T16:20:22.703,00000746,00000000\tA3RR<s0w\x1f\n",  # truncated
        b"1501620580.167 \x7f\x02\n\x1e\x01" + rec(b"00000042", b"00000001", b"000001.0") + b"\r\n",  # garbage+newline
        b"2023-07-03T00:00:00.008659Z " + rec(b"00000041", b"00000000", b"-00010.1") + b"\n",  # no CR: not this era
        b"x" + rec(b"00040000", b"00000000", b"000001.0") + b"\r\n",  # out of int16 range
        b"1501620580.217 RD,2017-08-01T14:45:04.703,00000078,-0000000,-00011.6,2824\r\n",  # missing NN
    ]
    payload = b"".join(lines)
    t1, st = parse_regex(payload)
    t2, valid, maxp = parse_lines(payload)
    assert list(t1) == [78, -189, 5125, 42], list(t1)
    assert list(t2) == list(t1), (list(t2), list(t1))
    assert st["valid_records"] == valid == 4 and st["bad_checksum"] == 1 and st["out_of_range"] == 1, st
    assert st["max_abs_payout_m"] == maxp == 515.2, (st, maxp)
    raw = to_le_bytes(t1)
    assert raw == b"\x4e\x00\x43\xff\x05\x14\x2a\x00", raw.hex()
    # a real record from SR1712 (checksum 2833 observed upstream)
    real = b"01RD,2017-08-01T14:45:04.703,00000078,-0000000,-00011.6,"
    assert sum(real) == 2833
    print("selftest OK", st)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "build", "verify", "selftest"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--recipe-dir", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--cruise", default="")
    a = ap.parse_args()
    {"check": cmd_check, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
