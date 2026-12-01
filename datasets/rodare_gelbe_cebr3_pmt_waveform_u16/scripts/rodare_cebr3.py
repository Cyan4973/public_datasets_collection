#!/usr/bin/env python3
"""RODARE 2807 (HZDR gELBE) CeBr3 + PMT digitizer waveform recipe helper.

Pure standard library. Subcommands:

  check-record   validate the RODARE record JSON (license, DOI, pinned files)
  check-select   re-derive the run selection from Data_table.xlsx and compare
                 it with the pinned runs.tsv
  check-prefix   semantically validate one streamed tar.gz prefix
  build          emit one uint16 sample per pinned run + samples.jsonl

Each pinned run is a gzip-compressed tar (`./<run>/` directory, small
metadata members, then the 16 GiB headerless `chA.bin`). The server ignores
HTTP Range, so download.sh streams only a fixed-length leading prefix of each
tar.gz. This module inflates that truncated gzip stream, walks the tar
headers (GNU base-256 size for chA.bin), skips the 32-word DAQ preamble of
chA.bin and keeps exactly RF_FRAMES * 2500 consecutive samples.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

DATASET_ID = "rodare_gelbe_cebr3_pmt_waveform_u16"
SERIES_ID = "cebr3_pmt_anode_adc14_u16"
RECORD_DOI = "10.14278/rodare.2807"
RECORD_LICENSE = "CC-BY-4.0"
XLSX_KEY = "Data_table.xlsx"
XLSX_MD5 = "71e58afa066e73e1a255eb59d43e5ecb"
XLSX_SHA256 = "c2fe7229d0c89082e0b61396634c37152586ae6874abad20981432f21efc6f90"

PREFIX_BYTES = 6291456          # streamed tar.gz prefix per run (6 MiB)
PIN_BYTES = 1048576             # leading bytes whose SHA-256 is pinned in runs.tsv
CHA_SIZE = 17179869184          # chA.bin member size (16 GiB) of every selected run
PREAMBLE_WORDS = 32             # DAQ block preamble at the start of chA.bin
FRAME = 2500                    # samples per 13 RF periods (phase-locked digitizer)
RF_FRAMES = 1600                # frames kept per run
VALUES = RF_FRAMES * FRAME      # 4,000,000 samples = 1.6 ms at 2.5 GS/s
NEED_BYTES = (PREAMBLE_WORDS + VALUES) * 2
PULSE_THRESHOLD = 300           # ADC codes above the sample median
MIN_PULSES = 40                 # >= 25 kcps of >300-code pulses in 1.6 ms
MAX_MODE_FRACTION = 0.90

# Preamble words 0..15 are fixed markers; 16..27 are zero; 28..31 vary.
PREAMBLE_MARKER = [0xBEEF, 0xDEAD] * 4 + [0xAFFE] * 8
ALLOWED_META = re.compile(r"^(chA\.root|gui\.png|log\.root|zdt\.log|hv\d*\.txt)$")
REQUIRED_META = ("chA.root", "gui.png", "log.root")


def read_runs(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) != 8:
            raise SystemExit(f"FATAL: malformed runs.tsv line: {line!r}")
        rows.append({
            "run": f[0], "tar_size": int(f[1]), "md5": f[2], "paddle_count": f[3],
            "gate_voltage": f[4], "source": f[5], "baseline": f[6], "pin_sha256": f[7],
        })
    return rows


# ---------------------------------------------------------------- record

def cmd_check_record(a) -> int:
    rec = json.loads(Path(a.record).read_text())
    md = rec.get("metadata", {})
    lic = (md.get("license") or {}).get("id")
    if lic != RECORD_LICENSE:
        raise SystemExit(f"FATAL: record license {lic!r} != {RECORD_LICENSE}")
    if md.get("doi") != RECORD_DOI:
        raise SystemExit(f"FATAL: record DOI {md.get('doi')!r} != {RECORD_DOI}")
    if md.get("access_right") != "open":
        raise SystemExit(f"FATAL: access_right {md.get('access_right')!r}")
    files = {f["key"]: f for f in rec.get("files", [])}
    x = files.get(XLSX_KEY)
    if not x or x.get("checksum") != "md5:" + XLSX_MD5:
        raise SystemExit("FATAL: Data_table.xlsx missing or checksum changed in record")
    bad = 0
    for r in read_runs(Path(a.runs)):
        f = files.get(r["run"] + ".tar.gz")
        if not f or f.get("size") != r["tar_size"] or f.get("checksum") != "md5:" + r["md5"]:
            print(f"MISMATCH {r['run']}: record has {f and (f.get('size'), f.get('checksum'))}")
            bad += 1
        elif a.urls:
            print(f"{r['run']}\t{f['links']['self']}")
    if bad:
        raise SystemExit(f"FATAL: {bad} pinned runs differ from the live record")
    print(f"record ok license={lic} doi={md.get('doi')} files={len(files)}", file=sys.stderr)
    return 0


# ---------------------------------------------------------------- xlsx

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def read_xlsx_rows(path: Path) -> list[dict]:
    z = zipfile.ZipFile(path)
    ss = []
    for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
        ss.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
    sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))

    def col(ref: str) -> int:
        n = 0
        for ch in re.match(r"[A-Z]+", ref).group(0):
            n = n * 26 + ord(ch) - 64
        return n - 1

    grid = []
    for r in sheet.find("m:sheetData", NS):
        row = {}
        for c in r:
            v = c.find("m:v", NS)
            if v is None:
                is_ = c.find("m:is", NS)
                val = "".join(x.text or "" for x in is_.iter("{%s}t" % NS["m"])) if is_ is not None else ""
            else:
                val = ss[int(v.text)] if c.get("t") == "s" else v.text
            row[col(c.get("r"))] = (val or "").strip()
        grid.append(row)
    header = grid[0]
    names = {i: header[i] for i in header}
    return [{names[i]: row.get(i, "") for i in names} for row in grid[1:]]


def as_float(s: str):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def select_runs(rows: list[dict]) -> list[str]:
    """One detector configuration, beam on from the first recorded sample.

    PMT 3, divider base 6, shaping/clipping board CB 4, HV 900 V, 13 MHz RF,
    Active=1, Completed=2, 16 GiB chA.bin, recorded on 2023-10-20 before
    15:00 (from the 15:15 run on, the log notes the acquisition order changed
    to "first run DAQ => init beam", so later leading prefixes are beam-off),
    and PaddleCount >= 2000 (beam current clearly on; excludes dark-current
    and unknown-paddle runs).
    """
    keep = []
    for r in rows:
        name = r.get("FolderName", "")
        if not name.startswith("2023-10-20_") or name[11:19] >= "15.00.00":
            continue
        if (r.get("Active"), r.get("PMT"), r.get("Base"), r.get("CB"), r.get("HV"), r.get("RF"), r.get("Completed"), r.get("fileSize")) != (
            "1", "3", "6", "4", "900", "13", "2", str(CHA_SIZE)):
            continue
        pc = as_float(r.get("PaddleCount", ""))
        if pc is None or pc < 2000:
            continue
        keep.append(name)
    return sorted(keep)


def cmd_check_select(a) -> int:
    xl = Path(a.xlsx)
    data = xl.read_bytes()
    if hashlib.sha256(data).hexdigest() != XLSX_SHA256 or hashlib.md5(data).hexdigest() != XLSX_MD5:
        raise SystemExit("FATAL: Data_table.xlsx checksum mismatch")
    derived = select_runs(read_xlsx_rows(xl))
    pinned = sorted(r["run"] for r in read_runs(Path(a.runs)))
    if derived != pinned:
        raise SystemExit(f"FATAL: selection mismatch\n derived={derived}\n pinned={pinned}")
    print(f"selection ok runs={len(pinned)}", file=sys.stderr)
    return 0


# ---------------------------------------------------------------- tar walk

def tar_size(h: bytes) -> int:
    s = h[124:136]
    if s[0] & 0x80:  # GNU base-256 (needed for members >= 8 GiB)
        return int.from_bytes(bytes([s[0] & 0x7F]) + s[1:], "big")
    return int(s.rstrip(b"\0 ").decode() or "0", 8)


def tar_checksum_ok(h: bytes) -> bool:
    stored = h[148:156].rstrip(b"\0 ").decode()
    calc = sum(h[:148]) + 8 * 32 + sum(h[156:])
    return stored != "" and int(stored, 8) == calc


class Prefix:
    """Inflate a truncated .tar.gz prefix and locate chA.bin samples."""

    def __init__(self, path: Path, run: str):
        self.path = Path(path)
        self.run = run
        d = zlib.decompressobj(31)
        out = bytearray()
        with open(self.path, "rb") as f:
            while True:
                b = f.read(1 << 20)
                if not b:
                    break
                out += d.decompress(b)
        if d.eof:
            raise ValueError("gzip stream ended inside the prefix (unexpected short archive)")
        self.raw = bytes(out)
        self.members = []
        self.cha_offset = None
        self._walk()

    def _walk(self) -> None:
        raw, off = self.raw, 0
        root = f"./{self.run}/"
        while True:
            if off + 512 > len(raw):
                raise ValueError(f"tar header beyond inflated prefix at {off}; members={self.members}")
            h = raw[off:off + 512]
            if h == b"\0" * 512:
                raise ValueError("end-of-archive before chA.bin")
            if h[257:263] not in (b"ustar ", b"ustar\0") or not tar_checksum_ok(h):
                raise ValueError(f"bad tar header at {off}")
            name = h[:100].rstrip(b"\0").decode()
            typ = chr(h[156])
            size = tar_size(h)
            self.members.append((name, typ, size))
            if not self.members[1:]:
                if name != root or typ != "5":
                    raise ValueError(f"first member {name!r}/{typ} is not the run directory {root!r}")
            elif name == root + "chA.bin":
                if typ != "0" or size != CHA_SIZE:
                    raise ValueError(f"chA.bin type/size {typ}/{size} != 0/{CHA_SIZE}")
                if not (h[124] & 0x80):
                    raise ValueError("chA.bin size not GNU base-256 encoded")
                base = {m[0][len(root):] for m in self.members[1:-1]}
                missing = [m for m in REQUIRED_META if m not in base]
                if missing:
                    raise ValueError(f"metadata members missing before chA.bin: {missing}")
                self.cha_offset = off + 512
                return
            else:
                if not name.startswith(root) or typ != "0" or not ALLOWED_META.match(name[len(root):]):
                    raise ValueError(f"unexpected member {name!r} type {typ}")
            off += 512 + ((size + 511) // 512) * 512

    def words(self, count: int) -> array.array:
        data = self.raw[self.cha_offset:self.cha_offset + count * 2]
        if len(data) < count * 2:
            raise ValueError(f"only {len(data)} chA.bin bytes inflated, need {count * 2}")
        a = array.array("H")
        a.frombytes(data)
        if sys.byteorder != "little":
            a.byteswap()
        return a


def extract_signal(pref: Prefix) -> tuple[array.array, dict]:
    w = pref.words(PREAMBLE_WORDS + VALUES)
    if list(w[:16]) != PREAMBLE_MARKER or any(w[16:28]):
        raise ValueError(f"unexpected chA.bin preamble {list(w[:32])}")
    body = w[PREAMBLE_WORDS:]
    bit15 = sum(1 for v in body if v & 0x8000)
    if bit15:
        raise ValueError(f"{bit15} post-preamble words have bit 15 set (embedded header?)")
    paddle_low = sum(1 for v in body if not (v & 0x4000))
    sig = array.array("H", (v & 0x3FFF for v in body))
    return sig, {"paddle_low_fraction": paddle_low / len(body), "preamble_tail": list(w[28:32])}


def signal_stats(sig: array.array) -> dict:
    c = collections.Counter(sig)
    mode, mc = c.most_common(1)[0]
    srt = sorted(c.items())
    acc, med = 0, None
    for v, k in srt:
        acc += k
        if acc * 2 >= len(sig):
            med = v
            break
    th, lo = med + PULSE_THRESHOLD, med + PULSE_THRESHOLD // 2
    pulses, above = 0, False
    for v in sig:
        if not above and v > th:
            pulses += 1
            above = True
        elif above and v < lo:
            above = False
    return {
        "min": srt[0][0], "max": srt[-1][0], "median": med, "mode": mode,
        "mode_fraction": mc / len(sig), "distinct": len(c), "pulses_gt300": pulses,
        "zero_fraction": c.get(0, 0) / len(sig), "saturated_fraction": c.get(0x3FFF, 0) / len(sig),
    }


def check_degenerate(st: dict, run: str) -> None:
    if st["mode_fraction"] > MAX_MODE_FRACTION:
        raise ValueError(f"{run}: mode fraction {st['mode_fraction']:.3f} > {MAX_MODE_FRACTION}")
    if st["distinct"] < 100 or st["max"] - st["min"] < PULSE_THRESHOLD:
        raise ValueError(f"{run}: degenerate value range {st}")
    if st["pulses_gt300"] < MIN_PULSES:
        raise ValueError(f"{run}: only {st['pulses_gt300']} pulses > median+{PULSE_THRESHOLD} (beam-off prefix?)")


def cmd_check_prefix(a) -> int:
    p = Path(a.prefix)
    data = p.read_bytes()
    if len(data) != PREFIX_BYTES:
        raise SystemExit(f"FATAL: prefix length {len(data)} != {PREFIX_BYTES}")
    if data[:3] != b"\x1f\x8b\x08":
        raise SystemExit("FATAL: prefix is not gzip")
    if hashlib.sha256(data[:PIN_BYTES]).hexdigest() != a.pin:
        raise SystemExit("FATAL: SHA-256 of the leading 1 MiB differs from the pin")
    try:
        pref = Prefix(p, a.run)
        sig, extra = extract_signal(pref)
        st = signal_stats(sig)
        check_degenerate(st, a.run)
    except (ValueError, zlib.error) as e:
        raise SystemExit(f"FATAL: {a.run}: {e}")
    print(f"prefix ok run={a.run} members={len(pref.members)} median={st['median']} "
          f"pulses={st['pulses_gt300']} mode_frac={st['mode_fraction']:.4f}", file=sys.stderr)
    print(hashlib.sha256(data).hexdigest())
    return 0


def cmd_list_config(a) -> int:
    """Discovery aid: all Active PMT3/Base6/CB4 runs (HV 900 and 1000 V)."""
    for r in read_xlsx_rows(Path(a.xlsx)):
        if (r.get("Active"), r.get("PMT"), r.get("Base"), r.get("CB")) == ("1", "3", "6", "4"):
            print("\t".join(r.get(k, "") for k in ("FolderName", "HV", "PaddleCount", "GateVoltage", "Source", "Completed")))
    return 0


def cmd_survey(a) -> int:
    """Discovery aid: beam-on/off statistics from a short prefix of any length."""
    try:
        pref = Prefix(Path(a.prefix), a.run)
        avail = (len(pref.raw) - pref.cha_offset) // 2 - PREAMBLE_WORDS
        w = pref.words(PREAMBLE_WORDS + avail)[PREAMBLE_WORDS:]
    except (ValueError, zlib.error) as e:
        print(f"{a.run}\tERROR\t{e}")
        return 0
    paddle_low = sum(1 for v in w if not (v & 0x4000)) / len(w)
    st = signal_stats(array.array("H", (v & 0x3FFF for v in w)))
    kcps = st["pulses_gt300"] / (len(w) * 0.4e-9) / 1e3
    print(f"{a.run}\tsamples={len(w)}\tmedian={st['median']}\tpulses_gt300_kcps={kcps:.0f}\t"
          f"paddle_low={paddle_low:.4f}\tzero={st['zero_fraction']:.4f}\tmode_frac={st['mode_fraction']:.4f}")
    return 0


# ---------------------------------------------------------------- build

def cmd_build(a) -> int:
    data_root = Path(a.data_root)
    dl = Path(a.downloads)
    out_dir = Path(a.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows, stats = [], []
    for r in read_runs(Path(a.runs)):
        run = r["run"]
        src = dl / "prefixes" / f"{run}.tar.gz.prefix"
        blob = src.read_bytes()
        if len(blob) != PREFIX_BYTES or hashlib.sha256(blob[:PIN_BYTES]).hexdigest() != r["pin_sha256"]:
            raise SystemExit(f"FATAL: {src} length or pinned SHA-256 mismatch")
        try:
            pref = Prefix(src, run)
            sig, extra = extract_signal(pref)
            st = signal_stats(sig)
            check_degenerate(st, run)
        except (ValueError, zlib.error) as e:
            raise SystemExit(f"FATAL: {run}: {e}")
        name = run.replace("+", "p") + ".u16le.bin"
        path = out_dir / name
        path.write_bytes(sig.tobytes())
        size = path.stat().st_size
        assert size == VALUES * 2
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": size, "value_count": VALUES,
            "source_run": run, "rf_frames": RF_FRAMES, "samples_per_frame": FRAME,
            "chA_word_offset": PREAMBLE_WORDS, "paddle_count": r["paddle_count"],
            "gate_voltage": r["gate_voltage"], "radioactive_source": r["source"],
            "min": st["min"], "max": st["max"], "median": st["median"],
            "mode_fraction": round(st["mode_fraction"], 6),
            "sha256": hashlib.sha256(sig.tobytes()).hexdigest(),
            "source_prefix_sha256": hashlib.sha256(blob).hexdigest(),
        })
        stats.append({"run": run, **st, **extra, "members": [m[0] for m in pref.members]})
        print(f"sample {name} median={st['median']} max={st['max']} pulses={st['pulses_gt300']} "
              f"zero={st['zero_fraction']:.4f} mode_frac={st['mode_fraction']:.4f}", file=sys.stderr)
    idx = Path(a.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with open(idx, "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    st_path = Path(a.stats)
    st_path.parent.mkdir(parents=True, exist_ok=True)
    st_path.write_text(json.dumps({
        "dataset_id": DATASET_ID, "samples": len(rows), "values_per_sample": VALUES,
        "total_bytes": sum(r["sample_size_bytes"] for r in rows), "runs": stats}, indent=1))
    print(f"built samples={len(rows)} bytes={sum(r['sample_size_bytes'] for r in rows)}", file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-record"); p.add_argument("--record", required=True); p.add_argument("--runs", required=True)
    p.add_argument("--urls", action="store_true")
    p = sub.add_parser("check-select"); p.add_argument("--xlsx", required=True); p.add_argument("--runs", required=True)
    p = sub.add_parser("check-prefix"); p.add_argument("--prefix", required=True); p.add_argument("--run", required=True)
    p.add_argument("--pin", required=True)
    p = sub.add_parser("survey"); p.add_argument("--prefix", required=True); p.add_argument("--run", required=True)
    p = sub.add_parser("list-config"); p.add_argument("--xlsx", required=True)
    p = sub.add_parser("build")
    for k in ("runs", "downloads", "samples-dir", "index", "stats", "data-root"):
        p.add_argument("--" + k, required=True)
    a = ap.parse_args()
    return {"check-record": cmd_check_record, "check-select": cmd_check_select,
            "check-prefix": cmd_check_prefix, "survey": cmd_survey,
            "list-config": cmd_list_config, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
