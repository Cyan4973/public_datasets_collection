#!/usr/bin/env python3
"""Streaming Compact RINEX 3.0 (Hatanaka) decoder for one observable.

Pure standard library. Reads a gzip-compressed CRINEX 3.0 observation file
(``*_01D_30S_MO.crx.gz``) and returns the exact integer values (RINEX F14.3
value x 1000) of one observable (default GPS ``D1C``) per satellite, in
epoch order. Nothing is written to disk: gzip -> CRINEX lines -> integers.

The decoding rules follow RNXCMP 4.2.0 ``crx2rnx.c`` (Y. Hatanaka, GSI):

* lines that start with ``&`` where an epoch line is expected are CRINEX 3
  escape lines and are skipped;
* an epoch line that starts with ``>`` is a full (re-initialised) epoch line;
  it resets the epoch text and every satellite arc. If its event flag is not
  0/1 it is a special event: the event line and its N following records are
  passed through (skipped here) until the next initialised data epoch;
* any other epoch line is a text diff against the previous epoch line:
  ``' '`` keeps the old character, ``'&'`` writes a space, anything else
  replaces it, and extra characters are appended; the repaired line is then
  right-trimmed of blanks (CHOP_BLANK);
* the epoch line is followed by one receiver-clock line (ignored here) and by
  one data line per listed satellite. A data line holds ``ntype`` fields,
  separated by single spaces, followed by the LLI/SSI flag diff text (ignored).
  A short line means that the missing trailing fields are blank;
* a field ``k&v`` starts a new arc of difference order ``k`` with value
  ``v``; a non-blank integer field is the next difference: with
  ``order = min(previous order + 1, k)`` set ``u[order] = field`` and integrate
  ``u[j-1] = u[j] + previous u[j-1]`` down to ``u[0]``, the restored value; a
  blank field means "no observation" and ends the arc;
* a satellite that was not listed in the previous epoch is new: each of its
  non-blank fields must start an arc (``k&v``); a difference field without a
  live arc is a decoding error, exactly as in crx2rnx (errors 11 and 12).
"""
from __future__ import annotations

import gzip
import io
import re
import zlib

CRINEX_LABEL = "CRINEX VERS   / TYPE"
MAX_DIFF_ORDER = 5
_LEADING_INT = re.compile(r"\s*([+-]?\d+)")


class CrxError(ValueError):
    """Structural CRINEX problem: the station-day cannot be decoded."""


def _atoi(text: str) -> int:
    m = _LEADING_INT.match(text)
    return int(m.group(1)) if m else 0


def _chomp(line: str) -> str:
    if line.endswith("\n"):
        line = line[:-1]
    if line.endswith("\r"):
        line = line[:-1]
    return line


def parse_header(lines) -> dict:
    """Consume the CRINEX + RINEX header from an iterator of raw lines."""
    try:
        first = _chomp(next(lines))
        second = _chomp(next(lines))
        third = _chomp(next(lines))
    except StopIteration:
        raise CrxError("truncated header") from None
    if first[60:80] != CRINEX_LABEL or first[0:3] != "3.0":
        raise CrxError(f"not a CRINEX 3.0 file: {first!r}")
    if "CRINEX PROG / DATE" not in second[60:]:
        raise CrxError(f"missing CRINEX PROG / DATE: {second!r}")
    if third[60:80] != "RINEX VERSION / TYPE" or third[5] not in "34" or third[20] != "O":
        raise CrxError(f"not a RINEX 3/4 observation header: {third!r}")
    hdr = {
        "crinex_version": first[0:20].strip(),
        "crinex_prog": second[0:20].strip(),
        "rinex_version": third[0:9].strip(),
        "marker_name": "",
        "receiver_type": "",
        "receiver_version": "",
        "interval": None,
        "obs_types": {},
        "first_obs": "",
    }
    obs_types: dict[str, list[str]] = {}
    declared: dict[str, int] = {}
    cur = None
    for raw in lines:
        line = _chomp(raw)
        label = line[60:].strip()
        if label == "SYS / # / OBS TYPES":
            if line[0] != " ":
                cur = line[0]
                declared[cur] = int(line[3:6])
                obs_types[cur] = []
            if cur is None:
                raise CrxError("OBS TYPES continuation without system")
            obs_types[cur].extend(line[7:58].split())
        elif label == "MARKER NAME":
            hdr["marker_name"] = line[0:60].strip()
        elif label == "REC # / TYPE / VERS":
            hdr["receiver_type"] = line[20:40].strip()
            hdr["receiver_version"] = line[40:60].strip()
        elif label == "INTERVAL":
            try:
                hdr["interval"] = float(line[0:10])
            except ValueError:
                hdr["interval"] = None
        elif label == "TIME OF FIRST OBS":
            hdr["first_obs"] = " ".join(line[0:43].split())
        elif label == "END OF HEADER":
            break
    else:
        raise CrxError("END OF HEADER not found")
    for sys_char, n in declared.items():
        if len(obs_types[sys_char]) != n:
            raise CrxError(f"system {sys_char}: declared {n} obs types, found {len(obs_types[sys_char])}")
    hdr["obs_types"] = obs_types
    return hdr


def _repair(old: str, diff: str) -> str:
    """crx2rnx repair(): apply a CRINEX text diff to the previous text."""
    n = min(len(old), len(diff))
    out = []
    for i in range(n):
        c = diff[i]
        if c == " ":
            out.append(old[i])
        elif c == "&":
            out.append(" ")
        else:
            out.append(c)
    if len(diff) > len(old):
        out.append(diff[len(old):].replace("&", " "))
    else:
        out.append(old[n:])
    return "".join(out)


def _epoch_seconds(line: str) -> tuple[str, float]:
    """Return ('YYYY-MM-DD', seconds of day) from a repaired RINEX 3 epoch line."""
    try:
        year = int(line[2:6])
        month = int(line[7:9])
        day = int(line[10:12])
        hour = int(line[13:15])
        minute = int(line[16:18])
        sec = float(line[18:29])
    except ValueError:
        raise CrxError(f"bad epoch time: {line[:35]!r}") from None
    return f"{year:04d}-{month:02d}-{day:02d}", hour * 3600 + minute * 60 + sec


def decode_observable(path, sys_char: str = "G", obs_code: str = "D1C", day: str | None = None,
                      grid_s: int = 30, allow_truncated: bool = False) -> dict:
    """Decode one observable for every satellite of one system.

    Returns a dict with ``header``, ``series`` (sat id -> list of
    (epoch second of day, integer value)) and ``stats``. Only data epochs
    (flag 0 or 1) on the ``grid_s`` grid of the nominal ``day`` (YYYY-MM-DD,
    default: date of the first data epoch) are emitted; epochs that are not
    strictly later than the last emitted epoch are dropped (and counted).
    Every epoch is decoded regardless, so the Hatanaka state stays exact.
    """
    if isinstance(path, (bytes, bytearray)):
        fb = gzip.GzipFile(fileobj=io.BytesIO(path))
    else:
        fb = gzip.open(path, "rb")
    with fb:
        text = io.TextIOWrapper(fb, encoding="latin-1", newline="\n")
        lines = iter(text)
        hdr = parse_header(lines)
        if sys_char not in hdr["obs_types"]:
            raise CrxError(f"system {sys_char} not declared")
        types = hdr["obs_types"][sys_char]
        if obs_code not in types:
            raise CrxError(f"{sys_char} {obs_code} not declared")
        idx = types.index(obs_code)
        ntypes = {k: len(v) for k, v in hdr["obs_types"].items()}
        stats = {
            "epoch_lines": 0, "epoch_inits": 0, "events": 0, "event_records": 0,
            "escape_lines": 0, "data_epochs": 0, "emitted_epochs": 0,
            "off_grid_epochs": 0, "off_day_epochs": 0, "non_monotonic_epochs": 0,
            "flag1_epochs": 0, "arc_inits": 0, "blank_fields": 0, "values": 0,
            "truncated": False,
        }
        series: dict[str, list[tuple[int, int]]] = {}
        last_emitted = -1.0
        line = ""
        state: dict[str, tuple | None] = {}
        prefix_len = idx + 1

        def next_line():
            try:
                return _chomp(next(lines))
            except StopIteration:
                return None

        try:
            while True:
                dline = next_line()
                if dline is None:
                    break
                while dline.startswith("&"):
                    stats["escape_lines"] += 1
                    dline = next_line()
                    if dline is None:
                        break
                if dline is None:
                    break
                if dline.startswith(">"):
                    flag = dline[31] if len(dline) > 31 else ""
                    while flag not in ("0", "1"):
                        # special event (flags 2..6): event line + N records
                        stats["events"] += 1
                        ev = dline.rstrip(" ")
                        if len(ev) > 29:
                            nrec = _atoi(dline[32:])
                            for _ in range(nrec):
                                rec = next_line()
                                if rec is None:
                                    raise CrxError("EOF inside event records")
                                stats["event_records"] += 1
                                if rec[60:79] == "SYS / # / OBS TYPES":
                                    raise CrxError("OBS TYPES redefined inside an event")
                        dline = next_line()
                        while dline is not None and dline.startswith("&"):
                            stats["escape_lines"] += 1
                            dline = next_line()
                        if dline is None:
                            break
                        if not dline.startswith(">") or len(dline) < 29 or len(dline) < 32 or not dline[31].isdigit():
                            raise CrxError(f"epoch after event is not initialised: {dline[:40]!r}")
                        flag = dline[31]
                    if dline is None:
                        break
                    line = ""
                    state = {}
                    stats["epoch_inits"] += 1
                elif dline.startswith("\x1a"):
                    break
                stats["epoch_lines"] += 1
                line = _repair(line, dline)
                if (not line.startswith(">") or len(line) < 32 or line[29] != " "
                        or line[30] != " " or not line[31].isdigit()):
                    raise CrxError(f"corrupt epoch line: {line[:40]!r}")
                line = line.rstrip(" ")
                flag = line[31]
                nsat = _atoi(line[32:35])
                satlst = line[41:41 + 3 * nsat]
                if len(satlst) != 3 * nsat:
                    raise CrxError(f"satellite list shorter than nsat={nsat}: {line[:60]!r}")
                clock = next_line()
                if clock is None:
                    raise CrxError("EOF before clock line")
                date, sod = _epoch_seconds(line)
                if day is None:
                    day = date
                isec = int(round(sod))
                emit = True
                stats["data_epochs"] += 1
                if flag == "1":
                    stats["flag1_epochs"] += 1
                if date != day:
                    stats["off_day_epochs"] += 1
                    emit = False
                elif abs(sod - isec) > 1e-3 or isec % grid_s != 0:
                    stats["off_grid_epochs"] += 1
                    emit = False
                elif isec <= last_emitted:
                    stats["non_monotonic_epochs"] += 1
                    emit = False
                new_state: dict[str, tuple | None] = {}
                for i in range(nsat):
                    sline = next_line()
                    if sline is None:
                        raise CrxError("EOF inside satellite records")
                    sat = satlst[3 * i:3 * i + 3]
                    s0 = sat[0]
                    if s0 not in ntypes:
                        raise CrxError(f"satellite {sat!r} of undeclared system")
                    if s0 != sys_char:
                        continue
                    parts = sline.split(" ", prefix_len)
                    field = parts[idx] if len(parts) > idx else ""
                    if field == "":
                        new_state[sat] = None
                        stats["blank_fields"] += 1
                        continue
                    if len(field) > 1 and field[1] == "&":
                        k = _atoi(field[0])
                        if k > MAX_DIFF_ORDER:
                            raise CrxError(f"difference order {k} > {MAX_DIFF_ORDER}")
                        u = (int(field[2:]),)
                        st = (0, k, u)
                        stats["arc_inits"] += 1
                    else:
                        if sat not in state:
                            raise CrxError(f"new satellite {sat} without arc initialisation")
                        prev = state[sat]
                        if prev is None:
                            raise CrxError(f"{sat} {obs_code}: data sequence restarted without initialisation")
                        porder, k, pu = prev
                        order = porder + 1 if porder < k else porder
                        u = [0] * (order + 1)
                        u[order] = int(field)
                        for j in range(order, 0, -1):
                            u[j - 1] = u[j] + pu[j - 1]
                        u = tuple(u)
                        st = (order, k, u)
                    new_state[sat] = st
                    if emit:
                        series.setdefault(sat, []).append((isec, u[0]))
                        stats["values"] += 1
                state = new_state
                if emit:
                    last_emitted = isec
                    stats["emitted_epochs"] += 1
        except (EOFError, OSError, zlib.error) as exc:  # truncated gzip stream
            if not allow_truncated:
                raise CrxError(f"gzip stream error: {exc}") from None
            stats["truncated"] = True
        except CrxError:
            if not allow_truncated:
                raise
            stats["truncated"] = True
    return {"header": hdr, "series": series, "stats": stats, "obs_index": idx, "day": day}


def sat_sort_key(sat: str) -> tuple[str, int]:
    return (sat[0], int(sat[1:3]))


def flatten(series: dict) -> tuple[list[int], list[tuple[str, int, int]]]:
    """Satellite-major (PRN order) then time order; returns values and segments."""
    values: list[int] = []
    segments: list[tuple[str, int, int]] = []
    for sat in sorted(series, key=sat_sort_key):
        seq = series[sat]
        segments.append((sat, len(values), len(seq)))
        values.extend(v for _, v in seq)
    return values, segments


# ---------------------------------------------------------------------------
# Self-test (synthetic inputs only)
# ---------------------------------------------------------------------------

def _hl(text: str, label: str) -> str:
    return f"{text:<60}{label}"


_G_TYPES = "C1C L1C D1W S1C C2W L2W D2W S2W C5Q L5Q D5Q S5Q C1L D1C".split()


def _gline(c1c: str, d1w: str, d1c: str, flags: str = "") -> str:
    fields = [c1c, "", d1w] + [""] * 10 + [d1c]
    line = " ".join(fields)
    return line + (" " + flags if flags else "")


def _synthetic_header(g_types=_G_TYPES) -> list[str]:
    g_first = "".join(f" {t}" for t in g_types[:13])
    g_rest = "".join(f" {t}" for t in g_types[13:])
    lines = [
        _hl("3.0                 COMPACT RINEX FORMAT", "CRINEX VERS   / TYPE"),
        _hl("RNX2CRX ver.4.1.0                       01-Jan-25 00:00", "CRINEX PROG / DATE"),
        _hl("     3.04           OBSERVATION DATA    M", "RINEX VERSION / TYPE"),
        _hl("SYNTH", "MARKER NAME"),
        _hl("1                   SEPT POLARX5        5.5.0", "REC # / TYPE / VERS"),
        _hl(f"G  {len(g_types):3d}{g_first}", "SYS / # / OBS TYPES"),
    ]
    if g_rest:
        lines.append(_hl(f"      {g_rest}", "SYS / # / OBS TYPES"))
    lines += [
        _hl("E    4 C1C L1C D1C S1C", "SYS / # / OBS TYPES"),
        _hl("R    2 C1C D1C", "SYS / # / OBS TYPES"),
        _hl("    30.000", "INTERVAL"),
        _hl("", "END OF HEADER"),
    ]
    return lines


def _handcrafted_crx() -> tuple[str, dict]:
    """Hand-written CRINEX 3 text; expected values were computed by hand
    (and cross-checked against RNXCMP 4.2.0 crx2rnx during authoring)."""
    NEW = "&" * 28  # full-length LLI/SSI diff for satellites new in the epoch (as rnx2crx writes)
    L = _synthetic_header()
    # E1 00:00:00 init, G05 G10 E11
    L += ["> 2025 05 30 00 00  0.0000000  0  3      G05G10E11", "",
          _gline("3&24509863546", "3&777777", "3&-2605927", "  1" + "&" * 25),
          _gline("", "", "3&3040666", NEW),
          "3&1 3&2 3&3 3&4 " + "&" * 8]
    # E2 00:00:30 diff (only the seconds' tens digit changes)
    L += [" " * 19 + "3", "",
          _gline("", "", "-9059"), _gline("", "", "1636"), "1 1 1 1"]
    # E3 00:01:00: minute 0->1, seconds '3' -> blank via '&'; G10 empty line (all blank)
    L += [" " * 17 + "1 &", "",
          _gline("", "", "523"), "", "1 1 1 1"]
    # E4 00:01:30: G10 leaves, G15 joins (G1[0->5])
    L += [" " * 19 + "3" + " " * 26 + "5", "",
          _gline("", "", "-20"), _gline("", "", "2&-1473151", NEW), "1 1 1 1"]
    # E5 00:02:00: nsat 3->4, list G05G10E11G15 (G10 back, new arc)
    L += [" " * 17 + "2 &" + " " * 14 + "4" + " " * 11 + "0" + "   " + "G15", "",
          _gline("", "", "7"), _gline("", "", "1&3050000", NEW), "1 1 1 1", _gline("", "", "-513")]
    # special event (flag 4, 2 header records), then re-initialised epoch E6 00:02:30
    L += [">" + " " * 30 + "4" + "  2",
          _hl("synthetic event record one", "COMMENT"),
          _hl("synthetic event record two", "COMMENT"),
          "> 2025 05 30 00 02 30.0000000  0  3      G05G10G15", "",
          _gline("", "", "3&-2646000", NEW), _gline("", "", "1&3051000", NEW), _gline("", "", "2&-1474000", NEW)]
    # escape line, then E7 00:03:00; G15 line truncated before D1C (blank)
    L += ["&synthetic escape line",
          " " * 17 + "3 &", "",
          _gline("", "", "-500"), _gline("", "", "10"), "3&1"]
    # E8 00:03:30: G05 re-initialised mid-arc, G15 new arc after the blank
    L += [" " * 19 + "3", "",
          _gline("", "", "3&100"), _gline("", "", "5"), _gline("", "", "2&-1475000")]
    # E9 00:04:00 flag 1, G15 dropped (list tail blanked with '&')
    L += [" " * 17 + "4 &" + " " * 11 + "1" + "  2" + " " * 12 + "&&&", "",
          _gline("", "", "-1"), _gline("", "", "7")]
    # E10 next day 00:00:00 (decoded, not emitted)
    L += [" " * 11 + "1" + " " * 5 + "0" + " " * 13 + "0", "",
          _gline("", "", "2"), _gline("", "", "1")]
    expected = {
        "G05": [(0, -2605927), (30, -2614986), (60, -2623522), (90, -2631555), (120, -2639078),
                (150, -2646000), (180, -2646500), (210, 100), (240, 99)],
        "G10": [(0, 3040666), (30, 3042302), (120, 3050000), (150, 3051000), (180, 3051010),
                (210, 3051015), (240, 3051022)],
        "G15": [(90, -1473151), (120, -1473664), (150, -1474000), (210, -1475000)],
    }
    return "\n".join(L) + "\n", expected


def _encode_random(rng, n_epochs: int) -> tuple[str, dict]:
    """Tiny Hatanaka encoder (rnx2crx-style) for randomized round trips."""
    def text_diff(old: str, new: str) -> str:
        out = []
        for i in range(max(len(old), len(new))):
            o = old[i] if i < len(old) else None
            c = new[i] if i < len(new) else " "
            if o is None:
                out.append("&" if c == " " else c)
            elif o == c:
                out.append(" ")
            else:
                out.append("&" if c == " " else c)
        return "".join(out).rstrip(" ")

    sats_all = [f"G{p:02d}" for p in range(1, 33)] + ["E11", "R07"]
    lines = _synthetic_header()
    nt = {"G": len(_G_TYPES), "E": 4, "R": 2}
    di = _G_TYPES.index("D1C")
    truth = {}
    prev_line = ""
    prev_sats: set = set()
    arcs: dict = {}  # (sat, field) -> (order, k, u)
    walk: dict = {}
    for ep in range(n_epochs):
        sod = 30 * ep
        reinit = ep == 0 or rng.random() < 0.03
        sats = sorted(rng.sample(sats_all, rng.randint(1, 14)), key=lambda s: (s[0] != "G", s))
        if ep > 0 and rng.random() < 0.7:  # mostly keep the previous list
            sats = sorted(prev_sats | set(sats[:1])) if rng.random() < 0.2 else sorted(prev_sats) or sats
        if rng.random() < 0.05 and len(sats) > 1:
            sats = sats[1:]
        hh, rem = divmod(sod, 3600)
        mm, ss = divmod(rem, 60)
        ep_line = f"> 2025 05 30 {hh:02d} {mm:02d}{ss:11.7f}  0{len(sats):3d}      " + "".join(sats)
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
                w = walk.get(key, rng.randint(-4_000_000, 4_000_000))
                w += rng.randint(-30000, 30000)
                walk[key] = w
                blank = rng.random() < 0.06
                if blank:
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
                if sat[0] == "G" and f == di:
                    truth.setdefault(sat, []).append((sod, w))
            if sat not in prev_sats:  # new satellite: full-length flag diff, as rnx2crx writes
                line = " ".join(fields) + " " + "&" * (2 * n)
            elif rng.random() < 0.3:  # flags follow all ntype field separators
                line = " ".join(fields) + " " + rng.choice(["  1", " 4 4", "&&1"])
            else:
                while fields and fields[-1] == "" and rng.random() < 0.5:
                    fields.pop()  # short line: trailing blank fields omitted
                line = " ".join(fields)
            lines.append(line)
        arcs = new_arcs
        prev_sats = set(sats)
        prev_line = ep_line.rstrip(" ")
    return "\n".join(lines) + "\n", truth


def selftest(verbose: bool = True) -> None:
    import random

    text, expected = _handcrafted_crx()
    got = decode_observable(gzip.compress(text.encode("latin-1")), "G", "D1C", day="2025-05-30")
    assert got["obs_index"] == 13, got["obs_index"]
    assert got["series"] == expected, got["series"]
    st = got["stats"]
    assert st["events"] == 1 and st["event_records"] == 2 and st["escape_lines"] == 1, st
    assert st["off_day_epochs"] == 1 and st["flag1_epochs"] == 1 and st["epoch_inits"] == 2, st
    vals, segs = flatten(got["series"])
    assert segs == [("G05", 0, 9), ("G10", 9, 7), ("G15", 16, 4)], segs
    # the D1W column must never be picked up
    d1w = decode_observable(gzip.compress(text.encode("latin-1")), "G", "D1W", day="2025-05-30")
    assert d1w["series"] == {"G05": [(0, 777777)]}, d1w["series"]

    # error paths: difference without initialisation must be fatal
    bad = text.replace(_gline("", "", "2&-1475000"), _gline("", "", "-1000"))
    try:
        decode_observable(gzip.compress(bad.encode("latin-1")), "G", "D1C", day="2025-05-30")
    except CrxError:
        pass
    else:
        raise AssertionError("uninitialised arc after blank was accepted")
    bad = text.replace(_gline("", "", "1&3050000"), _gline("", "", "123"))
    try:
        decode_observable(gzip.compress(bad.encode("latin-1")), "G", "D1C", day="2025-05-30")
    except CrxError:
        pass
    else:
        raise AssertionError("reappearing satellite without re-initialisation was accepted")

    rng = random.Random(20251216)
    for trial in range(40):
        crx, truth = _encode_random(rng, rng.randint(5, 120))
        got = decode_observable(gzip.compress(crx.encode("latin-1")), "G", "D1C", day="2025-05-30")
        assert got["series"] == truth, f"random trial {trial} mismatch"
    if verbose:
        print("crxd1c selftest ok (handcrafted + 40 randomized Hatanaka round trips)")


if __name__ == "__main__":
    selftest()
