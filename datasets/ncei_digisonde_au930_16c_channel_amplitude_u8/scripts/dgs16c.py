#!/usr/bin/env python3
"""Digisonde 16-channel raw ionogram (.16C) helper for the AU930 2023 recipe.

Pure standard library. Subcommands:
  select-days   choose target DOYs from the year directory listing
  parse-listing list (filename, size label, Last-Modified) of a raw/ listing
  probe         check a 4096-byte block fetched by range GET (discovery)
  validate      validate one downloaded .16C file (download.sh)
  build         validate every pinned file and write amplitude samples + index
  selftest      exercise the parser on synthetic 16C files

File layout (Bullett, Galkin & Kitrosser, "Digisonde 256 data decoding: 16
channel ionograms", NCEI documentation 'D256 16C Specification.pdf'):
  - the file is a sequence of 4096-byte blocks, one per sounding frequency;
  - each block is 16 channel records of 256 bytes, each record being 128
    range-bin amplitude bytes followed by 128 range-bin phase bytes;
  - the low 4 bits of block byte 0 carry the record type (12 for this
    program; routine IRTYPE);
  - the ionogram 'preface' (instrument parameters) is encoded serially into
    the least significant bit of the amplitude bytes: preface characters 1-31
    in block bytes 5-128 (channel 1 amplitudes) and characters 32-57 in block
    bytes 257-360 (channel 2 amplitudes) for record type 12 (routine
    PREF_16C). Each character is one 4-bit nibble, least significant bit
    first (verified empirically: characters 1-11 read YYDDDHHMMSS, the time
    of each block, and characters 19-22 the sounding frequency in 100 kHz).

The emitted sample is the 190 x 16 x 128 amplitude bytes of one file, in file
order (frequency block, then channel, then range bin), copied verbatim.
"""
import argparse
import collections
import hashlib
import html
import json
import os
import re
import sys

BLOCK = 4096
NCH = 16
NRG = 128
REC = 2 * NRG
NBLOCKS = 190
FILE_SIZE = NBLOCKS * BLOCK  # 778240
AMP_PER_FILE = NBLOCKS * NCH * NRG  # 389120
RECORD_TYPE = 12
FREQ0_100KHZ = 10  # block b sounds at (10 + b) * 100 kHz = 1.0 .. 19.9 MHz
STATION = "AU930"
YEAR = 2023
NAME_RE = re.compile(r"^AU930_(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})\.16C$")

# Layout self-check thresholds (per file). Amplitude codes come from the
# DSP's logarithmic magnitude table and never fall below 8; phase bytes are
# near-uniform over 0-255, so ~3.7% of them are below 8. A misaligned or
# different layout would put phase bytes into the amplitude stream.
MAX_AMP_BELOW8_SHARE = 1e-4
MIN_PHASE_BELOW8_SHARE = 0.01
# Degeneracy limits per sample (outage / flat sounding).
MAX_MODE_SHARE = 0.5
MIN_DISTINCT = 32
FLAG_MODE_SHARE = 0.25


def die(msg):
    sys.exit("FATAL: " + msg)


def preface(blk):
    """Decode the 57 preface nibbles hidden in the amplitude LSBs."""
    bits = [blk[i] & 1 for i in range(4, 128)] + [blk[i] & 1 for i in range(256, 360)]
    out = []
    for k in range(0, len(bits), 4):
        v = bits[k] | (bits[k + 1] << 1) | (bits[k + 2] << 2) | (bits[k + 3] << 3)
        out.append("%X" % v)
    return "".join(out)


def name_time(name):
    m = NAME_RE.match(name)
    if not m:
        die("unexpected file name %r" % name)
    yyyy, ddd, hh, mi, ss = (int(x) for x in m.groups())
    return yyyy, ddd, hh * 3600 + mi * 60 + ss


def extract_amplitude(data):
    out = bytearray(AMP_PER_FILE)
    o = 0
    for base in range(0, len(data), REC):
        out[o:o + NRG] = data[base:base + NRG]
        o += NRG
    return bytes(out)


def check_block(blk, b, yyyy, ddd, sod0):
    """Return (ok, reason, block_sod) for block index b of a file."""
    if blk[0] & 0x0F != RECORD_TYPE:
        return False, "block %d record type %d != %d" % (b, blk[0] & 15, RECORD_TYPE), None
    p = preface(blk)
    t = p[:11]
    if not t.isdigit():
        return False, "block %d preface time not decimal: %r" % (b, t), None
    if int(t[0:2]) != yyyy % 100 or int(t[2:5]) != ddd:
        return False, "block %d preface date %s != file date %d/%03d" % (b, t[:5], yyyy, ddd), None
    hh, mi, ss = int(t[5:7]), int(t[7:9]), int(t[9:11])
    if hh > 23 or mi > 59 or ss > 59:
        return False, "block %d preface time invalid %s" % (b, t), None
    sod = hh * 3600 + mi * 60 + ss
    if not (sod0 <= sod <= sod0 + 900):
        return False, "block %d preface time %s outside file start + 15 min" % (b, t), None
    f = p[18:22]
    if not f.isdigit() or int(f) != FREQ0_100KHZ + b:
        return False, "block %d preface frequency field %r != %04d" % (b, f, FREQ0_100KHZ + b), None
    return True, "", sod


def validate_bytes(data, name):
    """Full structural validation of one file; returns stats dict or raises."""
    if len(data) != FILE_SIZE:
        die("%s: size %d != %d" % (name, len(data), FILE_SIZE))
    yyyy, ddd, sod0 = name_time(name)
    if yyyy != YEAR:
        die("%s: year %d != %d" % (name, yyyy, YEAR))
    last = -1
    first_t = last_t = None
    for b in range(NBLOCKS):
        blk = data[b * BLOCK:(b + 1) * BLOCK]
        ok, why, sod = check_block(blk, b, yyyy, ddd, sod0)
        if not ok:
            die("%s: %s" % (name, why))
        if sod < last:
            die("%s: block %d preface time goes backwards" % (name, b))
        last = sod
        if b == 0:
            first_t = sod
        last_t = sod
    amp = extract_amplitude(data)
    phase_low = 0
    for base in range(NRG, len(data), REC):
        seg = data[base:base + NRG]
        phase_low += sum(seg.count(bytes([v])) for v in range(8))
    amp_low = sum(amp.count(bytes([v])) for v in range(8))
    if amp_low / len(amp) > MAX_AMP_BELOW8_SHARE:
        die("%s: %d amplitude bytes below 8 (layout mismatch?)" % (name, amp_low))
    if phase_low / len(amp) < MIN_PHASE_BELOW8_SHARE:
        die("%s: phase bytes below 8 share %.4f < %.2f (layout mismatch?)"
            % (name, phase_low / len(amp), MIN_PHASE_BELOW8_SHARE))
    hist = collections.Counter(amp)
    mode_v, mode_n = hist.most_common(1)[0]
    stats = {
        "file": name,
        "amp_min": min(hist),
        "amp_max": max(hist),
        "amp_distinct": len(hist),
        "amp_mode": mode_v,
        "amp_mode_share": round(mode_n / len(amp), 6),
        "amp_below8": amp_low,
        "phase_below8_share": round(phase_low / len(amp), 6),
        "sweep_start_sod": first_t,
        "sweep_end_sod": last_t,
    }
    return amp, stats


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            rows.append(dict(zip(header, line.split("\t"))))
    return rows


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- discovery
def cmd_select_days(a):
    text = open(a.html, encoding="utf-8", errors="replace").read()
    listed = sorted({int(x) for x in re.findall(r'href="(\d{3})/"', text)})
    import datetime
    chosen = []
    for month in range(1, 13):
        for day in (5, 20):
            t = datetime.date(YEAR, month, day)
            nxt = datetime.date(YEAR + (month == 12), month % 12 + 1, 1)
            lo = t.timetuple().tm_yday
            hi = nxt.timetuple().tm_yday - 1 if month < 12 else 365
            pick = next((d for d in listed if lo <= d <= hi), None)
            if pick is None:
                print("no listed DOY for target %s" % t, file=sys.stderr)
                continue
            if any(p == pick for _, p in chosen):
                print("target %s -> DOY %03d already chosen; skipped" % (t, pick), file=sys.stderr)
                continue
            chosen.append((t.isoformat(), pick))
    for t, d in chosen:
        print("%s\t%03d" % (t, d))


def cmd_parse_listing(a):
    text = open(a.html, encoding="utf-8", errors="replace").read()
    rows = re.findall(
        r'<a href="(AU930_\d{13}\.16C)">[^<]*</a></td><td align="right">([^<]*)</td>'
        r'<td align="right">([^<]*)</td>', text)
    for name, lm, size in rows:
        print("%s\t%s\t%s" % (html.unescape(name), lm.strip(), size.strip()))


def cmd_probe(a):
    """Check one range-fetched block: prints 'OK\t<total>' or a reason."""
    blk = open(a.block_bin, "rb").read()
    hdr = open(a.headers, encoding="latin1").read()
    m = re.findall(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)", hdr)
    if not m:
        print("NO_CONTENT_RANGE")
        return
    start, end, total = (int(x) for x in m[-1])
    if total != FILE_SIZE:
        print("SIZE_%d" % total)
        return
    if len(blk) != BLOCK or start != a.block * BLOCK:
        print("SHORT_BLOCK")
        return
    yyyy, ddd, sod0 = name_time(a.name)
    ok, why, sod = check_block(blk, a.block, yyyy, ddd, sod0)
    if not ok:
        print("BAD " + why.replace("\t", " "))
        return
    amps = bytearray()
    for c in range(NCH):
        amps += blk[c * REC:c * REC + NRG]
    hist = collections.Counter(amps)
    share = hist.most_common(1)[0][1] / len(amps)
    if len(hist) < 16 or share > 0.6:
        print("FLAT distinct=%d mode_share=%.3f" % (len(hist), share))
        return
    print("OK\t%d\t%02d:%02d:%02d" % (total, sod // 3600, sod % 3600 // 60, sod % 60))


# ---------------------------------------------------------------- download
def cmd_validate(a):
    data = open(a.file, "rb").read()
    name = os.path.basename(a.file)
    _, stats = validate_bytes(data, name)
    if a.sha256 and a.sha256 != "-":
        got = hashlib.sha256(data).hexdigest()
        if got != a.sha256:
            die("%s: sha256 %s != pinned %s" % (name, got, a.sha256))
    print("valid %s amp=[%d,%d] distinct=%d mode=%d share=%.3f" % (
        name, stats["amp_min"], stats["amp_max"], stats["amp_distinct"],
        stats["amp_mode"], stats["amp_mode_share"]))


# ---------------------------------------------------------------- build
def cmd_build(a):
    rows = read_sources(a.sources)
    if not rows:
        die("empty sources")
    series = "au930_16c_channel_amplitude_u8"
    out_dir = os.path.join(a.samples_dir, series)
    os.makedirs(out_dir, exist_ok=True)
    for old in os.listdir(out_dir):
        if old.endswith(".u8"):
            os.remove(os.path.join(out_dir, old))
    shas = {}
    sha_file = os.path.join(a.downloads, "sha256.tsv")
    if os.path.exists(sha_file):
        for line in open(sha_file, encoding="utf-8"):
            parts = line.split()
            if len(parts) == 2:
                shas[parts[1]] = parts[0]
    index_rows, stats_rows, flagged = [], [], []
    for r in rows:
        name = r["filename"]
        path = os.path.join(a.downloads, r["doy"], name)
        if not os.path.exists(path):
            die("missing download %s" % path)
        data = open(path, "rb").read()
        got = hashlib.sha256(data).hexdigest()
        pinned = r.get("sha256", "-")
        if pinned and pinned != "-" and got != pinned:
            die("%s: sha256 %s != pinned %s" % (name, got, pinned))
        if name in shas and shas[name] != got:
            die("%s: sha256 differs from download record" % name)
        amp, st = validate_bytes(data, name)
        if st["amp_mode_share"] > MAX_MODE_SHARE or st["amp_distinct"] < MIN_DISTINCT:
            die("%s: degenerate sounding (mode share %.3f, %d distinct)"
                % (name, st["amp_mode_share"], st["amp_distinct"]))
        if st["amp_mode_share"] > FLAG_MODE_SHARE:
            flagged.append(name)
        st["sha256"] = got
        stats_rows.append(st)
        out_name = name[:-4] + ".u8"
        out_path = os.path.join(out_dir, out_name)
        with open(out_path, "wb") as fh:
            fh.write(amp)
        index_rows.append({
            "dataset_id": a.dataset_id,
            "series_id": series,
            "sample_path": os.path.relpath(out_path, a.data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(amp),
            "value_count": len(amp),
            "shape": [NBLOCKS, NCH, NRG],
            "axes": ["sounding_frequency", "channel", "range_bin"],
            "source_file": name,
            "sounding_start_utc": "%d-%s %02d:%02d:%02d" % (
                YEAR, r["doy"], st["sweep_start_sod"] // 3600,
                st["sweep_start_sod"] % 3600 // 60, st["sweep_start_sod"] % 60),
            "min": st["amp_min"],
            "max": st["amp_max"],
            "distinct": st["amp_distinct"],
            "mode_share": st["amp_mode_share"],
        })
        print("built %s distinct=%d max=%d mode=%d share=%.3f" % (
            out_name, st["amp_distinct"], st["amp_max"], st["amp_mode"], st["amp_mode_share"]))
    index_rows.sort(key=lambda x: x["sample_path"])
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    total = sum(r["sample_size_bytes"] for r in index_rows)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    days = sorted({r["doy"] for r in rows})
    summary = {
        "samples": len(index_rows),
        "total_bytes": total,
        "days": len(days),
        "doys": days,
        "flagged_mode_share_gt_%.2f" % FLAG_MODE_SHARE: flagged,
        "amp_max_overall": max(s["amp_max"] for s in stats_rows),
        "amp_distinct_min": min(s["amp_distinct"] for s in stats_rows),
        "amp_mode_share_max": max(s["amp_mode_share"] for s in stats_rows),
        "per_file": stats_rows,
    }
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print("build summary: samples=%d bytes=%d days=%d flagged=%d max_mode_share=%.3f"
          % (len(index_rows), total, len(days), len(flagged), summary["amp_mode_share_max"]))


# ---------------------------------------------------------------- selftest
def synth_file(name, seed):
    import random
    rnd = random.Random(seed)
    yyyy, ddd, sod0 = name_time(name)
    data = bytearray()
    comb = [8, 25, 32, 40, 42, 48, 49, 50, 53, 56, 61, 65, 74, 90, 120, 200]
    for b in range(NBLOCKS):
        blk = bytearray()
        for c in range(NCH):
            blk += bytes(rnd.choice(comb) for _ in range(NRG))
            blk += bytes(rnd.randrange(256) for _ in range(NRG))
        sod = sod0 + b
        t = "%02d%03d%02d%02d%02d" % (yyyy % 100, ddd, sod // 3600, sod % 3600 // 60, sod % 60)
        pref = t + "1140000" + "%04d" % (FREQ0_100KHZ + b) + "00060C3100011201CE1304151424001123A"
        assert len(pref) == 57, len(pref)
        bits = []
        for ch in pref:
            v = int(ch, 16)
            bits += [(v >> k) & 1 for k in range(4)]
        pos = list(range(4, 128)) + list(range(256, 360))
        for p, bit in zip(pos, bits):
            blk[p] = (blk[p] & 0xFE) | bit
        blk[0] = (blk[0] & 0xF0) | RECORD_TYPE
        data += blk
    return bytes(data)


def cmd_selftest(_a):
    name = "AU930_2023100180005.16C"
    data = synth_file(name, 1)
    amp, st = validate_bytes(data, name)
    assert len(amp) == AMP_PER_FILE
    # independent extraction by explicit indices
    ref = bytes(data[b * BLOCK + c * REC + r] for b in range(NBLOCKS) for c in range(NCH) for r in range(NRG))
    assert ref == amp, "extraction mismatch"
    assert preface(data[:BLOCK])[:11] == "23100180005"
    # negative cases must fail
    def must_fail(buf, nm, label):
        try:
            validate_bytes(buf, nm)
        except SystemExit:
            print("selftest: rejected %s (expected)" % label)
            return
        raise AssertionError("accepted bad input: " + label)
    must_fail(data[:-1], name, "truncated file")
    must_fail(data[128:] + data[:128], name, "128-byte shift (phase as amplitude)")
    must_fail(data, "AU930_2023101180005.16C", "wrong file date")
    bad = bytearray(data)
    bad[BLOCK * 7] = (bad[BLOCK * 7] & 0xF0) | 3
    must_fail(bytes(bad), name, "wrong record type")
    swapped = bytearray(data)
    swapped[BLOCK * 3:BLOCK * 4], swapped[BLOCK * 4:BLOCK * 5] = data[BLOCK * 4:BLOCK * 5], data[BLOCK * 3:BLOCK * 4]
    must_fail(bytes(swapped), name, "out-of-order frequency blocks")
    print("selftest ok: amp distinct=%d mode share=%.3f" % (st["amp_distinct"], st["amp_mode_share"]))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select-days"); p.add_argument("--html", required=True)
    p = sub.add_parser("parse-listing"); p.add_argument("--html", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--name", required=True); p.add_argument("--block", type=int, required=True)
    p.add_argument("--block-bin", required=True); p.add_argument("--headers", required=True)
    p = sub.add_parser("validate"); p.add_argument("--file", required=True); p.add_argument("--sha256", default="-")
    p = sub.add_parser("build")
    for k in ("sources", "downloads", "samples-dir", "index", "stats", "data-root", "dataset-id"):
        p.add_argument("--" + k, required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    {"select-days": cmd_select_days, "parse-listing": cmd_parse_listing, "probe": cmd_probe,
     "validate": cmd_validate, "build": cmd_build, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
