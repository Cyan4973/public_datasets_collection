#!/usr/bin/env python3
"""Shared ZIP / Avaatech .spe parsing for the PANGAEA AWI XRF core-scanner recipe.

Pure standard library. Used by download.sh (payload validation) and
xrf_build.py (sample generation). verify.sh uses the independent
xrf_verify.py instead.

Commands:
  xrfzip.py selftest
  xrfzip.py check-jsonld <jsonld.json> <pangaea_id>
  xrfzip.py check-cd <cd.bin> <cd_entries> <cd_sha256>
  xrfzip.py check-span <cd.bin> <cd_entries> <span.bin> <span_start> <span_end> <run_folder> <n_spectra>
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
import zlib

CHANNELS = 2048
U16_MAX = 65535
LICENSE_URL = "https://creativecommons.org/licenses/by/3.0/"

# Selected excitation regime (see README): 10 kV, 1.2 mA (1199-1201 uA as
# written in the file name), 12 s live time, filter F1, Rh tube.
SPE_NAME_RE = re.compile(
    r"^(?P<core>.+)_(?P<section>\S+)\s+(?P<depth>\d+(?:[.,]\d+)?)mm\s+"
    r"(?P<live>\d+)s\s+(?P<kv>\d+)kV\s+(?P<ua>\d+)uA\s+(?P<filter>F\d)\.spe$"
)
REGIME = {"live": 12, "kv": 10, "ua": (1199, 1200, 1201), "filter": "F1"}


# ---------------------------------------------------------------- ZIP layer
def parse_eocd(tail: bytes, total_size: int) -> tuple[int, int, int]:
    """(cd_offset, cd_size, n_entries) from the last bytes of a ZIP file."""
    base = total_size - len(tail)
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        raise ValueError("no end-of-central-directory record")
    _, _, _, _, n, cdsz, cdoff, _ = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    if n == 0xFFFF or cdsz == 0xFFFFFFFF or cdoff == 0xFFFFFFFF:
        j = tail.rfind(b"PK\x06\x07", 0, i)
        if j < 0:
            raise ValueError("ZIP64 locator missing")
        _, _, z64off, _ = struct.unpack("<IIQI", tail[j:j + 20])
        k = z64off - base
        f = struct.unpack("<IQHHIIQQQQ", tail[k:k + 56])
        if f[0] != 0x06064B50:
            raise ValueError("bad ZIP64 EOCD")
        n, cdsz, cdoff = f[7], f[8], f[9]
    return cdoff, cdsz, n


def parse_cd(cd: bytes, n: int) -> list[dict]:
    """Central-directory entries in directory order."""
    out = []
    p = 0
    for _ in range(n):
        f = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        if f[0] != 0x02014B50:
            raise ValueError(f"bad central directory signature at {p}")
        flags, method, crc, csz, usz = f[3], f[4], f[7], f[8], f[9]
        nl, el, cl, lho = f[10], f[11], f[12], f[16]
        name_b = cd[p + 46:p + 46 + nl]
        extra = cd[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q + 4 <= len(extra):
            hid, hl = struct.unpack("<HH", extra[q:q + 4])
            if hid == 1:
                vals = list(struct.unpack("<%dQ" % (hl // 8), extra[q + 4:q + 4 + hl // 8 * 8]))
                if usz == 0xFFFFFFFF:
                    usz = vals.pop(0)
                if csz == 0xFFFFFFFF:
                    csz = vals.pop(0)
                if lho == 0xFFFFFFFF:
                    lho = vals.pop(0)
            q += 4 + hl
        name = name_b.decode("utf-8" if flags & 0x800 else "cp437")
        out.append({"name": name, "flags": flags, "method": method, "crc": crc,
                    "csize": csz, "usize": usz, "lho": lho})
        p += 46 + nl + el + cl
    if p != len(cd):
        raise ValueError(f"central directory length mismatch: parsed {p} of {len(cd)} bytes")
    return out


def member_bytes(span: bytes, span_start: int, entry: dict) -> bytes:
    """Inflate one member located inside a byte span of the ZIP; checks CRC32."""
    p = entry["lho"] - span_start
    if p < 0 or p + 30 > len(span):
        raise ValueError(f"member outside span: {entry['name']}")
    sig, _, flags, method, _, _, crc, csz, usz, nl, el = struct.unpack("<IHHHHHIIIHH", span[p:p + 30])
    if sig != 0x04034B50:
        raise ValueError(f"bad local header for {entry['name']}")
    name = span[p + 30:p + 30 + nl].decode("utf-8" if flags & 0x800 else "cp437")
    if name != entry["name"]:
        raise ValueError(f"local name {name!r} != central name {entry['name']!r}")
    if method != entry["method"] or method not in (0, 8):
        raise ValueError(f"unsupported/mismatched method {method} for {name}")
    if flags & 0x1:
        raise ValueError(f"encrypted member {name}")
    q = p + 30 + nl + el
    end = q + entry["csize"]
    if end > len(span):
        raise ValueError(f"member data runs past span end: {name}")
    data = span[q:end]
    raw = zlib.decompress(data, -15) if method == 8 else data
    if len(raw) != entry["usize"]:
        raise ValueError(f"size mismatch for {name}")
    if zlib.crc32(raw) & 0xFFFFFFFF != entry["crc"]:
        raise ValueError(f"CRC32 mismatch for {name}")
    return raw


def run_entries(entries: list[dict], run_folder: str) -> list[dict]:
    """Every file member (no directory entries) directly inside run_folder."""
    prefix = run_folder + "/"
    return [e for e in entries if e["name"].startswith(prefix) and "/" not in e["name"][len(prefix):]
            and not e["name"].endswith("/")]


# ---------------------------------------------------------------- .spe layer
def parse_name(basename: str) -> dict | None:
    m = SPE_NAME_RE.match(basename)
    if not m:
        return None
    sec = m.group("section")
    lead = re.match(r"\d+", sec)
    return {"core": m.group("core"), "section": sec, "section_key": (int(lead.group()) if lead else -1, sec),
            "depth_mm": float(m.group("depth").replace(",", ".")),
            "live": int(m.group("live")), "kv": int(m.group("kv")), "ua": int(m.group("ua")),
            "filter": m.group("filter")}


def in_regime(meta: dict | None) -> bool:
    return (meta is not None and meta["live"] == REGIME["live"] and meta["kv"] == REGIME["kv"]
            and meta["ua"] in REGIME["ua"] and meta["filter"] == REGIME["filter"])


def parse_spe(raw: bytes) -> dict:
    """Parse an Avaatech/Canberra ASCII .spe: header blocks and the $DATA block."""
    text = raw.decode("latin-1")
    blocks: dict[str, list[str]] = {}
    key = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("$") and s.endswith(":"):
            key = s[1:-1]
            if key in blocks:
                raise ValueError(f"duplicate block ${key}")
            blocks[key] = []
        elif key is not None and s:
            blocks[key].append(s)
    for need in ("ACC_VOLT", "TUBE_CUR", "MEAS_TIM", "DATA"):
        if need not in blocks:
            raise ValueError(f"missing ${need}")
    data = blocks["DATA"]
    first, last = (int(x) for x in data[0].split())
    if (first, last) != (0, CHANNELS - 1):
        raise ValueError(f"channel range {first}..{last}, expected 0..{CHANNELS - 1}")
    values = [int(x) for row in data[1:] for x in row.split()]
    if len(values) != CHANNELS:
        raise ValueError(f"{len(values)} channel values, expected {CHANNELS}")
    if min(values) < 0:
        raise ValueError("negative channel value")
    # Counts above 65535 are genuine (strong Ca K-alpha peaks in carbonate-rich
    # cores); they are accepted here and the build drops such cores whole.
    times = blocks["MEAS_TIM"][0].split()
    return {"acc_volt": float(blocks["ACC_VOLT"][0]), "tube_cur_ma": float(blocks["TUBE_CUR"][0]),
            "live_s": int(times[0]), "real_s": int(times[1]) if len(times) > 1 else None,
            "date": blocks.get("DATE_MEA", [""])[0], "values": values}


def header_in_regime(spe: dict) -> bool:
    return (abs(spe["acc_volt"] - 10.0) < 1e-6 and 1.1985 <= spe["tube_cur_ma"] <= 1.2015
            and spe["live_s"] == REGIME["live"])


# ---------------------------------------------------------------- commands
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def check_jsonld(path: str, pid: str) -> None:
    d = json.load(open(path, encoding="utf-8"))
    if d.get("identifier") != f"https://doi.org/10.1594/PANGAEA.{pid}":
        raise SystemExit(f"FATAL: JSON-LD identifier {d.get('identifier')!r} for {pid}")
    if d.get("license") != LICENSE_URL:
        raise SystemExit(f"FATAL: PANGAEA.{pid} license {d.get('license')!r} != {LICENSE_URL}")
    if d.get("conditionsOfAccess") != "unrestricted" or d.get("isAccessibleForFree") is not True:
        raise SystemExit(f"FATAL: PANGAEA.{pid} access {d.get('conditionsOfAccess')!r}")
    print(f"PANGAEA.{pid} JSON-LD ok: {d.get('name')}")


def check_cd(path: str, n: int, sha: str) -> list[dict]:
    b = open(path, "rb").read()
    got = sha256_bytes(b)
    if got != sha:
        raise SystemExit(f"FATAL: central directory sha256 {got} != pinned {sha}")
    return parse_cd(b, n)


def check_span(cd_path: str, n: int, span_path: str, start: int, end: int, run_folder: str, n_spectra: int) -> None:
    entries = parse_cd(open(cd_path, "rb").read(), n)
    span = open(span_path, "rb").read()
    if len(span) != end - start + 1:
        raise SystemExit(f"FATAL: span has {len(span)} bytes, expected {end - start + 1}")
    inside = [e for e in entries if start <= e["lho"] <= end]
    spe = over = 0
    for e in inside:
        raw = member_bytes(span, start, e)
        if e["name"].startswith(run_folder + "/") and e["name"].endswith(".spe"):
            over += max(parse_spe(raw)["values"]) > U16_MAX
            spe += 1
    run = [e for e in run_entries(entries, run_folder) if e["name"].endswith(".spe")]
    if spe != n_spectra or len(run) != n_spectra:
        raise SystemExit(f"FATAL: {spe} .spe in span / {len(run)} in run folder, expected {n_spectra}")
    print(f"span ok: {len(inside)} members CRC-checked, {spe} spectra parsed"
          + (f" ({over} with counts > {U16_MAX}: core will be dropped by the build)" if over else ""))


def _synthetic_spe(values: list[int], live: int = 12, cur: str = "1.200") -> bytes:
    rows = ["$SPEC_ID:", "  10.0", "", "$USER_ID:", "Slit down  core: 10.00 mm", "", "$ACC_VOLT:", "  10.0", "",
            "$TUBE_CUR:", f"  {cur}", "", "$MEAS_TIM:", f"     {live}     17", "", "$DATE_MEA:", "07-19-2012", "",
            "$DATA:", "      0   2047"]
    for i in range(0, len(values), 10):
        rows.append("".join(f"{v:7d}" for v in values[i:i + 10]))
    return ("\r\n".join(rows) + "\r\n").encode("latin-1")


def selftest() -> None:
    import io
    import random
    import zipfile
    rnd = random.Random(7)
    folder = "X-1_xrf-raw/Run 1 at  10kV"
    names, payloads = [], []
    for k, depth in enumerate((30.0, 10.0, 1000.0, 20.0)):
        vals = [rnd.randrange(0, 65536) if c < 1000 else 0 for c in range(CHANNELS)]
        sec = 488 if depth == 1000.0 else 0
        names.append(f"{folder}/X-1_{sec:04d} {depth:7.1f}mm  12s  10kV 1200uA F1.spe")
        payloads.append(_synthetic_spe(vals))
    for force64 in (False, True):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("X-1_xrf-raw/", b"")
            for i, (nm, pl) in enumerate(zip(names, payloads)):
                zi = zipfile.ZipInfo(nm)
                zi.compress_type = zipfile.ZIP_DEFLATED if i % 2 == 0 else zipfile.ZIP_STORED
                if force64:  # ZIP64 extra fields in the local headers
                    with z.open(zi, "w", force_zip64=True) as w:
                        w.write(pl)
                else:
                    z.writestr(zi, pl)
            z.writestr("X-1_xrf-raw/Run 2 at  30kV/X-1_0000   10.0mm  10s  30kV 1800uA F4.spe", payloads[0])
        blob = buf.getvalue()
        cdoff, cdsz, n = parse_eocd(blob[-65536:], len(blob))
        entries = parse_cd(blob[cdoff:cdoff + cdsz], n)
        run = [e for e in run_entries(entries, folder) if e["name"].endswith(".spe")]
        assert len(run) == 4, run
        start = min(e["lho"] for e in run)
        span = blob[start:cdoff]
        for e, pl in zip(run, payloads):
            assert member_bytes(span, start, e) == pl
            spe = parse_spe(member_bytes(span, start, e))
            assert header_in_regime(spe) and len(spe["values"]) == CHANNELS
            meta = parse_name(e["name"].rsplit("/", 1)[1])
            assert in_regime(meta), meta
        order = sorted(run, key=lambda e: (parse_name(e["name"].rsplit("/", 1)[1])["core"],
                                           parse_name(e["name"].rsplit("/", 1)[1])["section_key"],
                                           parse_name(e["name"].rsplit("/", 1)[1])["depth_mm"]))
        assert [parse_name(e["name"].rsplit("/", 1)[1])["depth_mm"] for e in order] == [10.0, 20.0, 30.0, 1000.0]
        # corruption is detected
        bad = bytearray(span)
        bad[run[1]["lho"] - start + 60] ^= 0xFF
        try:
            member_bytes(bytes(bad), start, run[1])
        except (ValueError, zlib.error):
            pass
        else:
            raise AssertionError("corruption not detected")
    assert max(parse_spe(_synthetic_spe([70000] + [0] * 2047))["values"]) == 70000
    for bad in (_synthetic_spe([1] * 2047), _synthetic_spe([-1] + [0] * 2047)):
        try:
            parse_spe(bad)
        except ValueError:
            continue
        raise AssertionError("bad spectrum accepted")
    assert not header_in_regime(parse_spe(_synthetic_spe([0] * CHANNELS, live=8)))
    assert not header_in_regime(parse_spe(_synthetic_spe([0] * CHANNELS, cur="1.800")))
    assert not in_regime(parse_name("A_0000   10.0mm  12s  10kV 1200uA No-Filter   0.0mm Run1 Rep0.spe"))
    assert not in_regime(parse_name("A_0000   10.0mm  10s  10kV 1000uA F1.spe"))
    assert parse_name("A_0000   10,0mm  12s  10kV 1200uA F1.spe")["depth_mm"] == 10.0
    m = parse_name("PS69-246-1_00TC  180.0mm  12s  10kV 1200uA F1.spe")
    assert m["core"] == "PS69-246-1" and m["section_key"] == (0, "00TC") and in_regime(m)
    assert parse_name("G_x_0581-0681  870.0mm  12s  10kV 1200uA F1.spe")["section_key"] == (581, "0581-0681")
    assert parse_name("P_0151W 1000.0mm  12s  10kV 1200uA F1.spe")["section_key"] == (151, "0151W")
    print("xrfzip selftest ok")


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "selftest":
        selftest()
    elif cmd == "check-jsonld":
        check_jsonld(argv[2], argv[3])
    elif cmd == "check-cd":
        check_cd(argv[2], int(argv[3]), argv[4])
        print("central directory ok")
    elif cmd == "check-span":
        check_span(argv[2], int(argv[3]), argv[4], int(argv[5]), int(argv[6]), argv[7], int(argv[8]))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
