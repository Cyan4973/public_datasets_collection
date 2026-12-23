# USGS HVO AGI 722 analog borehole tiltmeters: raw Xtilt voltage (float64)

Raw X-axis output voltage, `Xtilt(volt)`, of the Hawaiian Volcano
Observatory's Applied Geomechanics 722 analog electrolytic borehole
tiltmeters on Kilauea. A Coastal Environmental Systems Zeno-3200 datalogger
records it once per minute. The CSVs publish it with up to six decimals,
i.e. on a 1e-6 V lattice. One little-endian float64 sample per published
station CSV.

## Source

USGS ScienceBase, Volcano Science Center:

- Yearly / half-year releases, parent folder
  [678173b2d34ee8e22c8b64aa](https://www.sciencebase.gov/catalog/item/678173b2d34ee8e22c8b64aa).
  Used: 2020 UWE/SDH (doi:10.5066/P13SWUMJ), 2021 Kilauea (P133YZ5J),
  2022 Kilauea (P1SPIMMW), 2023 Kilauea (P1435ZZ5), 2024 Kilauea (P14APFQU),
  Jan-Jun 2025 Kilauea (P1ZGFGBI).
  - Not used: the 2014 JKA release (digital only) and the 2021/2022 Mauna Loa
    releases. Their only analog zip is MLO, which is a Pinnacle 5000, not an
    AGI 722.
- Monthly items "from July 1, 2025 to present with 60-day latency", parent
  [68ae1fb1d4be025fdd4ae0df](https://www.sciencebase.gov/catalog/item/68ae1fb1d4be025fdd4ae0df).
  Used: POC, KAE, IKI (AGI 722 analog per the item readmes), months
  2025-07 .. 2026-09 as listed on 2026-12-23.
  - Not pinned: the KAE 2025-12 .. 2026-07 zips, which are 212-byte
    header-only placeholders.
  - New months are appended upstream. The recipe stays pinned to this
    snapshot.

`scripts/resources.tsv` pins every file: release tag, kind, item id, file
name, size, publisher MD5, SHA-256 and the content-addressed `file/get` URL.
In total there are 21 yearly zips, 37 monthly zips, 3 station readmes and
9 FGDC XMLs, 176,156,272 bytes.

ScienceBase only publishes MD5. The SHA-256 column was filled for all 70
files from the first size- and MD5-verified download (2026-12-23); it agrees
with the 9 values pinned during authoring. `download.sh` and `verify.sh`
enforce it, and `download.sh` still writes `logs/<id>/resources.sha256.tsv`.

ScienceBase ignores HTTP Range, so each file (at most 9.5 MB) is fetched whole.
There is no `-C -`; transfers abort only on stalls (`--speed-limit 1024
--speed-time 120`).

## License

- **2021-2025 releases and monthly items:** the item JSON `rights` field
  reads "This work is marked with (the) Creative Commons Zero v1.0 Universal
  (CC0-1.0) public domain dedication".
- **2020 release:** it has no `rights` field. Its FGDC metadata gives
  `useconst` "None." and `accconst` "None.", and it is a USGS work
  (17 U.S.C. 105, public domain).
- **2023-2025 FGDC `useconst`:** "No use constraints. We request that the
  suggested citation of this USGS data release be included in any
  publications that reference or utilize these data."

`download.sh` re-checks the rights field and every FGDC `useconst`.

## Selection (homogeneity)

- **Instrument:** a record is kept only if its station readme contains
  `Tiltmeter: Applied Geomechanics 722`, `Tiltmeter Type: analog` and
  `Zeno-3200`.
  - Yearly releases: the readme is `<ST>_Readme.txt` inside the zip.
  - Monthly items: the readme is the item-level `<ST>_Readme_20250701.txt`.
  - Stations kept: UWE, IKI, KAE, POC, POO.
  - Excluded: digital LILY stations (ESC, JKA, SDH, SMC, UWD, BLB, MCC, MOK,
    SLC), which report Xtilt in microradians, and MLO (Pinnacle 5000).
- **Header:** must start `UTCDateTime, Xtilt(volt), Ytilt(volt)` after
  whitespace stripping. Yearly files pad with spaces; monthly files do not.
- **Output:** only column 2 (`Xtilt`) is emitted.
  - Ytilt is the symmetric second axis of the same sensor. It is left out
    to keep one representative series. A probe showed it is not a Strict v2
    sibling clone, but it is the same physical regime.
  - EastTilt/NorthTilt are derived from Xtilt/Ytilt with per-station
    constants, so they are not emitted.
- **Re-levels:** voltage steps from re-levels and tilt steps from eruptions
  are kept exactly as published.

## Natural record and conversion

One sample = one station CSV member of a pinned zip:

- **Yearly releases:** a station-year file, or a segment file when the
  station was offline or re-levelled (e.g.
  `IKI_20231013T025800-20231211T042800.csv`).
- **Monthly items:** a station-month file (`POC_202507.csv`).

`__MACOSX/` and `._*` members are skipped.

For each data line, split on commas and take `float(column 2.strip())`.
Values are packed `<d` in row order and written to
`samples/<id>/agi722_xtilt_volt_f64/<release_tag>__<csv basename>.f64`.

Missing-value policy:

- Empty or NaN-like Xtilt tokens are dropped and counted.
- Rows with the wrong field count are dropped and counted.
- Blank lines are ignored.
- CSVs with fewer than 1,000 kept values are dropped and logged. At build
  time this drops 4: `KAE_202511.csv` (419 rows), and the POC 2021, 2022
  and 2023-01-01..01-11 files, whose Xtilt is NaN on all but 0, 49 and 2
  rows (POC was offline until 2023-01-11).

The build fails on any of these:

- a token that is not a number with at most 6 decimals (off the 1e-6 V
  lattice)
- an absolute value above 20 V
- a constant series
- byte-identical samples

## Verification

`verify.sh` (`scripts/hvo_tilt.py verify`) does the following:

- re-checks every download's size, MD5 and pinned SHA-256
- re-parses every CSV with `csv` plus `Decimal`, using an exact 1e-6
  lattice test
- compares the stored float64 values exactly
- recomputes the per-sample dropped-row counters and min/max
- rejects samples with fewer than 100 distinct values, a span under 1e-4 V,
  a duplicate, or a stray file
- enforces the floors
- requires `sample_count` and `total_size_bytes` in the manifest to equal
  the realized output

## Realized scope (build of 2026-12-23)

- 56 samples, 8,505,633 float64 values, 68,045,064 bytes; median 44,640
  values per sample, minimum 27,480 (KAE 2026-08), maximum 526,887.
- 20 yearly/segment samples (UWE 2020-2024, IKI/KAE 2021-2025H1,
  POC 2023-2025H1, POO 2021) and 36 station-month samples (POC 15, IKI 15,
  KAE 6, 2025-07 .. 2026-09).
- 60 CSV members read, 4 dropped (see above); 1,066,608 NaN Xtilt rows
  dropped, almost all in the two all-NaN POC 2021/2022 files. Only one NaN
  row falls inside a kept sample (POC 2023). No malformed rows.
- All kept values are on the 1e-6 V lattice; span per sample from about
  0.01 V (POC monthly) to 4.6 V (POC 2023, which contains a re-level step).

Strict v2 (`tools/autocollect/zlsim.py gate`) on the full output: verdict
OK, no redundant series, no sibling clones; best_bf 5.61 (top op
`zl.delta_int`), production gap -0.91%; nearest neighbour
`google_pd1_nn_tuning_valid_ce_loss_f64` at fdist 0.214 (d_bf 0.055), then
the FORGE downhole annular pressure at fdist 0.227.

## Files

- `download.sh`: item JSON rights check, then pinned fetch with
  size/MD5/SHA-256 checks and semantic checks (zip CRC, CSV header, AGI 722
  readme, FGDC useconst)
- `build.sh` / `verify.sh`: wrappers around `scripts/hvo_tilt.py`
- `scripts/resources.tsv`: the pinned inventory
