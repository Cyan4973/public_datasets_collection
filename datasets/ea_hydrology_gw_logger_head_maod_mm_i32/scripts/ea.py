#!/usr/bin/env python3
"""Download-time helpers for the EA Hydrology groundwater logger recipe
(no network I/O here: curl does that in scripts/fetch_one.sh).

Subcommands
  names <measures.tsv>                    one measure notation per line
  mid <lo> <hi>                           midpoint date of [lo, hi) and the
                                          span in days ("<mid> <days>")
  part <body> <lo|-> <hi> <info_out>      semantic check of one projected
                                          readings.csv window response
  finish <notation> <dir> <parts.list>    check window chaining, write DONE.json
  done-ok <dir>                           exit 0 when DONE.json matches every
                                          stored window body (size + sha256)
  inventory <measures.tsv> <readings_dir> download_inventory.jsonl; exit 1 if
                                          any pinned measure is incomplete

A window response (readings.csv?_projection=dateTime,value,quality,
mineq-date=lo (omitted for the open first window), max-date=hi) is accepted
only if it is empty (no reading in the window) or has the exact header
dateTime,value,quality; every row has 3 fields; dateTime is
YYYY-MM-DDTHH:MM:SS, non-decreasing, with lo <= date < hi; value is empty or
a plain decimal; and the row count is below the request _limit.
"""
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

HEADER = ["dateTime", "value", "quality"]
CUTOFF = "2026-12-01"          # max-date (exclusive) of the last window
LIMIT = 2_000_000              # _limit used in every request
DT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
VALUE_RE = re.compile(r"^-?\d+(\.\d+)?$")


def read_tsv(path: str) -> list[dict]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:] if line]


def decode_body(raw: bytes) -> str:
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8")


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def check_part(body: Path, lo: str, hi: str) -> dict:
    raw = body.read_bytes()
    text = decode_body(raw)
    rows = valued = dups = 0
    quality = Counter()
    first = last = prev = ""
    if text.strip():
        reader = csv.reader(io.StringIO(text))
        header = next(reader)
        if header != HEADER:
            raise ValueError(f"unexpected header {header}")
        for row in reader:
            if len(row) != 3:
                raise ValueError(f"row {rows + 1}: {len(row)} fields")
            t, v, q = row
            if not DT_RE.match(t):
                raise ValueError(f"row {rows + 1}: bad dateTime {t!r}")
            if (lo and t[:10] < lo) or t[:10] >= hi:
                raise ValueError(f"row {rows + 1}: dateTime {t} outside window [{lo or 'open'}, {hi})")
            if t < prev:
                raise ValueError(f"row {rows + 1}: dateTime {t} before {prev}")
            dups += t == prev
            prev = t
            if v:
                if not VALUE_RE.match(v):
                    raise ValueError(f"row {rows + 1}: non-decimal value {v!r}")
                valued += 1
            quality[q] += 1
            first = first or t
            last = t
            rows += 1
    if rows >= LIMIT:
        raise ValueError(f"{rows} rows reach _limit={LIMIT}; window may be truncated")
    return {"file": body.name, "lo": lo, "hi": hi, "bytes": len(raw), "sha256": sha256_bytes(raw),
            "rows": rows, "valued_rows": valued, "duplicate_datetimes": dups, "first": first, "last": last,
            "quality": dict(sorted(quality.items()))}


def main() -> None:
    cmd = sys.argv[1]
    if cmd == "names":
        for r in read_tsv(sys.argv[2]):
            print(r["notation"])
    elif cmd == "mid":
        lo = dt.date.fromisoformat(sys.argv[2] if sys.argv[2] != "-" else "1900-01-01")
        hi = dt.date.fromisoformat(sys.argv[3])
        days = (hi - lo).days
        print(f"{(lo + dt.timedelta(days=days // 2)).isoformat()} {days}")
    elif cmd == "part":
        body, lo, hi, out = Path(sys.argv[2]), sys.argv[3], sys.argv[4], Path(sys.argv[5])
        lo = "" if lo == "-" else lo
        if (lo and not DATE_RE.match(lo)) or not DATE_RE.match(hi) or hi > CUTOFF:
            raise SystemExit(f"bad window {lo} {hi}")
        try:
            info = check_part(body, lo, hi)
        except (ValueError, UnicodeDecodeError, OSError, EOFError, csv.Error) as exc:
            print(f"INVALID window [{lo or 'open'}, {hi}): {exc}")
            sys.exit(1)
        out.write_text(json.dumps(info, sort_keys=True) + "\n", encoding="utf-8")
        print(f"rows={info['rows']}")
    elif cmd == "finish":
        notation, d, plist = sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
        parts = [json.loads((d / f"{name}.json").read_text(encoding="utf-8"))
                 for name in plist.read_text(encoding="utf-8").split()]
        parts.sort(key=lambda p: p["lo"])
        if not parts or parts[0]["lo"] not in ("", "1900-01-01") or parts[-1]["hi"] != CUTOFF:
            raise SystemExit(f"{notation}: windows do not cover the history: {[(p['lo'], p['hi']) for p in parts]}")
        for a, b in zip(parts, parts[1:]):
            if a["hi"] != b["lo"]:
                raise SystemExit(f"{notation}: window gap/overlap {a['hi']} vs {b['lo']}")
        q = Counter()
        for p in parts:
            q.update(p["quality"])
        done = {"notation": notation, "cutoff": CUTOFF, "windows": parts,
                "rows": sum(p["rows"] for p in parts), "valued_rows": sum(p["valued_rows"] for p in parts),
                "body_bytes": sum(p["bytes"] for p in parts),
                "first": next((p["first"] for p in parts if p["first"]), ""),
                "last": next((p["last"] for p in reversed(parts) if p["last"]), ""),
                "quality": dict(sorted(q.items()))}
        (d / "DONE.json").write_text(json.dumps(done, sort_keys=True) + "\n", encoding="utf-8")
        print(f"ok {notation[:36]} windows={len(parts)} rows={done['rows']} valued={done['valued_rows']} "
              f"first={done['first']} last={done['last']} bytes={done['body_bytes']}")
    elif cmd == "done-ok":
        d = Path(sys.argv[2])
        try:
            done = json.loads((d / "DONE.json").read_text(encoding="utf-8"))
            ok = all((d / p["file"]).stat().st_size == p["bytes"]
                     and sha256_bytes((d / p["file"]).read_bytes()) == p["sha256"] for p in done["windows"])
        except (OSError, ValueError, KeyError):
            ok = False
        sys.exit(0 if ok else 1)
    elif cmd == "inventory":
        names = [r["notation"] for r in read_tsv(sys.argv[2])]
        root = Path(sys.argv[3])
        missing = rows = body = windows = 0
        with (root.parent / "download_inventory.jsonl").open("w", encoding="utf-8") as out:
            for n in names:
                f = root / n / "DONE.json"
                if not f.exists():
                    missing += 1
                    continue
                done = json.loads(f.read_text(encoding="utf-8"))
                out.write(json.dumps({k: done[k] for k in ("notation", "rows", "valued_rows", "body_bytes", "first", "last", "quality")}
                                     | {"windows": len(done["windows"])}, sort_keys=True) + "\n")
                rows += done["rows"]
                body += done["body_bytes"]
                windows += len(done["windows"])
        print(f"inventory: measures={len(names)} done={len(names) - missing} missing={missing} "
              f"windows={windows} rows={rows} body_bytes={body}")
        sys.exit(1 if missing else 0)
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
