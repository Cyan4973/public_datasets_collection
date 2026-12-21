"""Semantic checks run by download.sh before a fetched file is accepted.

  meta   <dataset.json>          Mendeley record: id, version, DOI, name, CC BY 4.0
  tail   <cd_tail.bin>           sha256 pin; re-derive the run selection from the
                                 central directory and compare with the pins
  member <span.zipspan> <index>  inflate + CRC + .mea header/geometry check
"""
from __future__ import annotations

import collections
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gcims_mea as M  # noqa: E402
import gcims_pins as P  # noqa: E402


def check_meta(path: Path) -> None:
    m = json.loads(path.read_text(encoding="utf-8"))
    lic = m.get("data_licence") or {}
    problems = []
    if m.get("id") != P.MENDELEY_ID:
        problems.append(f"id {m.get('id')!r}")
    if m.get("version") != P.VERSION:
        problems.append(f"version {m.get('version')!r}")
    if (m.get("doi") or {}).get("id") != P.DOI:
        problems.append(f"doi {(m.get('doi') or {}).get('id')!r}")
    if m.get("name") != P.NAME:
        problems.append(f"name {m.get('name')!r}")
    if lic.get("short_name") != P.LICENCE_SHORT or lic.get("url") != P.LICENCE_URL:
        problems.append(f"licence {lic.get('short_name')!r} {lic.get('url')!r}")
    if problems:
        raise SystemExit("metadata check failed: " + "; ".join(problems))
    print(f"meta ok id={m['id']} version={m['version']} doi={P.DOI} licence={lic['short_name']}")


def parse_cd(tail: bytes) -> list[dict]:
    if len(tail) != P.CD_TAIL_LEN:
        raise SystemExit(f"tail length {len(tail)} != {P.CD_TAIL_LEN}")
    eocd = tail[-22:]
    sig, _d, _dc, n_disk, n_tot, cd_size, cd_off, clen = struct.unpack("<IHHHHIIH", eocd)
    if sig != 0x06054B50 or clen != 0 or n_disk != n_tot:
        raise SystemExit("bad EOCD record")
    if (n_tot, cd_size, cd_off) != (P.ZIP_ENTRIES, P.CD_SIZE, P.CD_OFFSET):
        raise SystemExit(f"EOCD {n_tot}/{cd_size}/{cd_off} disagrees with pins")
    entries = []
    p = 0
    for _ in range(n_tot):
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        if f[0] != 0x02014B50:
            raise SystemExit(f"bad central-directory signature at {p}")
        nl, xl, cl = f[10], f[11], f[12]
        entries.append({
            "flags": f[3], "method": f[4], "crc": f[7], "csize": f[8], "usize": f[9],
            "offset": f[16], "name": tail[p + 46:p + 46 + nl].decode("utf-8"),
            "name_len": nl,
        })
        p += 46 + nl + xl + cl
    if p != cd_size:
        raise SystemExit("central directory length mismatch")
    entries.sort(key=lambda e: e["offset"])
    for i, e in enumerate(entries):
        e["span"] = (entries[i + 1]["offset"] if i + 1 < len(entries) else cd_off) - e["offset"]
    return entries


def derive_selection(entries: list[dict]) -> list[tuple]:
    by = collections.defaultdict(lambda: collections.defaultdict(list))
    for e in entries:
        if not e["name"].startswith(P.MEMBER_PREFIX) or not e["name"].endswith(".mea"):
            raise SystemExit(f"unexpected member {e['name']!r}")
        country, oil, fname = e["name"][len(P.MEMBER_PREFIX):].split("/")
        by[country][oil].append((fname, e))
    if sorted(by) != sorted(P.COUNTRIES):
        raise SystemExit(f"countries {sorted(by)}")
    out = []
    for country in sorted(by):
        oils = sorted(by[country])
        n = len(oils)
        for k in range(P.PER_COUNTRY):
            oil = oils[int(k * (n - 1) / (P.PER_COUNTRY - 1) + 0.5)]
            fname, e = sorted(by[country][oil], key=lambda t: t[0])[0]
            if e["flags"] != P.ZIP_FLAGS or e["method"] != P.ZIP_METHOD:
                raise SystemExit(f"{e['name']}: flags/method {e['flags']:#x}/{e['method']}")
            if e["span"] != 30 + e["name_len"] + e["csize"] + P.DD_LEN:
                raise SystemExit(f"{e['name']}: span {e['span']} is not header+csize+descriptor")
            out.append((country, oil, fname, e["offset"], e["span"], e["csize"], e["usize"], e["crc"]))
    return out


def check_tail(path: Path) -> None:
    tail = path.read_bytes()
    digest = hashlib.sha256(tail).hexdigest()
    if digest != P.CD_TAIL_SHA256:
        raise SystemExit(f"central-directory tail sha256 {digest} != pin")
    selection = derive_selection(parse_cd(tail))
    if selection != [tuple(r) for r in P.SELECTION]:
        raise SystemExit("selection derived from the central directory differs from the pins")
    print(f"tail ok entries={P.ZIP_ENTRIES} selected={len(selection)} span_bytes={P.TOTAL_SPAN_BYTES}")


def check_member(path: Path, index: int) -> None:
    country, oil, fname, _off, span, csize, usize, crc = P.SELECTION[index]
    data = path.read_bytes()
    if len(data) != span:
        raise SystemExit(f"{path.name}: {len(data)} bytes != span {span}")
    try:
        raw = M.read_member_span(data, P.member_name(country, oil, fname), csize, usize, crc)
        header, payload = M.decode_mea(raw, P.HEADER_KEYS, P.EXPECTED_HEADER, P.CHUNKS,
                                       P.SAMPLES_PER_CHUNK, P.timestamp_from_fname(fname))
    except M.MeaError as exc:
        raise SystemExit(f"{path.name}: {exc}") from None
    print(f"member ok {country}/{oil}/{fname} payload={len(payload)} sample_no={header['Sample']}")


def main() -> None:
    mode = sys.argv[1]
    if mode == "meta":
        check_meta(Path(sys.argv[2]))
    elif mode == "tail":
        check_tail(Path(sys.argv[2]))
    elif mode == "member":
        check_member(Path(sys.argv[2]), int(sys.argv[3]))
    elif mode == "list":
        for i, row in enumerate(P.SELECTION):
            print(i, row[3], row[4], P.span_filename(*row[:3]))
    else:
        raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
