"""Window planning and semantic validation for download.sh.

  windows.py plan <sources.tsv>              -> stdout TSV: mission frac tar_path tar_size offset
  windows.py check <window_file>             -> exit 0 if a complete depth-PNG member is inside
                                                (prints JSON), 3 if none (caller widens), 1 on a
                                                semantically invalid member
  windows.py validate <sources.tsv> <download_dir> [<picks_pinned.tsv>]
                                             -> re-checks every window, writes picks.tsv and
                                                windows_sha256.tsv, compares with pinned picks
"""
from __future__ import annotations

import csv
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zedlib  # noqa: E402

FRACTIONS = (25, 50, 75)


def plan(sources: str):
    for r in csv.DictReader(open(sources), delimiter="\t"):
        size = int(r["tar_size"])
        for f in FRACTIONS:
            off = (size * f // 100) // zedlib.BLOCK * zedlib.BLOCK
            print(f"{r['mission']}\t{f}\t{r['tar_path']}\t{size}\t{off}")


def check_png_light(png: bytes):
    """Chunk CRCs, IHDR contract and inflated length (no unfiltering)."""
    ihdr = None
    idat = []
    for ctype, body in zedlib.png_chunks(png):
        if ctype == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            idat.append(body)
    if ihdr != (zedlib.WIDTH, zedlib.HEIGHT, 16, 0, 0, 0, 0):
        raise ValueError(f"IHDR {ihdr} != 1920x1080 16-bit gray non-interlaced")
    raw = zlib.decompress(b"".join(idat))
    if len(raw) != (2 * zedlib.WIDTH + 1) * zedlib.HEIGHT:
        raise ValueError("inflated size mismatch")
    filters = set(raw[i * (2 * zedlib.WIDTH + 1)] for i in range(zedlib.HEIGHT))
    if not filters <= {0, 1, 2, 3, 4}:
        raise ValueError(f"bad filter bytes {filters}")


def inspect(path: Path):
    win = path.read_bytes()
    m = zedlib.find_member(win)
    if m is None:
        return None, win
    png = win[m["data_offset"]:m["data_offset"] + m["size"]]
    check_png_light(png)
    m["member_sha256"] = hashlib.sha256(png).hexdigest()
    return m, win


def check(path: str) -> int:
    try:
        m, _ = inspect(Path(path))
    except Exception as e:  # semantically invalid payload
        print(f"INVALID {path}: {e}", file=sys.stderr)
        return 1
    if m is None:
        print(f"no complete depth member in {path}", file=sys.stderr)
        return 3
    print(json.dumps(m))
    return 0


def validate(sources: str, ddir: str, pinned: str | None) -> int:
    ddir = Path(ddir)
    rows = list(csv.DictReader(open(sources), delimiter="\t"))
    picks = []
    ledger = []
    seen = set()
    for r in rows:
        size = int(r["tar_size"])
        for f in FRACTIONS:
            off = (size * f // 100) // zedlib.BLOCK * zedlib.BLOCK
            stem = f"{r['mission']}__p{f}"
            wpath = ddir / "windows" / f"{stem}.win"
            meta = json.loads((ddir / "windows" / f"{stem}.ok").read_text())
            if meta["offset"] != off or wpath.stat().st_size != meta["length"]:
                raise SystemExit(f"FATAL: window meta mismatch for {stem}")
            if off + meta["length"] > size:
                raise SystemExit(f"FATAL: window beyond tar end for {stem}")
            m, win = inspect(wpath)
            if m is None:
                raise SystemExit(f"FATAL: no complete depth member in {stem}")
            key = (r["mission"], m["name"])
            if key in seen:
                raise SystemExit(f"FATAL: duplicate member pick {key}")
            seen.add(key)
            picks.append({"mission": r["mission"], "fraction_pct": f, "window_offset": off,
                          "window_length": meta["length"], "member": m["name"],
                          "member_tar_offset": off + m["data_offset"], "member_size": m["size"],
                          "member_sha256": m["member_sha256"]})
            ledger.append((wpath.name, len(win), hashlib.sha256(win).hexdigest()))
    cols = list(picks[0].keys())
    with open(ddir / "picks.tsv", "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for p in picks:
            fh.write("\t".join(str(p[c]) for c in cols) + "\n")
    with open(ddir / "windows_sha256.tsv", "w") as fh:
        fh.write("window\tbytes\tsha256\n")
        for w in ledger:
            fh.write("\t".join(map(str, w)) + "\n")
    if pinned and Path(pinned).is_file():
        pin = {(p["mission"], p["fraction_pct"]): p for p in csv.DictReader(open(pinned), delimiter="\t")}
        if len(pin) != len(picks):
            raise SystemExit(f"FATAL: pinned picks {len(pin)} != realized {len(picks)}")
        for p in picks:
            q = pin.get((p["mission"], str(p["fraction_pct"])))
            if q is None or q["member"] != p["member"] or q["member_sha256"] != p["member_sha256"]:
                raise SystemExit(f"FATAL: pick {p['mission']} p{p['fraction_pct']} differs from picks_pinned.tsv")
        print(f"pinned picks: all {len(picks)} match")
    tot = sum(w[1] for w in ledger)
    print(f"validate=ok windows={len(picks)} window_bytes={tot} widened={sum(1 for p in picks if p['window_length'] > 2097152)}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "plan":
        plan(sys.argv[2])
    elif cmd == "check":
        sys.exit(check(sys.argv[2]))
    elif cmd == "validate":
        sys.exit(validate(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else None))
    else:
        raise SystemExit(f"unknown command {cmd}")
