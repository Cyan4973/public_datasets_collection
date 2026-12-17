# EPA RadNet fixed air monitor gamma window count rates (R02, R05), uint16

Hourly gross gamma count rates (counts per minute) in two fixed energy windows
of the NaI(Tl) gamma spectrometer on US EPA RadNet near-real-time fixed air
monitors (about 140 US stations). One sample is one station-year CSV for one
channel. Years 2012-2025.

- Source page: https://www.epa.gov/radnet/radnet-csv-file-downloads
- License: US Government work, public domain. EPA Data License
  (https://edg.epa.gov/EPA_Data_License.html): "Unless otherwise specified,
  all data produced by the U.S EPA is by default in the public domain and is
  not subject to domestic copyright protection under 17 U.S.C. § 105."
- Width: native integer CPM published as e.g. `1907.00`, stored as uint16.
  R02 is about 650-6,700 CPM and R05 about 50-850 CPM, well inside the range.

## Series

| series | window | typical level | role |
|---|---|---|---|
| `radnet_gamma_r02_cpm_u16` | R02, low-energy continuum, high rate | ~1,000-3,300 CPM station medians | primary |
| `radnet_gamma_r05_cpm_u16` | R05, mid-energy, lower rate | ~90-290 CPM station medians | primary |

Both series cover the same station-years in the same row order (the row filter
is joint). Only R02 and R05 are taken: an early Strict v2 probe on 54
station-years from 4 stations rated R02 `OK` (nearest family fdist 0.27,
chesscom ratings) and R05 `OK` (nearest fdist 0.17, bike-share casual counts),
and they are not sibling clones of each other. R03 was flagged as a sibling
clone of R02 (fdist 0.09), so R03 is left out, and so are R04 and R06-R09.
The dose-equivalent rate (nSv/h) is a derived quantity and is not emitted.

Sample files are named `<STATION>_<YYYY>.bin`, taken from the zip member
`<STATION>_<YYYY>.csv`. The station part is upper-cased, and every run of
characters outside `[A-Z0-9]` becomes a single `_`. Some EPA member names
contain dots, e.g. `MN_ST._PAUL_2012.csv` becomes `MN_ST_PAUL_2012.bin`.
Build and verify apply the same rule, and if two members map to the same
name the run fails.

Member selection inside each zip, before that duplicate check (the central
directories of all 140 zips were inspected, 2026-12-16):

- **Misfiled members are skipped.** A member whose sanitized station differs
  from the zip's sanitized `station_key` is skipped. This affects three
  members, and each one also appears in the owning station's own zip:
  `wa_olympia_2025-2008.zip` contains `WA_SPOKANE_2023.csv`,
  `ia_fort_madison_2025-2016.zip` contains `IN_INDIANAPOLIS_2024.csv`, and
  `la_baton_rouge_2025-2008.zip` contains `LA_SHREVEPORT_2024.csv`.
- **Copy-suffixed members.** Names like `<STATION>_<YYYY> (N).csv` are
  accepted. If a plain member exists for the same year, the plain one is used
  and the copy is skipped. `tx_fort_worth_2025-2007.zip` has both
  `TX_FORT_WORTH_2017.csv` and `TX_FORT_WORTH_2017 (1).csv`. Where the copy is
  the only member for its year, it is used: `NY_ALBANY_2024 (1).csv`, found in
  a nested folder of `ny_albany_2025-2009.zip`.

Every skip is logged in `$DATA_DIR/filtered/<id>/skipped_members.tsv`. For a
duplicate copy, the log also records whether its bytes are identical to the
plain member's. After selection there are 2,428 station-year members across
all years.

## Files

- `sources.tsv`: the 140 zip URLs scraped from the CSV-downloads page on
  2026-12-16 (136 under `other-files/2026-02/`, 4 under `other-files/2025-02/`),
  each with its `Content-Length` and `Last-Modified` from HEAD. 283,975,358
  bytes in total. SHA-256 is pinned for all 140 zips. The values come from
  the first full download (2026-12-16), and the 4 zips hashed during probing
  matched. `download.sh` enforces them.
- `discover.sh`: how `sources.tsv` was resolved (scrape + HEAD). It is not part
  of the pipeline.
- `download.sh`: resumable curl (`-C -`, stall-bounded) of the 140 zips.
  Each zip is size-checked, SHA-256 checked when pinned, CRC-tested, and must
  contain `<ST>_<CITY>_<YEAR>.csv` members whose headers include
  `SAMPLE COLLECTION TIME` and the R02/R05 columns. The year-to-date REST CSVs
  are never fetched because they change.
- `scripts/radnet_build.py` (`build.sh`) and `scripts/radnet_verify.py`
  (`verify.sh`): separate implementations. Verify re-parses every member with
  `Decimal` and regex timestamp checks, applies the station-year policy again,
  and compares samples byte for byte, along with the index and manifest counts.

## Policy

Row level (joint over R02 and R05):
- `STATUS` must be `APPROVED`. All rows seen while probing were APPROVED. The
  counts per status are logged.
- `SAMPLE COLLECTION TIME` must parse as `%m/%d/%Y %H:%M:%S` and fall in the
  member's year.
- R02 and R05 must be non-blank, finite and integral, and lie in 1..65535.
  `0.00` in every channel is an instrument-fault sentinel (seen in Tucson in
  November 2025) and is dropped. Negative values and values over 65535 are
  dropped, never clipped. Every reason is counted in
  `filtered/<id>/ingest_stats.json`.
- Rows keep their source order. Equal consecutive timestamps occur once a year
  around the March DST change. They are kept and counted as
  `backward_time_steps` only when time actually goes backwards. Gaps left by
  dropped rows are not filled.

Station-year level:
- Calendar year >= 2012. The windows were redefined around 2010-2011: Birmingham
  2007 had R02 ~3,550 and R05 ~204, against ~2,000 and ~160 from 2011 on.
- At least 2,000 kept rows.
- Window-shape check: q = median(R05)/median(R02) must be within a factor 1.25
  of the network median of q. In the probe q was 0.080-0.085 at four
  geologically different stations (Juneau, Birmingham, Tucson, Casper), while
  Birmingham 2007 under the old windows had 0.057.
- Per-station regime check: each channel's median must be within a factor 1.5
  of the median of that station's other surviving years. A larger step signals
  a detector swap or recalibration.
- At least 20 distinct values per channel.
- Every dropped station-year and its reason is listed in
  `filtered/<id>/dropped_station_years.tsv`.

## Realized output (build 2026-12-16)

- 1,712 station-years kept, from all 140 stations, for 2012-2025. That gives
  1,712 samples per series, 12,583,629 values per series, and 25,167,258
  bytes per series.
- Sample length is 2,084-8,686 values, median 7,732.5.
- R02 station-year medians run 641-5,102 CPM, and R05 medians 71-432 CPM.
- 2,428 station-year members were selected. 516 are before 2012, and 1,867
  candidates remained after row filtering. Of those, 45 were dropped as short,
  94 for window shape and 61 for station regime.
- Row drops: 263,405 blank R02/R05 rows, 329 non-integral, 243 all-zero
  fault rows, and 1 value above 65,535. No row had a status other than
  APPROVED.
- One kept outlier: `RI_PROVIDENCE_2025` R02 has a single APPROVED value of
  61,254 CPM at index 5796, between 4,158 and 2,411. R05 at the same hour is
  normal (227). Values are never clipped or edited, so it stays as published.
  The usual precipitation (radon-washout) spikes reach only about 7,000 CPM
  in R02.

Station-to-station level differences (Juneau R02 ~1,100 against Tucson ~3,100)
come from local terrestrial background (geology). They are one regime: same
instrument model, same windows, same unit and lattice.

## Self-test

Before any download, build and verify were run on a scratch `DATA_DIR` holding
4 real station zips plus a synthetic zip. The synthetic zip contained PENDING,
blank, `2000.50`, `0.00`, negative, `70000`, previous-year and `02/30` rows, a
`__MACOSX` member, a pre-2012 year, a short year, a window-shape change and a
1.7x detector step. Each case was dropped as intended. Verify agreed byte for
byte and rejected a one-byte tamper.
