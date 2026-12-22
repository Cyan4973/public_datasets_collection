#!/usr/bin/env python3
"""Helper for discover.sh: parse HEASARC XRISM listings and choose sources.

Subcommands (all operate on files already fetched by curl in discover.sh):
  obsids   WORK                    -> print "<d>/<obsid>" for every obsid listed in obs/<d>/
  choose   WORK K MIN_MB MAX_MB    -> write WORK/chosen.tsv (K evenly spaced eligible obsids;
                                      K = "all" takes every eligible file)
  screen   WORK                    -> header-screen each chosen file from its first bytes
                                      (WORK/prefix/<obsid>.gz, a range GET) -> WORK/screen.tsv
  finalize WORK OUT                -> merge HEAD + screen results into OUT (sources.tsv);
                                      screen failures go to WORK/excluded.tsv with a reason

Eligible = the observation's resolve/event_cl/ listing contains the public file
xa<obsid>rsl_p0px1000_cl.evt.gz (not *.gpg) whose listed size is within [MIN_MB, MAX_MB].
px5000 / px0000 / s0 products are never substituted.

The screen applies the header-level rules that download.sh's full check
(scripts/xrism_cl.py check) would otherwise only discover after a full download:
TELESCOP/INSTRUME/OBS_ID, the first EVENTS extension is an 8-bit BINTABLE with
DATAMODE PX_NORMAL, TFORM widths sum to NAXIS1, ITYPE is an unscaled '1B'
column, and NAXIS2 >= 1000. A failing file is excluded deterministically here
(listed with its reason), never silently in download.sh, and never by grade mix.
"""
from __future__ import annotations

import re
import sys
import zlib
from pathlib import Path

OBS_RE = re.compile(r'href="(\d{9})/"')
CL_RE = re.compile(
    r'href="(xa(\d{9})rsl_p0px1000_cl\.evt\.gz(\.gpg)?)">[^<]*</a>\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\s+([0-9.]+[KMG]?)'
)


def size_mb(s: str) -> float:
    mult = {"K": 1 / 1024, "M": 1.0, "G": 1024.0}
    if s[-1] in mult:
        return float(s[:-1]) * mult[s[-1]]
    return float(s) / (1024 * 1024)


def cmd_obsids(work: Path) -> None:
    for d in range(10):
        p = work / "dirs" / f"{d}.html"
        if not p.is_file():
            continue
        for o in sorted(set(OBS_RE.findall(p.read_text(errors="replace")))):
            print(f"{d}/{o}")


def cmd_choose(work: Path, k_arg: str, min_mb: float, max_mb: float) -> None:
    listed = sum(1 for _ in open(work / "obsids.txt"))
    have_dir = public = gpg = missing = big = small = 0
    eligible = []
    per_dir: dict[str, int] = {}
    for p in sorted((work / "event_cl").glob("*.html")):
        obsid = p.stem
        have_dir += 1
        hits = [m for m in CL_RE.finditer(p.read_text(errors="replace")) if m.group(2) == obsid]
        if not hits:
            missing += 1
            continue
        m = hits[0]
        if m.group(3):
            gpg += 1  # proprietary, GPG-encrypted: skipped
            continue
        public += 1
        if size_mb(m.group(5)) > max_mb:
            big += 1
            continue
        if size_mb(m.group(5)) < min_mb:
            small += 1
            continue
        eligible.append((obsid, m.group(1), m.group(4), m.group(5)))
    eligible.sort()
    n = len(eligible)
    k = n if k_arg == "all" else int(k_arg)
    if n < k:
        sys.exit(f"only {n} eligible observations (< {k})")
    idx = [((2 * i + 1) * n) // (2 * k) for i in range(k)]
    with open(work / "chosen.tsv", "w") as f:
        for i in idx:
            obsid, name, lm, sz = eligible[i]
            per_dir[obsid[0]] = per_dir.get(obsid[0], 0) + 1
            f.write(f"{obsid[0]}/{obsid}\t{name}\t{lm}\t{sz}\n")
    print(
        f"obsids_listed={listed} with_event_cl_dir={have_dir} public_cl={public} gpg_cl={gpg} "
        f"no_p0px1000_cl={missing} public_above_{max_mb:g}MB={big} public_below_{min_mb:g}MB={small} eligible={n} chosen={k} "
        f"chosen_per_dir={dict(sorted(per_dir.items()))}",
        file=sys.stderr,
    )


def screen_prefix(raw: bytes, obsid: str) -> str:
    """Return '' if the header-level rules pass, else the failure reason."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import xrism_cl as xc  # noqa: E402  (same header parser as download.sh's check)

    buf = zlib.decompressobj(31).decompress(raw)
    try:
        if not buf.startswith(b"SIMPLE  =                    T"):
            return "no FITS SIMPLE card"
        h0, off = xc.read_header(buf, 0)
        if h0.get("TELESCOP") != "XRISM" or h0.get("INSTRUME") != "RESOLVE":
            return f"TELESCOP/INSTRUME {h0.get('TELESCOP')!r}/{h0.get('INSTRUME')!r}"
        if str(h0.get("OBS_ID")) != obsid:
            return f"OBS_ID {h0.get('OBS_ID')!r} != {obsid}"
        off += (xc.data_size(h0) + xc.BLOCK - 1) // xc.BLOCK * xc.BLOCK
        h1, _ = xc.read_header(buf, off)
        if h1.get("EXTNAME") != "EVENTS":
            return f"first extension is {h1.get('EXTNAME')!r}, not EVENTS"
        if h1.get("XTENSION") != "BINTABLE" or int(h1.get("BITPIX", 0)) != 8 or int(h1.get("NAXIS", 0)) != 2:
            return "EVENTS is not an 8-bit 2-axis BINTABLE"
        if h1.get("DATAMODE") != "PX_NORMAL":
            return f"DATAMODE {h1.get('DATAMODE')!r} != 'PX_NORMAL'"
        c = xc.column_layout(h1).get("ITYPE")
        if c is None or c["type"] != "B" or c["repeat"] != 1:
            return f"ITYPE column missing or not 1B"
        i = c["index"]
        if float(h1.get(f"TZERO{i}", 0)) != 0 or float(h1.get(f"TSCAL{i}", 1)) != 1:
            return "ITYPE is scaled"
        if int(h1["NAXIS2"]) < xc.MIN_ROWS:
            return f"NAXIS2 {h1['NAXIS2']} < {xc.MIN_ROWS} rows"
        return f"OK naxis1={h1['NAXIS1']} naxis2={h1['NAXIS2']} itype_offset={c['offset']} object={h0.get('OBJECT') or h1.get('OBJECT')}"
    except xc.FitsError as exc:
        if "header truncated" in str(exc):
            raise SystemExit(f"{obsid}: prefix too short to reach the EVENTS header; enlarge the range")
        return f"header error: {exc}"


def cmd_screen(work: Path) -> None:
    out = []
    for line in (work / "chosen.tsv").read_text().splitlines():
        dpath = line.split("\t")[0]
        obsid = dpath.split("/")[1]
        res = screen_prefix((work / "prefix" / f"{obsid}.gz").read_bytes(), obsid)
        out.append(f"{obsid}\t{res}\n")
    (work / "screen.tsv").write_text("".join(out))
    bad = [l for l in out if not l.split("\t")[1].startswith("OK")]
    print(f"screened={len(out)} failed={len(bad)}", file=sys.stderr)
    for l in bad:
        print("  screen_fail " + l.rstrip(), file=sys.stderr)


def cmd_finalize(work: Path, out: Path) -> None:
    rows = []
    screen = dict(l.split("\t", 1) for l in (work / "screen.tsv").read_text().splitlines())
    excluded = []
    for line in (work / "chosen.tsv").read_text().splitlines():
        dpath, name, lm, sz = line.split("\t")
        obsid = dpath.split("/")[1]
        if not screen[obsid].startswith("OK"):
            excluded.append(f"{obsid}\t{name}\t{screen[obsid]}\n")
            continue
        head = (work / "head" / f"{obsid}.txt").read_text(errors="replace")
        length = re.findall(r"(?im)^content-length:\s*(\d+)", head)
        lmod = re.findall(r"(?im)^last-modified:\s*(.+?)\s*$", head)
        if not length:
            sys.exit(f"no Content-Length for {obsid}")
        rows.append((obsid, dpath, name, length[-1], lmod[-1] if lmod else lm))
    with open(out, "w") as f:
        f.write("obsid\tobs_path\tfile\tsize_bytes\tlast_modified\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
    (work / "excluded.tsv").write_text("obsid\tfile\treason\n" + "".join(excluded))
    print(f"total_bytes={sum(int(r[3]) for r in rows)} files={len(rows)} excluded={len(excluded)}",
          file=sys.stderr)


def main() -> None:
    cmd = sys.argv[1]
    work = Path(sys.argv[2])
    if cmd == "obsids":
        cmd_obsids(work)
    elif cmd == "choose":
        cmd_choose(work, sys.argv[3], float(sys.argv[4]), float(sys.argv[5]))
    elif cmd == "screen":
        cmd_screen(work)
    elif cmd == "finalize":
        cmd_finalize(work, Path(sys.argv[3]))
    else:
        sys.exit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
