#!/usr/bin/env python3
"""McIntosh Archive Level-3 FITS helper (pure standard library).

Subcommands
  select    --listing HTML --start N --step K --count C      -> TSV of classic maps
  header    --file PARTIAL_OR_FULL.fits.gz                   -> JSON of primary header keys
  validate  --file F.fits.gz --cr N --naxis1 A --naxis2 B [--sha256 H]
  build     --sources TSV --downloads DIR --data-root DIR --dataset-id ID --series-id S

Only the primary HDU is used: BITPIX=8, NAXIS=2, NAXIS1 (Carrington longitude,
fastest) x NAXIS2 (latitude, first row = CRVAL2 = -90 deg). The FULL/LONG/LAT/POL
extensions that follow are read through (to check the gzip CRC) but ignored.
"""
import argparse
import collections
import gzip
import hashlib
import json
import os
import re
import sys
import zlib

ALLOWED_CODES = frozenset([0] + list(range(2, 14)))
BLOCK = 2880
CLASSIC_RE = re.compile(r'href="(ptmc_compo_sm_(\d{8})_(\d{6})_cr(\d{4})_l3\.fits\.gz)"')
ANY_RE = re.compile(r'href="(ptmc_compo_sm_\d{8}_\d{6}_cr\d{4}([A-Za-z]*)_l3\.fits\.gz)"')
HEADER_KEYS = ("SIMPLE", "BITPIX", "NAXIS", "NAXIS1", "NAXIS2", "EXTEND", "BZERO", "BSCALE", "BLANK",
               "CTYPE1", "CTYPE2", "CDELT1", "CDELT2", "CRPIX1", "CRPIX2", "CRVAL1", "CRVAL2",
               "ORIGIN", "DATE_OBS", "CAR_ROT", "CURRENT_", "DATES_CO", "MEDIASRC", "MAPPER",
               "CHANGES_", "DATATYP", "INSTRUME", "MAP_WARP")


def parse_value(raw):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and end + 1 < len(raw) and raw[end + 1] == "'":
            end = raw.find("'", end + 2)
        return raw[1:end].replace("''", "'").rstrip() if end != -1 else raw[1:].rstrip()
    value = raw.split("/", 1)[0].strip()
    if value in ("T", "F"):
        return value == "T"
    try:
        return int(value)
    except ValueError:
        try:
            return float(value)
        except ValueError:
            return value


def parse_header_blocks(read):
    """Read 2880-byte blocks via read(n) until END; return (dict, header_bytes)."""
    header = {}
    nbytes = 0
    while True:
        block = read(BLOCK)
        if len(block) != BLOCK:
            raise ValueError("truncated FITS header")
        nbytes += BLOCK
        for k in range(36):
            card = block[k * 80:(k + 1) * 80].decode("ascii")
            key = card[:8].strip()
            if key == "END":
                return header, nbytes
            if card[8:10] == "= " and key not in header:
                header[key] = parse_value(card[10:])
        if nbytes > BLOCK * 50:
            raise ValueError("FITS header has no END card within 50 blocks")


def check_primary(header):
    if header.get("SIMPLE") is not True:
        raise ValueError("SIMPLE != T")
    if header.get("BITPIX") != 8:
        raise ValueError(f"BITPIX {header.get('BITPIX')} != 8")
    if header.get("NAXIS") != 2:
        raise ValueError(f"NAXIS {header.get('NAXIS')} != 2")
    if header.get("BZERO", 0) not in (0, 0.0) or header.get("BSCALE", 1) not in (1, 1.0):
        raise ValueError("unexpected BZERO/BSCALE")
    if "BLANK" in header:
        raise ValueError("unexpected BLANK keyword")
    if header.get("CTYPE1") != "Longitude" or header.get("CTYPE2") != "Latitude":
        raise ValueError(f"unexpected CTYPE {header.get('CTYPE1')}/{header.get('CTYPE2')}")
    n1, n2 = header.get("NAXIS1"), header.get("NAXIS2")
    if not (isinstance(n1, int) and isinstance(n2, int) and 3500 <= n1 <= 4500 and 1800 <= n2 <= 2300):
        raise ValueError(f"implausible primary shape {n1}x{n2}")
    return n1, n2


def read_primary(path):
    """Return (header, data bytes, file sha256). Reads the whole gzip stream so
    the gzip CRC/length trailer is checked; extensions are skipped."""
    sha = hashlib.sha256()
    with open(path, "rb") as raw:
        for chunk in iter(lambda: raw.read(1 << 20), b""):
            sha.update(chunk)
    with gzip.open(path, "rb") as fh:
        header, _ = parse_header_blocks(fh.read)
        n1, n2 = check_primary(header)
        data = fh.read(n1 * n2)
        if len(data) != n1 * n2:
            raise ValueError("truncated primary data unit")
        pad = (-(n1 * n2)) % BLOCK
        if pad and len(fh.read(pad)) != pad:
            raise ValueError("truncated primary padding")
        rest = 0
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            rest += len(chunk)
        if rest % BLOCK:
            raise ValueError(f"trailing extension bytes {rest} not a multiple of {BLOCK}")
    return header, data, sha.hexdigest()


def code_histogram(data):
    counts = collections.Counter(data)
    return {str(code): counts[code] for code in sorted(counts)}


def check_codes(hist):
    bad = sorted(int(c) for c in hist if int(c) not in ALLOWED_CODES)
    if bad:
        raise ValueError(f"codes outside {{0,2..13}}: {bad}")
    if len(hist) < 4:
        raise ValueError(f"degenerate map: only codes {sorted(hist)}")


def era_of(datatyp):
    return "mag_field_only" if "only" in datatyp.lower() else "mag_ch"


def cmd_select(args):
    text = open(args.listing, encoding="utf-8", errors="replace").read()
    suffixes = collections.Counter(m.group(2) for m in ANY_RE.finditer(text))
    classic = {}
    for m in CLASSIC_RE.finditer(text):
        classic[int(m.group(4))] = m.group(1)
    crs = sorted(classic)
    if not crs or crs[0] != 1487 or crs[-1] != 2086 or len(crs) != 600:
        sys.exit(f"FATAL: classic map set changed: {len(crs)} maps {crs[:1]}..{crs[-1:]}")
    sys.stderr.write(f"listing: {sum(suffixes.values())} maps by suffix {dict(suffixes)}; classic CR{crs[0]}..CR{crs[-1]} ({len(crs)})\n")
    for k in range(args.count):
        cr = args.start + k * args.step
        if cr not in classic:
            sys.exit(f"FATAL: CR{cr} missing from classic listing")
        print(f"{cr}\t{classic[cr]}")


def cmd_header(args):
    raw = open(args.file, "rb").read()
    data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw)
    pos = [0]

    def read(n):
        chunk = data[pos[0]:pos[0] + n]
        pos[0] += n
        return chunk

    header, _ = parse_header_blocks(read)
    check_primary(header)
    print(json.dumps({k: header[k] for k in HEADER_KEYS if k in header}, sort_keys=True))


def cmd_validate(args):
    header, data, sha = read_primary(args.file)
    car = str(header.get("CAR_ROT", "")).replace(" ", "")
    if car != f"CR{args.cr}":
        raise SystemExit(f"FATAL: CAR_ROT {header.get('CAR_ROT')!r} != CR{args.cr}")
    if (header["NAXIS1"], header["NAXIS2"]) != (args.naxis1, args.naxis2):
        raise SystemExit(f"FATAL: shape {header['NAXIS1']}x{header['NAXIS2']} != pinned {args.naxis1}x{args.naxis2}")
    if args.sha256 and sha != args.sha256:
        raise SystemExit(f"FATAL: sha256 {sha} != pinned {args.sha256}")
    hist = code_histogram(data)
    check_codes(hist)
    print(f"{sha}\tCR{args.cr}\t{args.naxis1}x{args.naxis2}\tcodes={','.join(hist)}")


def cmd_build(args):
    out_dir = os.path.join(args.data_root, "samples", args.dataset_id, args.series_id)
    index_dir = os.path.join(args.data_root, "index", args.dataset_id)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(index_dir, exist_ok=True)
    pinned = {}
    if args.sha_tsv and os.path.exists(args.sha_tsv):
        for line in open(args.sha_tsv):
            sha, name = line.rstrip("\n").split("\t")
            pinned[name] = sha
    rows = []
    era_codes = collections.defaultdict(collections.Counter)
    era_maps = collections.Counter()
    with open(args.sources) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rec = dict(zip(head, line.rstrip("\n").split("\t")))
            path = os.path.join(args.downloads, "fits", rec["filename"])
            header, data, sha = read_primary(path)
            want_sha = rec.get("sha256", "").strip("-") or pinned.get(rec["filename"], "")
            if want_sha and sha != want_sha:
                raise SystemExit(f"FATAL: {rec['filename']} sha256 {sha} != {want_sha}")
            if str(header.get("CAR_ROT", "")).replace(" ", "") != f"CR{rec['cr']}":
                raise SystemExit(f"FATAL: CAR_ROT mismatch in {rec['filename']}")
            n1, n2 = header["NAXIS1"], header["NAXIS2"]
            if (n1, n2) != (int(rec["naxis1"]), int(rec["naxis2"])):
                raise SystemExit(f"FATAL: shape mismatch in {rec['filename']}")
            hist = code_histogram(data)
            check_codes(hist)
            name = f"cr{int(rec['cr']):04d}.u8"
            tmp = os.path.join(out_dir, name + ".tmp")
            with open(tmp, "wb") as out:
                out.write(data)
            os.replace(tmp, os.path.join(out_dir, name))
            era = era_of(str(header.get("DATATYP", "")))
            era_maps[era] += 1
            for code, count in hist.items():
                era_codes[era][code] += count
            values = [int(c) for c in hist]
            rows.append({
                "dataset_id": args.dataset_id,
                "series_id": args.series_id,
                "sample_path": os.path.join("samples", args.dataset_id, args.series_id, name),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(data),
                "value_count": len(data),
                "shape": [n2, n1],
                "axes": ["latitude_row", "carrington_longitude_col"],
                "car_rot": int(rec["cr"]),
                "date_obs": header.get("DATE_OBS", ""),
                "dates_co": header.get("DATES_CO", ""),
                "datatyp": header.get("DATATYP", ""),
                "era": era,
                "mapper": header.get("MAPPER", ""),
                "mediasrc": header.get("MEDIASRC", ""),
                "changes": header.get("CHANGES_", ""),
                "cdelt1": header.get("CDELT1"),
                "cdelt2": header.get("CDELT2"),
                "crval2": header.get("CRVAL2"),
                "min": min(values),
                "max": max(values),
                "code_histogram": hist,
                "sample_sha256": hashlib.sha256(data).hexdigest(),
                "source_file": rec["filename"],
                "source_sha256": sha,
                "source_url": rec["url"],
            })
            print(f"built {name} {n1}x{n2} era={era} codes={','.join(hist)}", flush=True)
    tmp = os.path.join(index_dir, "samples.jsonl.tmp")
    with open(tmp, "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(index_dir, "samples.jsonl"))
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"samples={len(rows)} total_bytes={total}")
    for era in sorted(era_maps):
        tot = sum(era_codes[era].values())
        share = ", ".join(f"{c}:{era_codes[era][c] / tot:.4f}" for c in sorted(era_codes[era], key=int))
        print(f"era {era}: maps={era_maps[era]} code_share {{{share}}}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select")
    p.add_argument("--listing", required=True)
    p.add_argument("--start", type=int, default=1487)
    p.add_argument("--step", type=int, default=12)
    p.add_argument("--count", type=int, default=50)
    p = sub.add_parser("header")
    p.add_argument("--file", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--cr", type=int, required=True)
    p.add_argument("--naxis1", type=int, required=True)
    p.add_argument("--naxis2", type=int, required=True)
    p.add_argument("--sha256", default="")
    p = sub.add_parser("build")
    p.add_argument("--sources", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--dataset-id", required=True)
    p.add_argument("--series-id", required=True)
    p.add_argument("--sha-tsv", default="")
    args = parser.parse_args()
    try:
        {"select": cmd_select, "header": cmd_header, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)
    except ValueError as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
