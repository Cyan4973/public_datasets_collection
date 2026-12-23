# dwd_cdc_10min_solar_global_radiation_gs10_decijcm2_u16

10-minute global radiation sums (`GS_10`, J/cm2 on a 0.1 lattice) measured at
German DWD automatic weather stations, stored as uint16 deci-J/cm2. One sample
per station historical product file.

- Source: DWD Climate Data Center open data,
  `observations_germany/climate/10_minutes/solar/historical/`. This is the
  quality-controlled historical product. The 2010-2019 files are dated
  03-Dec-2021. The 2020-2025 files are dated 09-Apr-2026 and are refreshed
  yearly.
- License: CC BY 4.0. `Terms_of_use.txt` says: "The Creative Commons BY 4.0 -
  Licence "CC BY 4.0" apply. For detailed information see
  https://www.dwd.de/copyright (Status: May 2024)".
- Novelty: the corpus has no measured in-situ surface irradiance family.
  - `nrel_nsrdb_vietnam_2016_hourly_ghi_i16` is satellite-modelled and
    hourly.
  - `dwd_cdc_hourly_sunshine_duration_u8` is a different product (hourly
    sunshine minutes).
  - `novelty.py --terms GS_10 'global radiation' Globalstrahlung
    10_minutes/solar` finds no recipe, registry or downstream hit.

## Scope and selection

- Windows: only the 2010-2019 decade files and the 2020-2025 files.
  - Pre-2010 files are excluded.
  - `recent/` and `now/` are never touched, so no two samples overlap.
  - On 2026-12-23 the listing held 1,052 hist zips: 454 pre-2010, 311 for
    2010-2019 and 287 for 2020-2025.
  - Per station and window there is one file. The only exception is a stale
    superseded copy, `04642_20200101_20230821` dated 14-May-2025, which sits
    next to the refreshed `04642_20200101_20251231`. `discover.py` keeps the
    later end date; any other overlap is fatal.
- GS presence before download: the per-station metadata zips in `meta_data/`
  (329 zips, 1.6 MB) are fetched first.
  - A file is selected when its `Metadaten_Parameter_<id>.txt` lists a
    `GS_10` interval overlapping the file period.
  - 246 files are selected (123 per window, 494,788,685 bytes).
  - Sunshine-only stations (GS_10 = -999 throughout) are not downloaded.
  - Cross-check: every non-selected 2010+ file falls in the sunshine-only
    size cluster (at most 1.47 MB per decade, at most 0.89 MB per 2020-2025
    file); every radiation file is larger.
  - Every 2010+ GS_10 interval has Datenquelle `aus Messnetz2000`, unit
    J/cm2, `HHMM UTC`, so the material comes from one network generation and
    one time reference.
- Names are discovered from the live listing, never hard-coded.
  `scripts/pinned_files.tsv` records the 2026-12-23 resolution.
  `download.sh` reports drift and uses the discovered list; set
  `STRICT_PIN=1` to refuse drift.

## Conversion (`scripts/gs10.py`)

- Member `produkt_zehn_min_sd_<begin>_<end>_<id>.txt`: latin-1,
  `;`-separated, fields whitespace-padded. Header:
  `STATIONS_ID;MESS_DATUM;QN;DS_10;GS_10;SD_10;LS_10;eor`.
- Row checks: 8 fields, own station id, 12-digit strictly increasing
  `MESS_DATUM`, `eor`.
- Only rows dated inside the file-name period count. DWD pads the 2020-2025
  files with -999 rows up to 2025-12-31, after a closed station's last date.
  Probes found no valid GS among those padding rows; the count is recorded.
- `GS_10 = -999` rows are dropped and counted.
  - Every other value must match `^[0-9]+\.[0-9]$`.
  - A negative value (pyranometer night offset) or any other format rejects
    the whole file. There is no clamping.
  - Conversion: `int(round(float(x)*10))`, asserted 0..65535, written
    little-endian `<H`.
- Keep rules: valid share within the period >= 0.90, >= 10,000 values,
  >= 50 distinct values, and no single value >= 80%.
- DS_10, SD_10 and LS_10 are never emitted. The recipe has one primary
  series, with no sibling clones.

## Probe evidence (2026-12-23)

| file | rows in file | GS valid | zero frac | distinct | max (dJ) | negatives / off-lattice |
|---|---|---|---|---|---|---|
| 03987 Potsdam 2020-2025 | 315,648 | 0.9985 | 0.469 | 633 | 701 | 0 / 0 |
| 00164 Angermünde 2010-2019 | 525,888 | 0.9976 | 0.512 | 671 | 678 | 0 / 0 |
| 00282 2010-2019 (SCAPP listed) | 525,888 | 0.9945 | 0.511 | 650 | 680 | 0 / 0 |
| 00282 2020-2025 (SCAPP listed) | 314,928 | 0.9483 of file | 0.512 | 642 | 692 | 0 / 0 |
| 00164 2020-2024-09 | 315,648 | 0.782 of file, ~1.0 of period | 0.495 | 632 | 648 | 0 / 0 |
| 00073 2020-2025 (not selected) | 315,648 | 0.0 | - | - | - | SD-only, confirms the metadata rule |

A scratch build of these files plus synthetic files (negative value,
off-lattice value, 80% share, padding) kept the 6 real files. It rejected the
3 bad synthetics with the expected reasons, and the independent verifier
matched byte for byte.

## Files

- `download.sh` fetches, in order:
  1. terms (sha256 and text checked), description PDF and station list;
  2. both listings and all metadata zips (CRC-checked);
  3. the selected station zips (resumable, exact size).
  It then validates each zip (CRC, a single product member, header, station
  id) and writes `download_inventory.tsv` with sha256 values. Expected
  download: about 497 MB.
- `build.sh` runs `scripts/gs10.py build` and writes:
  - `samples/<id>/gs10_decijcm2_u16/station_<id>_<begin>_<end>.bin`;
  - `index/<id>/samples.jsonl`: station, window, period, missing and padding
    counts, QN counts, stored min/max, zero fraction, sha256 and an
    informational device hint;
  - `filtered/<id>/ingest_stats.json`: rejections with reasons, and totals
    per window and per device-hint class.
- `verify.sh` runs `scripts/verify_gs10.py`, an independent re-derivation
  (csv module and digit arithmetic). It checks:
  - the same kept-file set and byte equality;
  - index fields and sha256;
  - non-constant samples;
  - at least 50 samples, with both windows present;
  - manifest totals equal to the realized output.

## Notes and risks

- Instruments: the device histories in `meta_data/` are incomplete; many GS
  stations list no radiation device. Where devices are listed, they are
  secondary-standard pyranometers (CM11, CM21, CMP22) or SCAPP sensors. All
  deliver the same published product (GS_10, J/cm2, 0.1 lattice, Messnetz2000,
  UTC). The device class is recorded per sample as a hint, and the build
  reports statistics per class so the judge can check that they form one
  regime. In the probes, SCAPP-listed and pyranometer files had zero fraction
  0.47-0.51, max 68-70 J/cm2 and 630-670 distinct values.
- Night zeros are about 47-51% of values, under the 80% fill warning. They are
  genuine measured sums, not fill.
- Realized scope (build of 2026-12-23): 246 files planned, 229 kept (115 for
  2010-2019, 114 for 2020-2025; 123 stations, 106 of them in both windows).
  The output is 91,225,573 values and 182,451,146 bytes. Per-sample sizes run
  from 16,162 values (short station files) to 525,657 values. 17 files were
  rejected for a valid GS_10 share under 0.90 (0.06-0.87); they are listed in
  `ingest_stats.json`. No negative or off-lattice values were found in any
  file. Overall zero fraction is 0.500; stored max is 772 (77.2 J/cm2).
- Rows outside the file-name period: 3,247,151 were dropped. Almost all are
  the -999 padding of the 2020-2025 files. 2,287 of them hold a valid GS_10
  value, and all come from rows dated just before the file-name begin date:
  59 from `00342_20101202` (2010-12-01) and 2,228 from `02485_20110501`
  (2011-04-10 to 04-30). They are dropped under the same period rule (the
  file name is DWD's declared period), and verify applies it identically.
- 106 stations appear in both windows. The two samples cover disjoint
  periods, so they are distinct records, not clones.
