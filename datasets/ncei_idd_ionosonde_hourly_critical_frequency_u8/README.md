# NOAA NCEI Ionospheric Digital Database: hourly ionosonde frequency characteristics (UInt8)

Hourly ionospheric characteristics read by hand from analog vertical-incidence
ionograms at worldwide ionosonde stations, 1957-1990. They are archived by
NOAA NCEI (formerly NGDC, World Data Center A) as IIWG-format station-year
ASCII files. The source stores every characteristic natively as a 3-digit
integer. This recipe keeps the five characteristics whose unit is
**0.1 MHz**, so the integer code fits uint8 directly:

| series | URSI code | quantity |
|---|---|---|
| `fof2_0p1mhz_u8` (core) | 00 | foF2, F2-layer o-mode critical frequency |
| `foes_0p1mhz_u8` | 30 | foEs, top o-mode frequency of sporadic E |
| `fbes_0p1mhz_u8` | 32 | fbEs, sporadic-E blanketing frequency |
| `fmin_0p1mhz_u8` | 42 | fmin, lowest o-mode echo frequency |
| `fxi_0p1mhz_u8` | 51 | fxI, top frequency of spread-F traces |

One sample is one characteristic over one station-year: the hours that carry
a numeric value, in time order. Each primary sample has an aligned auxiliary
`*_hour_of_year_u16` series that gives (day_of_year-1)*24+hour for every kept
value. Characteristics in other units are never emitted and never mixed in:
M3000F2, foF1, foE and foE2 (0.01 MHz), the heights h'F, h'F2, h'E, h'Es and
hpF2 (km), and 'Types Es' (letters). Rarer 0.1 MHz characteristics (fzF2,
fmI) are also left out.

## Source and selection

- Listings: `https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/Ionospheric%20Digital%20Database/data/<YEAR>/`
  for 1957-1990 list 2,811 `.iwg` files (1.345 GB). The old
  `www.ngdc.noaa.gov/stp/...` path redirects there. The path contains a
  percent-encoded space.
- `discover.sh` pins every file into `sources.tsv`: exact size (from a
  512-byte range GET's Content-Range), Last-Modified, header station code and
  name, scaling type, and first data month. It then marks each file `use`:
  - **2,796 files are used** (1,341,252,799 bytes, all `MANUAL` scaling).
  - 11 files are excluded because their header says `Automatic` scaling,
    a different generation process (a few 1989-1990 station-years).
  - 4 misfiled copies are excluded. Each sits under the wrong year directory
    and has the same first data month and byte size as its twin: `54k60`
    and `54k61` match `54k59` (1959), `24r79` matches `24r78`, and `01285`
    matches `01283`.
  - One used file has a truncated source tail: `1989/35289.iwg` (Irkutsk,
    344,110 bytes as served, matching its listing size) ends partway through
    the June 1989 block, in its time stream. The first full download caught
    this, because the validator requires every file to end exactly at a block
    boundary. The file is pinned in `TRUNCATED_TAIL` (scripts/iwg.py) and
    `TRUNC_TAIL` (scripts/verify_samples.py). Only that named final month may
    run past EOF; it is dropped and January-May are kept. Any other
    truncation, or a missing pinned truncation, still fails validation,
    build and verify.
- Rights: the NCEI ISO 19115-2 records `gov.noaa.ngdc.stp.ionosonde:G01257`
  (Ionospheric Digital Database) and `G00004` (Worldwide Hourly Values of
  Ionospheric Characteristics) both state "Use Constraints: None" and "Access
  Constraints: No Constraints". `download.sh` re-checks this on every run.
  The data are distributed by a U.S. Government agency, on the same basis as
  the accepted `noaa_rstn_sagamore_hill_srs_spectra_u8`.
- Format reference: the NGDC IDD CD manual, chapter 5 (`CD_IDD.TXT` inside
  `documentation/Ionospheric_Digital_Database_Software.zip` →
  `DOCUMNTS/IDD_DOC.EXE`, a PKLITE self-extractor that Python `zipfile`
  opens). Also `documentation/IIWG_Formats_July1989.pdf` (a scan).

## IIWG decode (scripts/iwg.py)

Each monthly block contains, in order:

1. The station header (A30 name, A5 code, I4 meridian, F5.1 lat, F5.1 lon,
   A10 scaling, A10 editing, A30 system), repeated for every month.
2. `30I4` lines: year, month, M days, P parameters, total N, and the
   per-day counts.
3. `12A10` parameter names, `12A10` units, and `60A2` URSI codes.
4. `20(3I2)` sample times: N labels in one stream across the days.
5. For each parameter: N cells of `24(I3,2A1)` in one stream, then 6
   statistics lines (median, count, quartiles, deciles), which are skipped.

The parser requires each block to start with the station header and the file
to end exactly at a block boundary.

- Only regular hourly months are used: M equals the number of calendar days,
  every day has 24 samples, and the time labels are `HH0000`. In the probe
  files every month qualified.
- The characteristic list changes from month to month. A characteristic is
  selected only when its URSI code, name and unit (`0.1 MHz`) all agree.
- Each cell is `DDDqd`: an I3 value, a URSI qualifying letter and a URSI
  descriptive letter. A cell is read as a value only when the I3 field is a
  right-justified integer (`  5`, ` 45`, `123`) and the qualifier column is
  not a digit. Outcomes:
  - Blank value fields count as missing. This includes descriptive-letter-only
    replacement cells such as `    A`.
  - Non-integer value fields are *malformed* and count as missing. Examples:
    `-99` at Huancayo, letters, stray text.
  - Digits that are left-justified in the field, or that spill into the
    qualifier column, are *misaligned*. They are never read as a value: the
    old decoder would have read ` 230 ` as 23. They count as missing.
- **Bad-layout blocks.** If misaligned and malformed cells together make up
  ≥ 5% of a (characteristic, month) block's non-blank value fields, the block
  is not laid out as I3,2A1 and is dropped whole (`blocks_bad_layout` in
  build_stats). This drops 308 blocks:
  - 303 blocks: every primary block of Miedzeszyn 1976-1985 (15276-15285.iwg), where every cell is
    shifted one column right and the qualifier sits in front of the value;
  - 3 fbEs blocks at Juliusruh (1985-09, 1986-09, 1987-08), with mixed
    left-justified cells such as `26  0`;
  - La Reunion 1981-10 foF2 (22j81.iwg), whose value stream contains
    station-header text;
  - one Winnipeg 1973-01 foEs block with letter-only value fields.
- **Non-0.1-MHz blocks.** If ≥ 5% of a block's valid values exceed 255, the
  block is not in 0.1 MHz frequency units and is dropped whole
  (`blocks_not_0p1mhz`). This drops 162 blocks:
  - 157 are fxI at Kerguelen (24r) 1965-69, Ouagadougou (012) 1966-69 and Terre Adelie
    (56o) 1964-69. Those columns hold spread-F type codes (`200C`, `202F`,
    `300C`, `400C`, ` 20L`), not frequencies, and even their ≤255 cells are
    codes. Before this rule, 11 such fxI station-years were 84-99% code
    values.
  - The other 5: foF2 Resolute 1967-05/06 and Godhavn 1972-02, fbEs Puerto Rico
    1958-08 and foEs Hobart 1957-09.
- Remaining isolated values above 255 (547 in total) are dropped one by one
  and listed in `build_stats.json`, never wrapped or clipped. Most are
  G-condition substitutions qualified `EG` (for example foF2 `380EG`,
  `450EG`, apparently foF1 written in 0.01 MHz).
- Qualifier letters (E less-than, D greater-than, U uncertain, ...) and
  descriptive letters are discarded. The value keeps its number.
- Station key: the 3-character URSI prefix of the file name. Header codes
  are not unique: CX452 is both Chita and Chimbote, and AIJ6N is both
  Arctica NP-07 and Argentine Islands.
- Samples with fewer than 1,000 values are dropped and listed (367). This
  mostly affects foEs, fbEs and fxI at stations with sparse sporadic-E or
  spread-F data.
- Degenerate samples are dropped and listed (22, all fmin). A sample is
  degenerate when it has fewer than 5 distinct values, or one value covers
  more than 90% of it. These are station-years where fmin sits at the
  sounder's lower frequency limit almost every hour (e.g. Mundaring 1965: 99.7%
  at 1.6 MHz).

`verify.sh` (`scripts/verify_samples.py`) re-decodes every file with an
independent cursor-based reader and re-applies the same rules. It then:

- re-applies the cell, block, floor and degeneracy rules and reproduces
  the drop counts: 547 values, 162 + 308 blocks and 22 degenerate samples;
- compares every sample byte for byte;
- checks the index fields and manifest totals;
- checks that the hour indices are strictly increasing and at most 8783;
- independently re-checks every emitted uint8 sample: at least 1,000 values,
  at least 5 distinct values, and no value covering more than 90%.

## Realized scope (build of 2026-11-30)

| series | samples | values = bytes | median values/sample | max mode share |
|---|---|---|---|---|
| `fof2_0p1mhz_u8` | 2,720 | 18,013,434 | 7,266 | 0.206 |
| `foes_0p1mhz_u8` | 1,875 | 11,514,103 | 6,481 | 0.667 |
| `fbes_0p1mhz_u8` | 1,300 | 7,593,297 | 6,395 | 0.728 |
| `fmin_0p1mhz_u8` | 1,917 | 13,882,074 | 8,014 | 0.895 |
| `fxi_0p1mhz_u8` | 954 | 5,988,718 | 7,072 | 0.207 |
| **primary total** | **8,766** | **56,991,626** | 7,252.5 | |

The auxiliary uint16 hour-of-year series total 113,983,252 bytes. The data
come from 2,796 files, 160 station prefixes and 30,953 monthly blocks, all
regular hourly; no duplicate or irregular months occurred.

zlsim breadth gate: verdict `OK`.
- foEs, fbEs and fxI are not redundant (nearest distances 0.051-0.057).
- foF2 is flagged redundant, just under the threshold: distance 0.049
  against downstream `midi_note_velocity_u8`, loss 0.003.
- fmin is flagged redundant: distance 0.048 against
  `pfam_seed_alignment_symbols_u8`, loss 0.0.

## Running

```
bash staging/ncei_idd_ionosonde_hourly_critical_frequency_u8/download.sh   # ~1.34 GB, JOBS=4 parallel, resumable
bash staging/ncei_idd_ionosonde_hourly_critical_frequency_u8/build.sh
bash staging/ncei_idd_ionosonde_hourly_critical_frequency_u8/verify.sh
```

`download.sh` writes `logs/<id>/sha256sums.txt`. The 2,796 values from the
2026-11-30 download are pinned in the `sources.tsv` sha256 column, and
download, build and verify enforce them.
`bash discover.sh [out.tsv]` regenerates the inventory from metadata only.
