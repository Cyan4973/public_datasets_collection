#!/usr/bin/env python3
"""Download bookkeeping and build for darts_yohkoh_sxt_sfd_daily_fullsun_log_dn_u8.

Subcommands (all local-file only; network I/O is curl in download.sh):
  plan --limit N   print a curl -K config for pinned files not yet accepted
  accept           check .part files (exact pinned size + GIF header + palette
                   MD5) and rename accepted ones; discard invalid ones
  validate         strict full decode of every pinned file; write SHA256SUMS
                   and validation.tsv (any failure is fatal)
  build            decode, apply the keep rule, write samples, selection.tsv
                   and index/<id>/samples.jsonl
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sxt_gif  # noqa: E402

DATASET_ID = "darts_yohkoh_sxt_sfd_daily_fullsun_log_dn_u8"
SERIES_ID = "sxt_sfd_log_dn_u8"
BASE = "https://data.darts.isas.jaxa.jp/pub/yohkoh/isas-origin/sxt_daily1"
PALETTE_MD5 = "b103f36a4a1615b2c7fc1d4514bc34e7"  # 768-byte global colour table, mission-wide
EXPECTED_FILES = 520

# Keep-rule constants (verify_sxt.py re-implements them independently).
LABEL_ROW0 = 480          # rows >= 480 hold the burned-in labels; excluded from tests
REP_DROP = 0.90           # aligned 2x2 block equality >= 0.90 -> 9.8" upsampled frame
REP_NATIVE_MAX = 0.30     # native frames must be <= 0.30; values in between are fatal
DOMINANT_MAX = 0.80       # one code covering >= 80% of the frame -> dropped


def paths(args):
    repo = os.path.abspath(args.repo_root)
    data = args.data_dir if os.path.isabs(args.data_dir) else os.path.join(repo, args.data_dir)
    return {
        "data": data,
        "dl": os.path.join(data, "downloads", DATASET_ID),
        "samples": os.path.join(data, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(data, "index", DATASET_ID),
        "filtered": os.path.join(data, "filtered", DATASET_ID),
    }


def load_sources(path):
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["date", "dir", "file", "size_bytes", "last_modified"]:
            raise SystemExit(f"bad sources.tsv header {header}")
        for line in fh:
            d, ym, f, size, lm = line.rstrip("\n").split("\t")
            rows.append({"date": d, "dir": ym, "file": f, "size": int(size), "lm": lm})
    if len(rows) != EXPECTED_FILES:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_FILES}")
    if [r["date"] for r in rows] != sorted({r["date"] for r in rows}):
        raise SystemExit("sources.tsv dates not strictly increasing")
    return rows


def header_ok(raw):
    """Cheap download-time check of the first 13+768+11 bytes."""
    if raw[:6] not in (b"GIF87a", b"GIF89a"):
        return "bad signature"
    if raw[6:10] != b"\x00\x02\x00\x02":
        return "logical screen not 512x512"
    if raw[10] & 0x87 != 0x87:
        return "no 256-entry global colour table"
    if hashlib.md5(raw[13:13 + 768]).hexdigest() != PALETTE_MD5:
        return "palette md5 mismatch"
    return None


def cmd_plan(args, P, rows):
    n = 0
    os.makedirs(P["dl"], exist_ok=True)
    for r in rows:
        if os.path.exists(os.path.join(P["dl"], r["file"])):
            continue
        print(f'url = "{BASE}/{r["dir"]}/{r["file"]}"')
        print(f'output = "{os.path.join(P["dl"], r["file"])}.part"')
        n += 1
        if n >= args.limit:
            break


def cmd_accept(args, P, rows):
    ok = bad = 0
    for r in rows:
        part = os.path.join(P["dl"], r["file"] + ".part")
        if not os.path.exists(part):
            continue
        with open(part, "rb") as fh:
            raw = fh.read()
        why = None
        if len(raw) != r["size"]:
            why = f"size {len(raw)} != pinned {r['size']}"
        else:
            why = header_ok(raw)
        if why:
            print(f"reject {r['file']}: {why}")
            os.remove(part)
            bad += 1
            continue
        os.replace(part, os.path.join(P["dl"], r["file"]))
        ok += 1
    print(f"accept: {ok} accepted, {bad} rejected")


def cmd_validate(args, P, rows):
    sums = []
    out = ["file\tsize_bytes\tsha256\tsignature\tclears\ttable_full_seen\tunused_lzw_bytes"]
    for r in rows:
        p = os.path.join(P["dl"], r["file"])
        with open(p, "rb") as fh:
            raw = fh.read()
        if len(raw) != r["size"]:
            raise SystemExit(f"{r['file']}: size {len(raw)} != pinned {r['size']}")
        try:
            _, info = sxt_gif.decode(raw, palette_md5=PALETTE_MD5)
        except sxt_gif.GifError as e:
            raise SystemExit(f"{r['file']}: invalid GIF: {e}")
        if info["trailing_bytes"] != 0:
            raise SystemExit(f"{r['file']}: {info['trailing_bytes']} bytes after trailer")
        h = hashlib.sha256(raw).hexdigest()
        sums.append(f"{h}  {r['file']}")
        out.append(f"{r['file']}\t{len(raw)}\t{h}\t{info['signature']}\t{info['clears']}\t"
                   f"{int(info['table_full_seen'])}\t{info['unused_bytes']}")
    with open(os.path.join(P["dl"], "SHA256SUMS"), "w") as fh:
        fh.write("\n".join(sums) + "\n")
    with open(os.path.join(P["dl"], "validation.tsv"), "w") as fh:
        fh.write("\n".join(out) + "\n")
    print(f"validate: {len(rows)} files decoded strictly; SHA256SUMS written")


# ---------------------------------------------------------------- diagnostics

def replication_fraction(a):
    """Share of aligned 2x2 blocks (rows < LABEL_ROW0) whose 4 codes are equal,
    among blocks that are not all zero."""
    eq = tot = 0
    for y in range(0, LABEL_ROW0, 2):
        r0 = a[y * 512:(y + 1) * 512]
        r1 = a[(y + 1) * 512:(y + 2) * 512]
        for x in range(0, 512, 2):
            p = r0[x]
            q = r0[x + 1]
            s = r1[x]
            t = r1[x + 1]
            if p == 0 and q == 0 and s == 0 and t == 0:
                continue
            tot += 1
            if p == q == s == t:
                eq += 1
    return eq / tot if tot else 1.0


NRAY = 48
RAYS = [(math.cos(2 * math.pi * k / NRAY), math.sin(2 * math.pi * k / NRAY)) for k in range(NRAY)]
RMIN, RMAX = 150, 240


def _limb_score(a, cx, cy):
    profs = []
    for c, s in RAYS:
        prof = []
        for r in range(RMIN - 4, RMAX + 4):
            x = int(cx + r * c + 0.5)
            y = int(cy + r * s + 0.5)
            if not (0 <= x < 512 and 0 <= y < LABEL_ROW0):
                prof = None
                break
            prof.append(a[y * 512 + x])
        if prof is not None:
            profs.append(prof)
    if len(profs) < NRAY // 2:
        return -1e9, 0
    best = (-1e9, 0)
    for i in range(4, 4 + RMAX - RMIN):
        t = 0
        for p in profs:
            t += p[i + 1] + p[i + 2] + p[i + 3] - p[i - 1] - p[i - 2] - p[i - 3]
        t /= len(profs)
        if t > best[0]:
            best = (t, RMIN + i - 4)
    return best


def limb_fit(a):
    """Diagnostic only: centre and radius of the inner edge of the limb-
    brightening ring (largest mean outward brightness rise over 48 rays)."""
    best = (-1e18, 0, 0, 0)
    for cx in range(224, 289, 8):
        for cy in range(208, 289, 8):
            sc, r = _limb_score(a, cx, cy)
            if sc > best[0]:
                best = (sc, cx, cy, r)
    for step in (4, 2, 1):
        _, bx, by, _ = best
        for cx in (bx - step, bx, bx + step):
            for cy in (by - step, by, by + step):
                sc, r = _limb_score(a, cx, cy)
                if sc > best[0]:
                    best = (sc, cx, cy, r)
    return {"limb_cx": best[1], "limb_cy": best[2], "limb_r_px": best[3],
            "limb_score": round(best[0], 2)}


def cmd_build(args, P, rows):
    for k in ("samples", "index", "filtered"):
        if os.path.isdir(P[k]):
            shutil.rmtree(P[k])
        os.makedirs(P[k])
    sums = {}
    with open(os.path.join(P["dl"], "SHA256SUMS")) as fh:
        for line in fh:
            h, f = line.split()
            sums[f] = h
    seen = {}
    sel = ["date\tfile\tdecision\trep2x2\tzero_frac\tmodal_code\tmodal_frac\tlabel_255_px\t"
           "limb_cx\tlimb_cy\tlimb_r_px"]
    index_rows = []
    counts = {}
    for r in rows:
        p = os.path.join(P["dl"], r["file"])
        with open(p, "rb") as fh:
            raw = fh.read()
        h = hashlib.sha256(raw).hexdigest()
        if sums.get(r["file"]) != h or len(raw) != r["size"]:
            raise SystemExit(f"{r['file']}: sha256/size differs from SHA256SUMS/sources.tsv")
        a, info = sxt_gif.decode(raw, palette_md5=PALETTE_MD5)
        hist = [0] * 256
        for v in a:
            hist[v] += 1
        modal = max(range(256), key=lambda k: hist[k])
        modal_frac = hist[modal] / sxt_gif.NPIX
        zero_frac = hist[0] / sxt_gif.NPIX
        rep = replication_fraction(a)
        label = sum(1 for y in range(LABEL_ROW0, 512) for v in a[y * 512:(y + 1) * 512] if v == 255)
        if REP_NATIVE_MAX < rep < REP_DROP:
            raise SystemExit(f"{r['file']}: ambiguous 2x2 replication fraction {rep:.3f}")
        lf = {"limb_cx": "", "limb_cy": "", "limb_r_px": ""}
        if rep >= REP_DROP:
            decision = "drop_half_res_9p8_replicated"
        elif modal_frac >= DOMINANT_MAX:
            decision = "drop_dominant_value"
        elif len(set(hist)) == 1 or hist[modal] == sxt_gif.NPIX:
            decision = "drop_constant"
        else:
            ch = hashlib.sha256(a).hexdigest()
            if ch in seen:
                decision = f"drop_duplicate_of_{seen[ch]}"
            else:
                seen[ch] = r["date"]
                decision = "keep"
        if decision == "keep":
            lf = limb_fit(a)
            name = f"sfd{r['date']}.u8"
            outp = os.path.join(P["samples"], name)
            with open(outp, "wb") as fh:
                fh.write(a)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": os.path.relpath(outp, P["data"]),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(a),
                "value_count": len(a),
                "shape": [512, 512],
                "date": r["date"],
                "source_file": f"sxt_daily1/{r['dir']}/{r['file']}",
                "source_sha256": h,
                "sample_sha256": hashlib.sha256(a).hexdigest(),
                "min": min(i for i in range(256) if hist[i]),
                "max": max(i for i in range(256) if hist[i]),
                "distinct_codes": sum(1 for c in hist if c),
                "zero_fraction": round(zero_frac, 6),
                "modal_code": modal,
                "modal_fraction": round(modal_frac, 6),
                "rep2x2_fraction": round(rep, 6),
                "label_band_255_pixels": label,
                "limb_cx": lf["limb_cx"], "limb_cy": lf["limb_cy"], "limb_r_px": lf["limb_r_px"],
            })
        key = decision if not decision.startswith("drop_duplicate") else "drop_duplicate"
        counts[key] = counts.get(key, 0) + 1
        sel.append(f"{r['date']}\t{r['file']}\t{decision}\t{rep:.6f}\t{zero_frac:.6f}\t{modal}\t"
                   f"{modal_frac:.6f}\t{label}\t{lf['limb_cx']}\t{lf['limb_cy']}\t{lf['limb_r_px']}")
        print(f"{r['file']}: {decision} rep2x2={rep:.3f} zero={zero_frac:.3f} label255={label} "
              f"limb_r={lf['limb_r_px']}", flush=True)
    with open(os.path.join(P["filtered"], "selection.tsv"), "w") as fh:
        fh.write("\n".join(sel) + "\n")
    with open(os.path.join(P["index"], "samples.jsonl"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    radii = [row["limb_r_px"] for row in index_rows]
    total = sum(row["sample_size_bytes"] for row in index_rows)
    print(f"decisions: {json.dumps(counts, sort_keys=True)}")
    if radii:
        inband = sum(1 for x in radii if 185 <= x <= 205)
        print(f"limb radius px: median {statistics.median(radii)} min {min(radii)} max {max(radii)}; "
              f"{inband}/{len(radii)} within 185..205 (4.9 arcsec/px expects ~193-199)")
    print(f"build: {len(index_rows)} samples, {total} bytes")
    if len(index_rows) < 200:
        raise SystemExit("fewer than 200 kept frames; selection assumptions broken")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "accept", "validate", "build"])
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--limit", type=int, default=100)
    args = ap.parse_args()
    P = paths(args)
    rows = load_sources(args.sources)
    {"plan": cmd_plan, "accept": cmd_accept, "validate": cmd_validate, "build": cmd_build}[args.cmd](args, P, rows)


if __name__ == "__main__":
    main()
