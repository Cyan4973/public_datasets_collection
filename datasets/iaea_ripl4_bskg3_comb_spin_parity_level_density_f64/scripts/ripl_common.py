"""Shared constants and the strict fixed-width parser for RIPL-4 bskg3-comb zXXX.tab files.

Data line format (bskg3-comb-tab.readme): (f7.2,f7.3,1x,1p,53e9.2)
  cols  0..6   U [MeV]
  cols  7..13  T [MeV]
  col  14      blank (1x)
  cols 15..491 53 fields of e9.2: NCUMUL, RHOOBS, RHOTOT, RHO(J=00..49)
Only the 50 RHO(J) fields are emitted. All 53 fields must parse; any field that
is not ' d.ddE+dd' / ' d.ddE-dd' (overflow '*********', exponent without 'E',
NaN, negative, unnormalised mantissa) aborts the parse.
"""
from __future__ import annotations

import re
from array import array
from pathlib import Path

DATASET_ID = "iaea_ripl4_bskg3_comb_spin_parity_level_density_f64"
SERIES_ID = "bskg3_comb_rho_u_j_pi_f64"
COMMIT = "ef97ec77008f2728da708221abfacf4ad01ef08a"
RAW_BASE = f"https://raw.githubusercontent.com/IAEA-NDS/RIPL-4/{COMMIT}"
TAB_DIR = "densities/total/bskg3-comb"

N_SPINS = 50
N_ENERGIES = 60
N_FIELDS = 53
N_AUX_FIELDS = 3  # NCUMUL, RHOOBS, RHOTOT (dropped)
DATA_LINE_LEN = 15 + 9 * N_FIELDS  # 492
VALUES_PER_NUCLEUS = 2 * N_ENERGIES * N_SPINS  # 6000

EXPECTED_FILES = 103
EXPECTED_NUCLEI = 7677
EXPECTED_VALUES = EXPECTED_NUCLEI * VALUES_PER_NUCLEUS  # 46,062,000
EXPECTED_BYTES = EXPECTED_VALUES * 8  # 368,496,000
F32_MAX = 3.4028234663852886e38

ENERGY_GRID = (
    [0.25 * k for k in range(1, 21)]          # 0.25 .. 5.00 step 0.25
    + [5.0 + 0.5 * k for k in range(1, 11)]   # 5.5 .. 10.0 step 0.5
    + [10.0 + k for k in range(1, 11)]        # 11 .. 20 step 1
    + [22.5, 25.0, 30.0]
    + [40.0 + 10.0 * k for k in range(17)]    # 40 .. 200 step 10
)
assert len(ENERGY_GRID) == N_ENERGIES and ENERGY_GRID[-1] == 200.0

_HEAD = " U[MeV]  T[MeV]  NCUMUL   RHOOBS   RHOTOT"
# Even-A nuclei: integer spins J=0..49; odd-A nuclei: half-integer spins J=1/2..99/2
# (the odd-A header carries one extra blank before the first label, as in the source).
HEADER_EVEN_A = _HEAD + "".join(f"     J={j:02d}" for j in range(N_SPINS))
HEADER_ODD_A = _HEAD + " " + "".join(f"   J={2 * j + 1:02d}/2" for j in range(N_SPINS))
BANNER_RE = re.compile(
    r"^ {20}\*  Z=\s*(\d+) A=\s*(\d+): (Positive|Negative)-Parity Spin-dependent Level Density \[MeV-1\] for .*\*\s*$"
)
STAR_RE = re.compile(r"^ {20}\*+\s*$")
# A 1p e9.2 field: blank, normalised mantissa 1.00..9.99 (or exact 0.00E+00), 'E', 2-digit exponent.
FIELD = r" (?:[1-9]\.\d\dE[+-]\d\d|0\.00E\+00)"
BODY_RE = re.compile(rf"(?:{FIELD}){{{N_FIELDS}}}")
U_RE = re.compile(r" *\d+\.\d\d")
T_RE = re.compile(r" *\d+\.\d{3}")


class ParseError(ValueError):
    pass


def load_files(recipe_dir: Path) -> list[dict]:
    rows = []
    for line in (recipe_dir / "scripts" / "files.tsv").read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        name, size, blob, sha = line.split("\t")
        rows.append({"name": name, "size": int(size), "git_blob_sha1": blob,
                     "sha256": None if sha == "-" else sha, "z": int(name[1:4])})
    if len(rows) != EXPECTED_FILES or [r["z"] for r in rows] != list(range(8, 111)):
        raise SystemExit("files.tsv must list z008.tab .. z110.tab")
    return rows


def parse_tab(data: bytes, z_expected: int) -> tuple[array, list[int], dict]:
    """Return (values in file order [nucleus][parity +,-][energy][J], mass numbers, stats)."""
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ParseError(f"non-ASCII byte: {exc}") from None
    if "\r" in text or "\t" in text:
        raise ParseError("unexpected CR or TAB")
    out = array("d")
    masses: list[int] = []
    stars = 0
    state = "banner"  # banner -> header -> data(60) -> banner ...
    parity = None
    rows = 0
    cur_a = None
    closed = False  # banner box closed by its trailing star line
    for lineno, line in enumerate(text.split("\n"), 1):
        if state == "data":
            if len(line) != DATA_LINE_LEN:
                raise ParseError(f"line {lineno}: data line length {len(line)} != {DATA_LINE_LEN}")
            if not (U_RE.fullmatch(line[0:7]) and T_RE.fullmatch(line[7:14]) and line[14] == " "):
                raise ParseError(f"line {lineno}: bad U/T prefix {line[:15]!r}")
            u = float(line[0:7])
            float(line[7:14])
            if u != ENERGY_GRID[rows]:
                raise ParseError(f"line {lineno}: U={u} != grid[{rows}]={ENERGY_GRID[rows]}")
            body = line[15:]
            if not BODY_RE.fullmatch(body):
                bad = [body[i:i + 9] for i in range(0, len(body), 9)
                       if not re.fullmatch(FIELD, body[i:i + 9])]
                raise ParseError(f"line {lineno}: unparseable field(s) {bad[:3]!r}")
            for k in range(N_AUX_FIELDS, N_FIELDS):
                out.append(float(body[9 * k:9 * k + 9]))
            rows += 1
            if rows == N_ENERGIES:
                state = "banner"
            continue
        if state == "header":
            if STAR_RE.match(line) and not closed:
                stars += 1
                closed = True
                continue
            if not closed or line != (HEADER_ODD_A if cur_a % 2 else HEADER_EVEN_A):
                raise ParseError(f"line {lineno}: header mismatch {line[:60]!r}")
            state = "data"
            rows = 0
            continue
        # state == banner: allow star lines and blank lines between blocks
        if STAR_RE.match(line):
            stars += 1
            continue
        if line.strip() == "":
            continue
        m = BANNER_RE.match(line)
        if not m:
            raise ParseError(f"line {lineno}: unexpected line {line[:60]!r}")
        z, a, par = int(m.group(1)), int(m.group(2)), m.group(3)
        if z != z_expected:
            raise ParseError(f"line {lineno}: Z={z} in file for Z={z_expected}")
        if par == "Positive":
            if parity == "Positive":
                raise ParseError(f"line {lineno}: two positive-parity blocks in a row")
            if masses and a <= masses[-1]:
                raise ParseError(f"line {lineno}: A={a} not increasing after {masses[-1]}")
            cur_a = a
            masses.append(a)
        else:
            if parity != "Positive" or a != cur_a:
                raise ParseError(f"line {lineno}: negative-parity block for A={a} without matching positive block")
        parity = par
        state = "header"
        closed = False
    if state != "banner" or parity != "Negative":
        raise ParseError("file ends inside a block or after a positive-parity block")
    if stars != 4 * len(masses):
        raise ParseError(f"{stars} star lines for {len(masses)} nuclei (expected 4 per nucleus)")
    if len(out) != VALUES_PER_NUCLEUS * len(masses) or not masses:
        raise ParseError("value count mismatch")
    stats = summarize(out)
    stats["n_nuclei"] = len(masses)
    return out, masses, stats


def summarize(vals) -> dict:
    zeros = 0
    above = 0
    neg = 0
    mn = float("inf")
    mx = float("-inf")
    mnz = float("inf")
    for v in vals:
        if v == 0.0:
            zeros += 1
        else:
            if v < mnz:
                mnz = v
        if v > F32_MAX:
            above += 1
        if v < 0.0:
            neg += 1
        if v < mn:
            mn = v
        if v > mx:
            mx = v
    return {"zero_count": zeros, "above_f32_max_count": above, "negative_count": neg,
            "min": mn, "max": mx, "min_nonzero": mnz}
