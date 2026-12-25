# NOAA NHC ATCF a-deck forecast-aid VMAX (knots), uint8, one storm per sample

Forecast **maximum sustained 1-minute surface wind (VMAX)** in integer knots
from the National Hurricane Center's public **ATCF archive a-decks**
(<https://ftp.nhc.noaa.gov/atcf/archive/>). An a-deck holds, for one storm,
every objective aid's forecast at every synoptic time: dynamical models (GFS,
HWRF, HMON, HAFS, COAMPS-TC, NAVGEM, NAM, GFDL), the GEFS ensemble members,
statistical-dynamical intensity models (SHIPS, Decay-SHIPS, LGEM), CLIPER /
SHIFOR baselines, consensus aids (IVCN, TVCN, HCCA, FSSE, ...), CARQ and the
NHC official forecast OFCL. Each record is one forecast point:
`BASIN, CY, YYYYMMDDHH, TECHNUM, TECH, TAU, LatN/S, LonE/W, VMAX, MSLP, TY, RAD, ...`
(format: <https://ftp.nhc.noaa.gov/atcf/docs/README-dataFormats>).

## Scope

One sample per storm file `a{al,ep}NNYYYY.dat.gz`: every listed Atlantic (AL)
and eastern North Pacific (EP) numbered storm (NN = 01..49) of the seasons
2005..2025. That is 768 files (376 AL, 392 EP), 565,070,251 bytes of gzip,
pinned in `sources.tsv` (size and Last-Modified per file from HEAD on
2026-12-24; `discover.sh` documents and reproduces the resolution).

Not taken: test/internal numbers aal822005, aal862005 and aal502011, invests
(90-99, in `invests/`), b-/e-/f-decks, other basins, and seasons before 2005.

Small storms stay as their own samples (storms are never merged). For example,
aal212005 and aal022006 hold only the BCD5/BCS5 baseline lines (64 and 80
points). Recent storms hold 30k-90k kept points.

Realized build (2026-12-25): 768 samples, 27,146,376 uint8 values
(27,146,376 bytes), median 27,806 values per storm (min 64, max 151,175), 2
samples under 1,000 values. Of the 47,402,399 source lines, 14,921,914 were
excluded aids, 5,333,694 were repeat lines (75 repeats with a different VMAX,
first kept), 160 were out-of-range VMAX lines, and 255 in-range lines of
unreliable aids were dropped (COAL in aal08/09/10 2006). No line was skipped
as short, as a bad DTG or for a non-integer TAU/VMAX. Value histogram: zero
share = mode share = 0.172, 220 distinct values, range 0..250. 494 aid codes
are kept. Five kept points have a blank TECH field in the source (aep102009 x4,
aal292020 x1) and are kept as stored. The 268 values above 185 kt are model
output and are also kept as stored.

## Extraction (build and verify share the rule, verify re-implements it)

1. Gunzip the file in memory. Split on LF, strip a trailing CR, skip blank
   lines. Comma-split and strip whitespace from each field.
2. Skip, and count, every line with fewer than 9 fields, a DTG that is not 10
   digits, or a blank or non-integer TAU or VMAX.
3. Drop the excluded aids (see below).
4. Keep the **first** line of each `(DTG, TECH, TAU)` key. Later lines with
   the same key are dropped: these are the RAD 50/64 wind-radii repeats, which
   carry the same VMAX, and occasional re-issued blocks. TAU is part of the key
   and can be negative (CARQ has TAU −24, −18, −12, −6 and 0). Repeats are not
   always adjacent, so the key set is kept for the whole file. A repeat with a
   different VMAX is counted as a conflict and the first value is kept (the 8
   probe files had 0 conflicts).
5. Append VMAX as one uint8 byte, in **stored file order**: by DTG, then aid
   block, then TAU, exactly as NHC wrote the file. There is no re-sorting,
   because the files are not strictly ordered by aid.
6. VMAX is never clipped. A VMAX < 0 or > 255 cannot be stored in uint8, and
   is physically impossible anyway: the strongest observed TC winds are about
   185 kt. Such a line is skipped like a non-integer VMAX. The skip happens
   before exclusion and dedup, so the line never claims its key. It is counted
   (index `skipped_out_of_range`), and its full text is listed in
   `build_stats.json` and in the build log. A real case: the 2006 aal04 COAL
   record `2006080200, TAU 0, 279 kt, 1013 hPa`, where the next COAL TAU 6
   reads 36 kt. Out-of-range lines are also counted per aid code
   (`out_of_range_by_tech` in `build_stats.json`).
7. Unreliable aid in a storm: when more than 5 % of one aid's structurally
   valid lines in one storm file have VMAX outside 0..255, **all** of that
   aid's lines in that file are dropped, because its in-range values cannot be
   trusted either. They are counted (index `dropped_unreliable_aid_lines`) and
   listed per (file, aid) in `build_stats.json` (`unreliable_aid_storms`) and
   in the build log. Real case: COAL (US Navy COAMPS, Atlantic grid) in 2006
   aal08 has 103 of 160 lines at 371-860 kt (e.g. `2006091112, TAU 0, 860 kt,
   1013 hPa`), so its 57 in-range lines are dropped too. The interpolated COA2
   (3/87) and COAI (1/96) stay under 5 %, so only their out-of-range lines are
   skipped.
8. Global tolerance: more than 0.05 % out-of-range lines over all lines of
   the build is fatal (build and verify). The download check does not judge
   VMAX range at all; it only checks integrity (gzip, basin/number/season of
   the first record, >= 90 % structurally parseable lines). History: the first
   two download runs stopped on the aal04 and aal08 COAL records, because the
   earlier rules made out-of-range VMAX fatal per file at download time.

VMAX = 0 is the stored value for aids that carry no intensity (track-only
aids: BAM*, XTRP, LBAR, TAB*, TCLP, ...). It is kept as stored. The probe zero
share was 18 % overall (11-24 % per storm), which equals the mode share, well
under the 80 % fill-warning threshold. Some aids report on a 5-kt grid (OFCL,
CARQ) and others on a 1-kt grid (models, SHIPS, consensus). Unit and scale are
the same, so both are kept as stored.

`filtered/<id>/build_stats.json` records the skip counts, duplicate and
conflict counts, the excluded points per family with the codes seen, the
inventory of kept aid codes with point counts, the zero share, the mode share
and the full value histogram. Each index row carries per-storm counts
(`source_lines`, `skipped_*`, `dropped_unreliable_aid_lines`, `excluded_points`, `duplicate_lines`,
`duplicate_conflicts`, `kept_aids`, `zero_share`, `mode_value`, `mode_share`,
`min`, `max`, `sha256`).

## Rights hygiene: excluded aid codes

The archive has two rights layers (see "License" below). NWS data are public
domain, and the ATCF notice <https://ftp.nhc.noaa.gov/atcf/NOTICE> states that
ECMWF data and its derivatives in the a-decks are (c) ECMWF under CC BY 4.0.
That notice accompanies only the 2020-2025 final-data postings. The a-decks also
carry tracker output from other centres' models (UKMO, CMC, JMA) and from AI
models, and the archive grants no rights for any of these. One fixed,
conservative list, `EXCLUSION_PATTERNS` in `scripts/atcf.py`, is applied to
every storm of every season. It drops the direct output of ECMWF models
(deterministic, ensemble and AIFS) because the CC BY 4.0 notice does not cover
2005-2019. It also drops UKMO, CMC, JMA and AI-model aids, which carry no
grant at all. Matching is a full match on TECH, so prefixes never
match by accident. Code meanings come from NHC's
<https://ftp.nhc.noaa.gov/atcf/docs/nhc_techlist.dat> (and `.deprecated`).

| family | patterns | examples |
|---|---|---|
| ECMWF deterministic | `EC(M\|MI\|M2\|MO\|OI\|O2)`, `EMX[I2]?`, `EMH[I2]?`, `EHH[I2]`; inferred: `EC(MF\|FI\|F2\|S1\|S5)`, `EMY` | EMX, EMXI, ECMO, EMH; ECMF, ECFI, EMY, ECS1 |
| ECMWF ensemble | `EEMN`, `EMN[I234]`, `EC00`, `ECME`, `EN\d\d`, `EP\d\d`, `EE\d\d` | EE01-EE50, EN01-EN25, EP01-EP25 (members +26..+50) |
| ECMWF AIFS (not in techlist, inferred) | `EAI.` | EAIO, EAII, EAI2 |
| UKMO | `UKM[I2]?`, `UKX[I2]?`, `EGR[RI2]`, `KEG[RI2]`, `UE\d\d`, `UEM[NI2]`, `A9UK`, `P9UK`, `GFDU`, `GFUI`; inferred: `EGGR`, `EGM[NI2]`, `JUK[MI2]` | EGRR, UKX, UE00-UE35 (MOGREPS-G); EGMN, JUKM |
| CMC | `CMC[I2]?`, `CEM[NI2]`, `CC\d\d`, `CP\d\d` | CMC, CEMN, CC00, CP01-CP20 |
| JMA | `JGS[MI2]`; inferred: `JGS[15]`, `JJGS`, `RJTD`, `JEN[SI2]` | JGSM; RJTD, JJGS |
| Google DeepMind / GraphCast (not in techlist, precaution) | `GDM.?`, `GEN[CI2]`, `GRP[HI2]` | GDMN, GENC, GRPH |

Collisions checked: `CCON` (corrected CONU consensus), `GENA` (US consensus),
`UW*` (Univ. of Wisconsin model), `CHC*`/`CTC*`/`COT*` (US Navy COAMPS-TC),
`CHIP`, `CLIP`/`CLP5`, `KBMD`/`KSHP` (NHC parallel runs), `ETA` and the GEFS
`AEMN`/`AP01`/`AC00` are **not** excluded. The self-test enforces this with a
US-aid guard list.

Kept, and under CC BY 4.0 as **ECMWF derivatives**: the NOAA/NHC/CIRA
consensus, statistical and trajectory aids that use ECMWF members or fields.
Per `nhc_techlist.dat` these are:

- the consensus aids TVCN, TVCE, TVCA, TVDG, TVCC (corrected TVCN), TVCX,
  TVCY, TV15, and the other TVC*/RVC* variants with EMXI/EMNI members (TVCB,
  TVCF, TVCG, RVCN, RVCX);
- GFEX (AVNI+EMXI), HCCA and FSSE (FSU superensemble);
- the statistical aids SHPE, DSPE and LGME (SHIPS / Decay-SHIPS / LGEM on
  ECMWF fields);
- the trajectory models TBDE/TBME/TBSE;
- HWFE/HWEI/HWE2 and GFDE/GFEI/GFE2 (HWRF and GFDL run on ECMWF fields);
- conservatively, the forecaster-built consensus RYOC/MYOC (any model
  combination).

Together they hold about 2.71 M of the 27,146,376 kept values
(`kept_aid_points` in `build_stats.json`). They are retained with the ECMWF
attribution given under "License". All other kept values are US Government
public domain.

Open point, for the record: several kept NHC consensus aids also average a
UKMO member (EGRI in TVCN/TVCE/TVCA/TVDG, GUNA and TCON/TCOA/TCOE). They are
kept as NHC computations. The archive says nothing specific about them.

"Inferred" codes are absent from `nhc_techlist.dat` and its `.deprecated`
list. They turned up in the kept-aid inventory of the first full build, and
are excluded as a precaution because their names point to a foreign centre:
ECMF and RJTD are the WMO centre ids of ECMWF and JMA Tokyo; JUKM/JJGS are
JTWC tracker runs of UKMET and JMA GSM; ECF[I2] (2008), EMY (2022-24),
EGGR (2007), EGM[NI2] (2025), ECS1/ECS5 and JGS1/JGS5 (JTWC 2014 intensity
pairs on ECMWF/JMA fields) and JEN[SI2] (JTWC 2014, unknown ensemble) are
unclear and excluded to be safe. Together they hold about 27k unique points.
Undocumented codes that look US were kept: JAVN/JNGP/JNVG (JTWC trackers of
GFS/NOGAPS/NAVGEM), NEMN/NC00/NP01 and NG01-20 (US Navy ensemble),
FEMN/FC00/FP01-20, CMES/CMSD (JTWC intensity consensus), AFUM (a USAF
model run, 41 points), HUNT, PEST, RECR, NWOC, CONW and CONJ.

Full build, unique points dropped by the exclusion: ECMWF ensemble 6,854,361,
UKMO 4,881,433, CMC 1,379,175, ECMWF deterministic 397,790, Google DeepMind /
GraphCast 48,008, JMA 39,613, AIFS 7,153 (13,607,533 unique points; with
their repeat lines, 14,921,914 source lines). Recent storms lose about 45 % of
their points, mostly ensemble members. `build_stats.json` lists each family
with the codes seen.

## Homogeneity

There is one quantity (forecast VMAX), one unit (integer knots), one record
format (ATCF a-deck) and one generation process (operational TC forecast
guidance as archived by NHC) in every sample. The aid set grows from about 85
codes (2005) to about 290 codes (2025), and GEFS members (AP01..AP30, AC00)
dominate recent files. They are separate aids with similar trajectories, and
they are kept as stored.

## Files

- `sources.tsv`: the 768 pinned files (`year`, `file_name`, `size_bytes`,
  `last_modified_utc`, `sha256`). The `sha256` column was pinned from the
  realized download of 2026-12-25 (`logs/<id>/sha256_realized.tsv`), and
  `download.sh` and `verify.sh` enforce it.
- `download.sh`: runs the self-test and a liveness range GET. It re-reads the
  21 season listings and fails if a pinned file is gone (new files are only
  logged). It fetches with `curl -C -` into `.part` files, with a stall
  timeout (`--speed-limit 1024 --speed-time 120`) and no total time limit. It
  then checks the exact size (and SHA-256 when pinned), runs `gzip -t`, and
  runs `scripts/atcf.py check`: the first record must carry the file's basin,
  storm number and season, and at least 90 % of the lines must parse.
- `build.sh` / `verify.sh`: local files only; see the script headers.
- `scripts/atcf.py`: parser, exclusion list, self-test (synthetic a-deck
  covering CARQ negative TAU, RAD repeats, non-adjacent repeats, conflicting
  repeats, short lines, blank VMAX, CR line ends, isolated out-of-range VMAX
  skipped, unreliable aid-in-storm dropped with the exclusive 5 % boundary,
  exclusion/guard lists, non-gzip and non-ATCF payloads).

## License

SPDX: `LicenseRef-US-Government-Public-Domain AND CC-BY-4.0`.

- **US Government work, public domain** (NOAA NWS / NHC). The NWS disclaimer
  <https://www.weather.gov/disclaimer> states that NWS information is public
  domain "unless specifically annotated otherwise". The output is a decoded
  subset and is not presented as official NOAA material.
- **The ECMWF annotation.** The ATCF notice file
  <https://ftp.nhc.noaa.gov/atcf/NOTICE> (last update 8 Apr 2026) is the
  annotation for ECMWF content. Verbatim, from its 2026-03-06 posting:

  > All ECMWF data and its derivatives in the a-decks are
  > Copyright "© 2025 European Centre for Medium-Range Weather Forecasts (ECMWF)"
  > Source www.ecmwf.int
  > This data is published under a Creative Commons Attribution 4.0 International
  > (CC BY 4.0). https://creativecommons.org/licenses/by/4.0/
  > ECMWF does not accept any liability whatsoever for any error or omission in
  > the data, their availability, or for any loss or damage arising from their use.
  > This material has been modified from the original.

  The same text, with copyright year 2021 to 2025, comes with each final-data
  posting, by posting date and season:

  | posting date | season |
  |---|---|
  | 2021-06-10 | 2020 |
  | 2022-04-08 | 2021 |
  | 2023-04-20 | 2022 |
  | 2024-05-03 | 2023 |
  | 2025-04-18 | 2024 |
  | 2026-03-06 | 2025 (the notice says "all 2024 AL, EP, and CP storms", but the date matches the Last-Modified of the 2025 files) |

  No notice is attached to the 2005-2019 postings.

**Attribution** for the ECMWF-derived values (the kept aids listed under
"Rights hygiene"): *Contains ECMWF-derived guidance: (c) European Centre for
Medium-Range Weather Forecasts (ECMWF), Source www.ecmwf.int, CC BY 4.0,
modified from the original.* Direct ECMWF model aids are excluded from every
season by the fixed list above.
