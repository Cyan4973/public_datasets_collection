#!/usr/bin/env python3
"""Build GPS L1C carrier phase / C1C pseudorange int64 station-day samples from GA CRINEX files.

Subcommands:
  selftest          decoder self-tests on synthetic CRINEX (large / negative phase,
                    arc restart after a blank field, randomized round trips), run on
                    both the build decoder and the independent verify decoder
  check-downloads   validate every downloaded file's CRINEX/RINEX header against sources.tsv
  build             decode every kept station-day and write samples + index + reports

The Hatanaka decoder is imported from the accepted IGS D1C recipe
(datasets/igs_bkg_rinex3_gps_l1_doppler_i32/scripts/crxd1c.py, generic over obs
codes; Python ints are unbounded so values above 2^31 and negative phases are
exact). Only local files under ${DATA_DIR}/downloads/<id>/obs/ are read and
nothing decompressed is stored.
"""
from __future__ import annotations

import argparse
import array
import collections
import gzip
import json
import os
import random
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.dont_write_bytecode = True  # never write .pyc into datasets/ (imported decoder)
sys.path.insert(0, os.path.join(REPO, "datasets", "igs_bkg_rinex3_gps_l1_doppler_i32", "scripts"))
sys.path.insert(0, HERE)
import crxd1c  # noqa: E402
import verify_l1c  # noqa: E402  (independent decoder; used here only for selftest cross-checks)

DATASET_ID = verify_l1c.DATASET_ID
SERIES = verify_l1c.SERIES
DAY_ISO = "2025-07-01"
DOY = "182"
INT64_MIN, INT64_MAX = -(2 ** 63), 2 ** 63 - 1


def data_root(repo_root: str, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else Path(repo_root) / p


def read_sources(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(cols, line.rstrip("\n").split("\t"))))
    return rows


def kept_rows(sources: str) -> list[dict]:
    return [r for r in read_sources(sources) if r["selection"] == "keep"]


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

def _hl(text: str, label: str) -> str:
    return f"{text:<60}{label}"


_G_TYPES = ["C1C", "L1C", "D1C", "S1C", "C2W", "L2W"]


def _header(g_types=_G_TYPES) -> list[str]:
    return [
        _hl("3.0                 COMPACT RINEX FORMAT", "CRINEX VERS   / TYPE"),
        _hl("RNX2CRX ver.4.1.0                       02-Jul-25 00:00", "CRINEX PROG / DATE"),
        _hl("     3.04           OBSERVATION DATA    M", "RINEX VERSION / TYPE"),
        _hl("SYNTH", "MARKER NAME"),
        _hl("1                   TRIMBLE ALLOY       6.10", "REC # / TYPE / VERS"),
        _hl(f"G  {len(g_types):3d}" + "".join(f" {t}" for t in g_types), "SYS / # / OBS TYPES"),
        _hl("E    4 C1C L1C D1C S1C", "SYS / # / OBS TYPES"),
        _hl("    30.000", "INTERVAL"),
        _hl("", "END OF HEADER"),
    ]


def _line(fields: list[str], flags: str = "") -> str:
    fields = fields + [""] * (len(_G_TYPES) - len(fields))
    s = " ".join(fields)
    return s + (" " + flags if flags else "")


def _handcrafted() -> tuple[str, dict, dict]:
    """Hand-computed CRINEX: L1C ~1.1e11 and negative ~-5.1e10 millicycles, order-3 arcs,
    a blank (arc end) followed by a '&' re-initialisation, a Galileo satellite in between."""
    NEW = "&" * 12
    L = _header()
    L += ["> 2025 07 01 00 00  0.0000000  0  3      G05E11G10", "",
          _line(["3&21615933811", "3&113592532650", "3&-1775670", "3&45764"], NEW),
          "3&1 3&2 3&3 3&4 " + "&" * 8,
          _line(["3&24000000123", "3&-51234567890"], NEW)]
    L += [" " * 19 + "3", "",
          _line(["3370", "17757", "-9", "1"]), "1 1 1 1",
          _line(["-4000", "-100000"])]
    # 00:01:00: G10 all blank (both arcs end)
    L += [" " * 17 + "1 &", "",
          _line(["12", "-3", "0", "0"]), "1 1 1 1", ""]
    # 00:01:30: G10 re-initialised after the blank
    L += [" " * 19 + "3", "",
          _line(["1", "2", "0", "0"]), "1 1 1 1",
          _line(["2&23999990000", "1&-51235000000"])]
    L += [" " * 17 + "2 &", "",
          _line(["0", "0", "0", "0"]), "1 1 1 1",
          _line(["-5000", "-333"])]
    l1c = {"G05": [(0, 113592532650), (30, 113592550407), (60, 113592568161), (90, 113592585914),
                   (120, 113592603666)],
           "G10": [(0, -51234567890), (30, -51234667890), (90, -51235000000), (120, -51235000333)]}
    c1c = {"G05": [(0, 21615933811), (30, 21615937181), (60, 21615940563), (90, 21615943958),
                   (120, 21615947366)],
           "G10": [(0, 24000000123), (30, 23999996123), (90, 23999990000), (120, 23999985000)]}
    return "\n".join(L) + "\n", l1c, c1c


def _encode_random(rng: random.Random, n_epochs: int) -> tuple[str, dict]:
    """Small rnx2crx-style encoder: smooth large phase/range ramps with arc restarts,
    blanks, satellites joining/leaving, events, escape lines and short lines."""
    def text_diff(old: str, new: str) -> str:
        out = []
        for i in range(max(len(old), len(new))):
            o = old[i] if i < len(old) else None
            c = new[i] if i < len(new) else " "
            if o is not None and o == c:
                out.append(" ")
            else:
                out.append("&" if c == " " else c)
        return "".join(out).rstrip(" ")

    sats_all = [f"G{p:02d}" for p in range(1, 33)] + ["E11", "E24"]
    lines = _header()
    nt = {"G": len(_G_TYPES), "E": 4}
    truth = {c: {} for c in ("L1C", "C1C")}
    prev_line = ""
    prev_sats: set = set()
    arcs: dict = {}
    model: dict = {}
    for ep in range(n_epochs):
        sod = 30 * ep
        reinit = ep == 0 or rng.random() < 0.03
        sats = sorted(rng.sample(sats_all, rng.randint(1, 12)))
        if ep > 0 and rng.random() < 0.8:
            sats = sorted(prev_sats | set(sats[:1])) if rng.random() < 0.2 else (sorted(prev_sats) or sats)
        if rng.random() < 0.05 and len(sats) > 1:
            sats = sats[1:]
        hh, rem = divmod(sod, 3600)
        mm, ss = divmod(rem, 60)
        ep_line = f"> 2025 07 01 {hh:02d} {mm:02d}{ss:11.7f}  0{len(sats):3d}      " + "".join(sats)
        if reinit:
            if ep > 0 and rng.random() < 0.5:
                lines += [">" + " " * 30 + "3" + "  1", _hl("new site occupation", "COMMENT")]
            lines.append(ep_line)
            arcs = {}
            prev_sats = set()
        else:
            if rng.random() < 0.05:
                lines.append("&escape")
            lines.append(text_diff(prev_line, ep_line))
        lines.append("")
        new_arcs = {}
        for sat in sats:
            n = nt[sat[0]]
            fields = []
            for f in range(n):
                key = (sat, f)
                if key not in model or rng.random() < 0.01:
                    # phase-like: offset up to +/-2e11 (incl. negative), rate up to ~4e6/epoch
                    model[key] = [rng.randint(-200_000_000_000, 200_000_000_000),
                                  rng.randint(-4_000_000, 4_000_000), rng.randint(-400, 400)]
                m = model[key]
                m[1] += m[2]
                m[0] += m[1] + rng.randint(-50, 50)
                w = m[0]
                if rng.random() < 0.06:
                    fields.append("")
                    new_arcs[key] = None
                    continue
                st = arcs.get(key) if sat in prev_sats else None
                if st is None or rng.random() < 0.02:
                    k = rng.randint(1, 5)
                    fields.append(f"{k}&{w}")
                    new_arcs[key] = (0, k, (w,))
                else:
                    porder, k, pu = st
                    order = porder + 1 if porder < k else porder
                    u = [w]
                    for j in range(1, order + 1):
                        u.append(u[j - 1] - pu[j - 1])
                    fields.append(str(u[order]))
                    new_arcs[key] = (order, k, tuple(u))
                if sat[0] == "G" and _G_TYPES[f] in truth:
                    truth[_G_TYPES[f]].setdefault(sat, []).append((sod, w))
            if sat not in prev_sats:
                line = " ".join(fields) + " " + "&" * (2 * n)
            elif rng.random() < 0.3:
                line = " ".join(fields) + " " + rng.choice(["  1", " 4 4", "&&1"])
            else:
                while fields and fields[-1] == "" and rng.random() < 0.5:
                    fields.pop()
                line = " ".join(fields)
            lines.append(line)
        arcs = new_arcs
        prev_sats = set(sats)
        prev_line = ep_line.rstrip(" ")
    return "\n".join(lines) + "\n", truth


def _flat(series: dict) -> tuple[list[int], list[list]]:
    vals, segs = crxd1c.flatten(series)
    return vals, [list(s) for s in segs]


def _both(raw: bytes, code: str) -> tuple[list[int], list[list]]:
    a = _flat(crxd1c.decode_observable(raw, "G", code, day=DAY_ISO)["series"])
    b = verify_l1c.derive(raw, (code,))[code]
    assert a == (b[0], b[1]), f"build and verify decoders disagree on {code}"
    return a


def selftest() -> None:
    crxd1c.selftest(verbose=True)
    text, l1c, c1c = _handcrafted()
    raw = gzip.compress(text.encode("latin-1"))
    got = crxd1c.decode_observable(raw, "G", "L1C", day=DAY_ISO)
    assert got["obs_index"] == 1 and got["series"] == l1c, got["series"]
    got = crxd1c.decode_observable(raw, "G", "C1C", day=DAY_ISO)
    assert got["obs_index"] == 0 and got["series"] == c1c, got["series"]
    vals, segs = _both(raw, "L1C")
    assert segs == [["G05", 0, 5], ["G10", 5, 4]], segs
    packed = array.array("q", vals)
    assert packed.itemsize == 8 and max(map(abs, vals)) > 2 ** 31 and min(vals) < 0
    _both(raw, "C1C")
    # a difference after the blank (no '&' re-init) must be fatal in both decoders
    bad = text.replace(_line(["2&23999990000", "1&-51235000000"]), _line(["2&23999990000", "-1000"]))
    for fn in (lambda r: crxd1c.decode_observable(r, "G", "L1C", day=DAY_ISO),
               lambda r: verify_l1c.derive(r, ("L1C",))):
        try:
            fn(gzip.compress(bad.encode("latin-1")))
        except (crxd1c.CrxError, verify_l1c.VerifyError):
            pass
        else:
            raise AssertionError("difference without re-initialisation after a blank was accepted")
    rng = random.Random(20261223)
    for trial in range(40):
        crx, truth = _encode_random(rng, rng.randint(5, 150))
        raw = gzip.compress(crx.encode("latin-1"))
        for code in ("L1C", "C1C"):
            got = crxd1c.decode_observable(raw, "G", code, day=DAY_ISO)["series"]
            assert got == truth[code], f"random trial {trial} {code} mismatch"
            _both(raw, code)
    print("ga_l1c selftest ok (handcrafted large/negative phase + arc restart, 40 randomized round trips, "
          "build and verify decoders agree)")


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def cmd_check_downloads(args) -> None:
    root = data_root(args.repo_root, args.data_dir)
    obs_dir = root / "downloads" / DATASET_ID / "obs"
    bad = 0
    rows = kept_rows(args.sources)
    for r in rows:
        path = obs_dir / r["filename"]
        try:
            with gzip.open(path, "rt", encoding="latin-1", newline="\n") as fh:
                hdr = crxd1c.parse_header(iter(fh))
        except (crxd1c.CrxError, OSError, EOFError) as exc:
            print(f"BAD {r['filename']}: {exc}", file=sys.stderr)
            bad += 1
            continue
        g = hdr["obs_types"].get("G", [])
        if "L1C" not in g or "C1C" not in g:
            print(f"BAD {r['filename']}: GPS L1C/C1C not declared", file=sys.stderr)
            bad += 1
            continue
        if (str(g.index("L1C")) != r["l1c_index"] or str(g.index("C1C")) != r["c1c_index"]
                or hdr["receiver_type"] != r["receiver_type"]):
            print(f"BAD {r['filename']}: header differs from sources.tsv", file=sys.stderr)
            bad += 1
    if bad:
        sys.exit(f"FATAL: {bad} downloaded files failed CRINEX header validation")
    print(f"check-downloads ok: {len(rows)} CRINEX 3.0 headers with GPS L1C and C1C")


def cmd_build(args) -> None:
    root = data_root(args.repo_root, args.data_dir)
    obs_dir = root / "downloads" / DATASET_ID / "obs"
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in [idx_dir, filt_dir] + [root / "samples" / DATASET_ID / s for s in SERIES.values()]:
        d.mkdir(parents=True, exist_ok=True)
    for sid in SERIES.values():
        for old in (root / "samples" / DATASET_ID / sid).glob("*.bin"):
            old.unlink()

    rows = kept_rows(args.sources)
    index_rows, day_rows, seg_rows = [], [], []
    by_receiver = collections.defaultdict(lambda: {"station_days": 0, "L1C_kept": 0, "C1C_kept": 0,
                                                    "L1C_digits": [0] * 10, "C1C_digits": [0] * 10})
    decode_errors = 0
    for n_done, r in enumerate(rows, 1):
        path = obs_dir / r["filename"]
        rec = {"station": r["station"], "filename": r["filename"], "receiver_type": r["receiver_type"]}
        try:
            res = {c: crxd1c.decode_observable(path, "G", c, day=DAY_ISO) for c in SERIES}
        except crxd1c.CrxError as exc:
            decode_errors += 1
            rec.update(L1C_decision="excluded_decode_error", C1C_decision="excluded_decode_error", note=str(exc))
            day_rows.append(rec)
            print(f"[{n_done}/{len(rows)}] {r['filename']} EXCLUDED decode error: {exc}")
            continue
        rt = by_receiver[r["receiver_type"]]
        rt["station_days"] += 1
        st = res["L1C"]["stats"]
        rec.update(emitted_epochs=st["emitted_epochs"], data_epochs=st["data_epochs"],
                   off_grid_epochs=st["off_grid_epochs"], off_day_epochs=st["off_day_epochs"],
                   non_monotonic_epochs=st["non_monotonic_epochs"], events=st["events"])
        for code, sid in SERIES.items():
            values, segments = crxd1c.flatten(res[code]["series"])
            decision = verify_l1c.decide(code, values, len(segments))
            digits = [0] * 10
            for v in values:
                digits[abs(v) % 10] += 1
            rt[f"{code}_digits"] = [a + b for a, b in zip(rt[f"{code}_digits"], digits)]
            rec.update({f"{code}_decision": decision, f"{code}_values": len(values),
                        f"{code}_satellites": len(segments), f"{code}_arc_inits": res[code]["stats"]["arc_inits"],
                        f"{code}_min": min(values) if values else "", f"{code}_max": max(values) if values else "",
                        f"{code}_frac_digit0": round(digits[0] / len(values), 4) if values else ""})
            if decision != "kept":
                print(f"[{n_done}/{len(rows)}] {r['filename']} {code} {decision} values={len(values)}")
                continue
            if min(values) < INT64_MIN or max(values) > INT64_MAX:
                sys.exit(f"FATAL: {r['filename']} {code} value outside int64")
            rt[f"{code}_kept"] += 1
            arr = array.array("q", values)
            if arr.itemsize != 8:
                sys.exit("FATAL: array('q') is not 64-bit on this platform")
            if sys.byteorder != "little":
                arr.byteswap()
            name = f"2025{DOY}_{r['station']}.bin"
            rel = f"samples/{DATASET_ID}/{sid}/{name}"
            (root / rel).write_bytes(arr.tobytes())
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": 8 * len(values), "value_count": len(values),
                "min": min(values), "max": max(values),
                "source_file": r["filename"], "station": r["station"], "doy": int(DOY),
                "receiver_type": r["receiver_type"], "satellites": len(segments), "obs_code": code,
            })
            seg_rows.append({"sample_path": rel, "segments": [[s, o, c] for s, o, c in segments]})
        day_rows.append(rec)
        if n_done % 25 == 0:
            print(f"[{n_done}/{len(rows)}] built {len(index_rows)} samples")

    if decode_errors > max(3, len(rows) // 20):
        sys.exit(f"FATAL: {decode_errors} station-days failed to decode")
    if not index_rows:
        sys.exit("FATAL: no samples built")
    index_rows.sort(key=lambda x: x["sample_path"])
    seg_rows.sort(key=lambda x: x["sample_path"])
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "segments.jsonl", "w", encoding="utf-8") as fh:
        for row in seg_rows:
            fh.write(json.dumps(row) + "\n")
    cols = ["station", "filename", "receiver_type", "emitted_epochs", "data_epochs", "off_grid_epochs",
            "off_day_epochs", "non_monotonic_epochs", "events"]
    for code in SERIES:
        cols += [f"{code}_{k}" for k in ("decision", "values", "satellites", "arc_inits", "min", "max",
                                         "frac_digit0")]
    cols.append("note")
    with open(filt_dir / "station_days.tsv", "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for rec in day_rows:
            fh.write("\t".join(str(rec.get(c, "")) for c in cols) + "\n")
    with open(filt_dir / "lattice_by_receiver.tsv", "w", encoding="utf-8") as fh:
        fh.write("receiver_type\tstation_days\tL1C_kept\tC1C_kept\tL1C_last_digit_hist_0_9\tC1C_last_digit_hist_0_9\n")
        for name in sorted(by_receiver):
            rt = by_receiver[name]
            fh.write(f"{name}\t{rt['station_days']}\t{rt['L1C_kept']}\t{rt['C1C_kept']}\t"
                     f"{','.join(map(str, rt['L1C_digits']))}\t{','.join(map(str, rt['C1C_digits']))}\n")
    summary = {"candidate_station_days": len(rows), "decode_errors": decode_errors, "series": {}}
    for code, sid in SERIES.items():
        rs = [x for x in index_rows if x["series_id"] == sid]
        if not rs:
            continue
        counts = sorted(x["value_count"] for x in rs)
        summary["series"][sid] = {
            "samples": len(rs), "total_values": sum(counts), "total_bytes": 8 * sum(counts),
            "min_values": counts[0], "median_values": counts[len(counts) // 2], "max_values": counts[-1],
            "global_min": min(x["min"] for x in rs), "global_max": max(x["max"] for x in rs),
            "decisions": dict(sorted(collections.Counter(d.get(f"{code}_decision") for d in day_rows).items())),
            "receivers": dict(sorted(collections.Counter(x["receiver_type"] for x in rs).items())),
        }
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=2, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("check-downloads", "build"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-downloads":
        cmd_check_downloads(args)
    else:
        cmd_build(args)


if __name__ == "__main__":
    main()
