#!/usr/bin/env python3
"""Build / verify uint8 CPM series from pinned Safecast bGeigie Nano logs.

build: split-based parser.  verify: independent byte/regex parser that
re-derives every log decision and every emitted byte, then compares with the
index, the samples, and build's ingest_stats.json.

Line policy (identical in build and verify)
- Lines are split on LF; trailing whitespace (CR included) is removed.
- Blank lines and lines starting with '#' (firmware headers) are ignored.
- A *valid sentence* starts with '$', contains '*', and the last '*' is
  followed by exactly two hex digits equal to the XOR of all bytes between
  '$' and that '*'.
- A valid sentence whose talker field (before the first ',') is not $BNRDD
  is a *foreign* sentence (e.g. $BMRDD bGeigie Mini): the whole log is
  rejected (one device regime only).
- A valid $BNRDD sentence must have >= 13 comma fields, field[3] (CPM) all
  ASCII digits, and field[6] (Geiger status) 'A' or 'V'; otherwise it is
  malformed.  Status 'V' (sliding window not yet full, or CPM == 0 per
  firmware) is dropped; status 'A' contributes int(field[3]).
- Every other non-blank, non-'#' line is corrupt (bad/missing checksum,
  truncated write, NUL padding).
Log policy
- reject foreign_sentence if any foreign sentence;
- reject corrupt if (corrupt + malformed) > 1% of non-comment lines;
- reject short if fewer than 1000 kept values;
- reject cpm_over_255 if any kept CPM > 255 (no clamping);
- reject constant if every kept value is equal.
Kept CPM values are written in file order as raw uint8, one file per log.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import re
import sys
from pathlib import Path

DATASET_ID = "safecast_bgeigie_nano_cpm_u8"
SERIES_ID = "safecast_bnrdd_cpm_u8"
MIN_KEPT = 1000
MAX_BAD_FRACTION = 0.01
EXPECTED_SOURCES = None  # set from sources.tsv row count


def read_sources(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            rows.append(dict(zip(head, line.split("\t"))))
    return rows


def paths(repo: Path, data_dir: str) -> dict:
    root = repo / data_dir if not Path(data_dir).is_absolute() else Path(data_dir)
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID / "logs",
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "stats": root / "filtered" / DATASET_ID / "ingest_stats.json",
    }


def source_file(p: dict, row: dict) -> Path:
    return p["downloads"] / f"{row['import_id']}.log"


def check_source(p: dict, row: dict) -> bytes:
    f = source_file(p, row)
    if not f.is_file():
        raise SystemExit(f"missing source {f}; run download.sh")
    data = f.read_bytes()
    if len(data) != int(row["size_bytes"]):
        raise SystemExit(f"size mismatch {f}: {len(data)} != {row['size_bytes']}")
    if hashlib.md5(data).hexdigest() != row["md5"]:
        raise SystemExit(f"md5 mismatch {f}")
    return data


# ---------------------------------------------------------------- build parser
def _xor(s: str) -> int:
    return functools.reduce(lambda a, b: a ^ b, s.encode("latin-1"), 0)


def parse_build(data: bytes) -> tuple[str, list[int], dict]:
    text = data.decode("latin-1")
    c = {"lines": 0, "comment": 0, "corrupt": 0, "malformed": 0,
         "foreign": 0, "void": 0, "kept": 0}
    vals: list[int] = []
    for raw in text.split("\n"):
        line = raw.rstrip(" \t\r\n\x0b\x0c")  # same set as bytes.rstrip()
        if not line:
            continue
        if line.startswith("#"):
            c["comment"] += 1
            continue
        c["lines"] += 1
        ok = False
        if line.startswith("$") and "*" in line:
            body, ck = line[1:].rsplit("*", 1)
            if len(ck) == 2 and all(ch in "0123456789abcdefABCDEF" for ch in ck):
                ok = int(ck, 16) == _xor(body)
        if not ok:
            c["corrupt"] += 1
            continue
        fields = body.split(",")
        if fields[0] != "BNRDD":
            c["foreign"] += 1
            continue
        if len(fields) < 13 or not fields[3] or not all(ch in "0123456789" for ch in fields[3]) \
                or fields[6] not in ("A", "V"):
            c["malformed"] += 1
            continue
        if fields[6] == "V":
            c["void"] += 1
            continue
        vals.append(int(fields[3]))
        c["kept"] += 1
    if c["foreign"]:
        return "foreign_sentence", vals, c
    if c["lines"] and (c["corrupt"] + c["malformed"]) > MAX_BAD_FRACTION * c["lines"]:
        return "corrupt", vals, c
    if len(vals) < MIN_KEPT:
        return "short", vals, c
    if max(vals) > 255:
        return "cpm_over_255", vals, c
    if min(vals) == max(vals):
        return "constant", vals, c
    return "kept", vals, c


# --------------------------------------------------------------- verify parser
SENT_RE = re.compile(rb"^\$([^*]*(?:\*[^*]*)*)\*([0-9A-Fa-f]{2})$")
BNRDD_RE = re.compile(rb"^BNRDD,[^,]*,[^,]*,([0-9]+),[^,]*,[^,]*,([AV]),")


def parse_verify(data: bytes) -> tuple[str, bytes, dict]:
    n_lines = corrupt = malformed = foreign = void = 0
    out = bytearray()
    over = False
    for raw in data.split(b"\n"):
        line = raw.rstrip()
        if not line or line[:1] == b"#":
            continue
        n_lines += 1
        m = SENT_RE.match(line)
        if m is None:
            corrupt += 1
            continue
        body = m.group(1)
        x = 0
        for b in body:
            x ^= b
        if x != int(m.group(2), 16):
            corrupt += 1
            continue
        if body.split(b",", 1)[0] != b"BNRDD":
            foreign += 1
            continue
        mm = BNRDD_RE.match(body)
        if mm is None or body.count(b",") < 12:
            malformed += 1
            continue
        if mm.group(2) == b"V":
            void += 1
            continue
        v = int(mm.group(1))
        if v > 255:
            over = True
            out.append(255)  # placeholder; log is rejected below
        else:
            out.append(v)
    counts = {"lines": n_lines, "corrupt": corrupt, "malformed": malformed,
              "foreign": foreign, "void": void, "kept": len(out)}
    if foreign:
        return "foreign_sentence", bytes(out), counts
    if n_lines and (corrupt + malformed) * 100 > n_lines:
        return "corrupt", bytes(out), counts
    if len(out) < MIN_KEPT:
        return "short", bytes(out), counts
    if over:
        return "cpm_over_255", bytes(out), counts
    if len(set(out)) == 1:
        return "constant", bytes(out), counts
    return "kept", bytes(out), counts


# ------------------------------------------------------------------- commands
def build(repo: Path, data_dir: str, sources: Path) -> int:
    p = paths(repo, data_dir)
    rows = read_sources(sources)
    p["samples"].mkdir(parents=True, exist_ok=True)
    for old in p["samples"].glob("*.bin"):
        old.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    decisions = {}
    reasons: dict[str, int] = {}
    seen_md5 = set()
    index_rows = []
    agg = hashlib.sha256()
    for row in sorted(rows, key=lambda r: int(r["import_id"])):
        if row["md5"] in seen_md5:
            raise SystemExit(f"duplicate md5 in sources.tsv: {row['md5']}")
        seen_md5.add(row["md5"])
        data = check_source(p, row)
        decision, vals, c = parse_build(data)
        decisions[row["import_id"]] = {"decision": decision, **c}
        reasons[decision] = reasons.get(decision, 0) + 1
        if decision != "kept":
            continue
        payload = bytes(vals)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['import_id']}.bin"
        (p["root"] / rel).write_bytes(payload)
        sha = hashlib.sha256(payload).hexdigest()
        agg.update(sha.encode())
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(payload),
            "value_count": len(payload), "min": min(vals), "max": max(vals),
            "sha256": sha, "import_id": int(row["import_id"]),
            "source_md5": row["md5"], "created_date": row["created_date"],
            "firmware_format": row["firmware_format"],
        })
    with open(p["index"], "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    n = len(counts)
    median = (counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2) if n else 0
    summary = {
        "dataset_id": DATASET_ID, "sources": len(rows), "decisions": reasons,
        "samples": n, "values": sum(counts), "bytes": sum(counts),
        "median_values": median, "min_values": counts[0] if n else 0,
        "max_values": counts[-1] if n else 0,
        "aggregate_sha256": agg.hexdigest(), "per_log": decisions,
    }
    p["stats"].write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_log"}, indent=1))
    if n == 0:
        raise SystemExit("no samples kept")
    return 0


def verify(repo: Path, data_dir: str, sources: Path) -> int:
    p = paths(repo, data_dir)
    rows = read_sources(sources)
    if len({r["md5"] for r in rows}) != len(rows) or len({r["import_id"] for r in rows}) != len(rows):
        raise SystemExit("duplicate md5 or import id in sources.tsv")
    stats = json.loads(p["stats"].read_text())
    index = [json.loads(l) for l in p["index"].read_text().splitlines() if l.strip()]
    by_id = {r["import_id"]: r for r in index}
    if len(by_id) != len(index):
        raise SystemExit("duplicate import ids in index")
    expected_ids = []
    reasons: dict[str, int] = {}
    payload_hashes = set()
    agg = hashlib.sha256()
    hist = [0] * 256
    for row in sorted(rows, key=lambda r: int(r["import_id"])):
        data = check_source(p, row)
        decision, payload, c = parse_verify(data)
        reasons[decision] = reasons.get(decision, 0) + 1
        bstat = stats["per_log"].get(row["import_id"], {})
        if bstat.get("decision") != decision:
            raise SystemExit(f"decision mismatch {row['import_id']}: build={bstat.get('decision')} verify={decision}")
        for k, v in c.items():
            if bstat.get(k) != v:
                raise SystemExit(f"count mismatch {row['import_id']} {k}: build={bstat.get(k)} verify={v}")
        iid = int(row["import_id"])
        if decision != "kept":
            if iid in by_id:
                raise SystemExit(f"rejected log {iid} present in index")
            continue
        expected_ids.append(iid)
        r = by_id.get(iid)
        if r is None:
            raise SystemExit(f"kept log {iid} missing from index")
        sp = p["root"] / r["sample_path"]
        got = sp.read_bytes()
        if got != payload:
            raise SystemExit(f"sample bytes differ for {iid}")
        if len(set(got)) < 2:
            raise SystemExit(f"constant sample {iid}")
        sha = hashlib.sha256(got).hexdigest()
        if sha in payload_hashes:
            raise SystemExit(f"duplicate sample payload {iid}")
        payload_hashes.add(sha)
        agg.update(sha.encode())
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
               "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
               "sample_size_bytes": len(got), "value_count": len(got),
               "min": min(got), "max": max(got), "sha256": sha, "source_md5": row["md5"],
               "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{iid}.bin"}
        for k, v in exp.items():
            if r.get(k) != v:
                raise SystemExit(f"index field {k} mismatch for {iid}: {r.get(k)} != {v}")
        if len(got) < MIN_KEPT:
            raise SystemExit(f"sample {iid} below {MIN_KEPT} values")
        for b in got:
            hist[b] += 1
    if sorted(by_id) != sorted(expected_ids):
        raise SystemExit("index contains unexpected samples")
    on_disk = sorted(int(f.stem) for f in p["samples"].glob("*.bin"))
    if on_disk != sorted(expected_ids):
        raise SystemExit("sample directory contents differ from index")
    if reasons != stats["decisions"]:
        raise SystemExit(f"decision totals differ: build={stats['decisions']} verify={reasons}")
    if agg.hexdigest() != stats["aggregate_sha256"]:
        raise SystemExit("aggregate sha256 mismatch")
    total = sum(hist)
    if total < 10000 or len(expected_ids) < 20:
        raise SystemExit("output below floor")
    top = max(hist)
    if top > 0.5 * total:
        raise SystemExit("aggregate dominated by one value")
    nz = [i for i, h in enumerate(hist) if h]
    print(json.dumps({"verified_samples": len(expected_ids), "values": total,
                      "decisions": reasons, "value_range": [nz[0], nz[-1]],
                      "distinct_values": len(nz), "mode_fraction": round(top / total, 4),
                      "aggregate_sha256": agg.hexdigest()}, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "verify", "selftest"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources")
    a = ap.parse_args()
    if a.cmd == "selftest":
        return selftest()
    fn = build if a.cmd == "build" else verify
    return fn(Path(a.repo_root), a.data_dir, Path(a.sources))


def selftest() -> int:
    def sent(body: str) -> str:
        return f"${body}*{_xor(body):02X}"
    good = [sent(f"BNRDD,2100,2013-07-06T01:31:{i % 60:02d}Z,{20 + i % 17},2,{i},A,3909.1,N,07715.9,W,92.2,A,171,0")
            for i in range(1200)]
    void = [sent("BNRDD,2100,2013-07-06T01:30:00Z,5,1,1,V,3909.1,N,07715.9,W,92.2,V,171,0")] * 12
    hdr = ["# NEW LOG", "# format=1.3.9nano"]
    bad = ["$BNRDD,2100,2013-07-06T01:31:02Z,27,2,89,A,3909.1939,N,07715.9510,W,92.20,A,17104900,0*00"]
    cases = {
        "kept": hdr + void + good + bad + [""],
        "foreign_sentence": hdr + good + [sent("BMRDD,300,2013,20,1,1,A,1,N,1,E,1,A,1,0")],
        "corrupt": hdr + good + bad * 20,
        "short": hdr + good[:999],
        "cpm_over_255": hdr + good + [sent("BNRDD,2100,t,256,2,1,A,1,N,1,E,1,A,1,0")],
        "constant": hdr + [sent("BNRDD,2100,t,30,2,1,A,1,N,1,E,1,A,1,0")] * 1500,
        "malformed_counts": hdr + good + [sent("BNRDD,2100,t,3x,2,1,A,1,N,1,E,1,A,1,0")],
    }
    for name, lines in cases.items():
        data = ("\r\n".join(lines)).encode()
        d1, v1, c1 = parse_build(data)
        d2, v2, c2 = parse_verify(data)
        exp = "kept" if name == "malformed_counts" else name
        assert d1 == d2 == exp, (name, d1, d2)
        assert c1 == {**c2, "comment": c1["comment"]}, (name, c1, c2)
        if d1 == "kept":
            assert bytes(v1) == v2
    d, v, c = parse_build(("\n".join(cases["kept"])).encode())
    assert c["void"] == 12 and c["corrupt"] == 1 and c["kept"] == 1200 and v[0] == 20, c
    print("selftest ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
