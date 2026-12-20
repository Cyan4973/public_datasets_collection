# NCEI HPD v2 COOP hourly precipitation uint8 development

## Outcome

Accepted `ncei_hpd_v2_coop_hourly_precip_hundredths_u8` after one repair cycle.

The recipe collects hourly liquid-equivalent precipitation totals (HPCP) from
NWS Cooperative Observer Program Fischer-Porter weighing-bucket gauges that
were upgraded to digital 15-minute recording. The data come from NCEI's Hourly
Precipitation Data (HPD) v2 rev 02 period-of-record archive. Values are stored
in their native integer unit, hundredths of an inch, as one uint8 sample per
qualifying station-calendar-year in 2010-2025.

This is new content in a known modality, not a new quantity. Hourly gauge
precipitation already exists at 16 bits: the local `noaa_isd_lite`
`isd_precip1h` (ASOS/AWOS, tenths of a millimetre) and downstream
`le-u16/isd_precip1h` and `air_rain`. Neither the local corpus nor the
downstream corpus has an 8-bit precipitation-amount family. Downstream u8 has
only `bike_weathersit` and the ISD calendar fields; locally there are only
`noaa_mrms_conus_precipflag_codes_u8` (type codes) and the Parsivel spectra.

Repair cycle 1 fixed two defects found in the first judge's byte inspection:

- 43 station-years from 18 OR/WA/CA stations were on a 0.10-in lattice even
  though every hour carries `S1='H'`.
- 13 station-years were cross-station duplicates caused by upstream
  station-ID cross-contamination.

## Source and rights

- Source: https://www.ncei.noaa.gov/data/coop-hourly-precipitation/v2/
- Archive: `HPD_v02r02_POR_s19400101_e20261112_c20261208.tar.gz`
  - 335,205,662 bytes; sha256
    `702a6f8830daca75790c44e7f0da65bcb6d72f61ce40947fc63b204257bad930`,
    recorded at download because NCEI publishes no checksum.
  - 2,116 station CSV members; 21,282,798,728 bytes uncompressed.
- Station inventory: `HPD_v02r02_stationinv_c20261208.csv.gz`, byte-pinned.
  It is used only for the state label in the index.
- Format readme: `doc/readme.csv.txt`, sha256-checked. It defines HPCP in
  hundredths of an inch, -9999 for missing, and the MF/QF/S1/S2 flag tables.
- License: U.S. Government public domain (NOAA/NCEI federal work).
  - ISO 19115 record `gov.noaa.ncdc:C00988`: useConstraints/otherConstraints
    are a citation request (Wuertz, Lawrimore and Korzeniewski 2018,
    doi:10.25921/p7j8-2170) and distribution and use liability disclaimers.
    There is no use or redistribution restriction.
  - `download.sh` fetches the record and requires both the DOI and the
    liability text to be present.
  - This is the same basis as the accepted `noaa_isd_lite` and
    `noaa_uscrn_subhourly_relative_humidity_u8` recipes.

## Shape and conversion

Natural record: one station-calendar-year. Each sample is the 24 `HRxxVal`
columns of the station CSV's daily rows, in date-then-hour order, local
standard time.

A station-year is kept only if all of the following hold:

1. Every hour has blank MF and QF flags.
2. Every present hour has `S1='H'` and `S2='C'`. This excludes legacy
   DSI-3240 punched-tape hours.
3. Present values are 0..255. A value above 255 excludes the station-year;
   values are never clipped.
4. DlySum matches the sum of the hours.
5. Dates are valid and unique.
6. At least 98% of the year's hours are present.
7. At least 10 hours are wet, with at least 2 distinct values.
8. Coarse-lattice test: m10 = (wet hours that are multiples of 10) /
   (wet hours) must be below 0.5.
9. Same-year duplicate test: if two samples share at least half of their
   24-hour storm-onset windows, the one whose StnID sorts later is dropped.

Missing hours (-9999, or days with no row) are dropped and never filled. The
`dwd_cdc_hourly_sunshine_duration_u8` recipe uses the same convention. Values
are written unchanged as raw uint8. There are no helper series.

The tar is streamed (`r|gz`) and nothing is extracted. `verify.sh`
re-implements every rule with `csv.reader` and an all-pairs duplicate search.

## Accepted output

- Archive members: 2,116. Stations with rows in 2010-2025: 2,080, giving
  27,378 station-years.
- Station-years passing rules 1-8: 11,439. Duplicates dropped (rule 9): 13.
- Primary samples: **11,426** from **1,733 stations**, 51 states and
  territories.
- Primary values = bytes: **99,920,857**.
- Sample length: min 8,585, median 8,760, max 8,784. 5,585 samples (48.9%)
  have no missing hour.
- Kept per year: 2010: 12, 2011: 34, 2012: 65, 2013: 355, 2014: 945,
  2015: 1,008, 2016: 989, 2017: 963, 2018: 897, 2019: 892, 2020: 851,
  2021: 829, 2022: 885, 2023: 929, 2024: 940, 2025: 832. Few early years
  qualify because the digital upgrade rolled out in 2012-2014.
- Exclusions by highest-priority reason:
  - incomplete: 7,657
  - legacy source: 6,652
  - QF: 1,208
  - overflow > 255: 379
  - coarse 0.10-in lattice: 43 (WA 26, OR 14, CA 3; m10 0.827-1.000;
    kept maximum 0.076)
- Overflow bias: 209 station-years were excluded only for an hour above
  2.55 in (TX 35, FL 29, KS 17, MO 15, ...). This is documented.
- Values: zero share 0.928. Per-sample nonzero fraction min 0.0067, median
  0.069, max 0.343. All 256 values occur; 17,006 values are >= 100 and 927 are
  >= 200.
- Strict v2, driver run on the current build:
  - verdict OK; best_bf 12.08 (`zl.entropy`), gap_pct -4.1
  - nearest family `tr_ood:bbs_stop_count_u8`: fdist 0.381, d_bf 0.135,
    c_top3 0.218, not a clone
  - no redundant series, sibling clones or interleave warnings
  - fill warning (mode share 0.96) is justified below
  - The README's Strict v2 figures are from the 11,482-sample build before
    the repair and are labelled as such; the driver figures supersede them.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh`, run by me: exit 0.
  - It re-derived all 11,426 samples byte-exact.
  - It reproduced the same 43 coarse exclusions and 13 duplicate drops.
  - Max remaining same-year shared fraction 0.208; no repeated sha256.
  - `build.sh` and `verify.sh` contain no network calls or credentials.
- Spot re-parse with `csv.DictReader`, a third parsing path: four samples
  (Guam 2021, PR 2025/2019/2016, the last three with 119-144 missing hours)
  equal the raw CSV hours exactly.
- Units: median annual totals per state are climatologically right: NV 7.1 in,
  AZ 16.9, IA 36.7, NY 41.3, FL 56.5, LA 61.6. Windward HI reaches 262.5 in.
- Lattice: m10 max 0.076, m5 max 0.18, m2 max 0.55, and the histogram is
  smooth at 10 and 20. No residual 0.10, 0.05 or 0.02 regime.
  - Station groups USC (11,258), USW (150), RQC (16), GQC (1) and VQC (1)
    have matching statistics.
- Duplicates: my independent signature (storm events of >= 3 wet hours
  summing to >= 0.15 in, all years) finds no pair above 0.33. These are
  chance 2-of-6 matches, and none is in the same year.
- Fill warning: zeros are measured dry hours from working gauges. Missing
  hours are dropped, so zero is never a sentinel. Precedent: the accepted
  `dandi_001201_link_utah_threshold_crossings_u8` at mode share 0.95.
  - Isolated 0.01-in hours are common (median 22% of wet hours). The ISO
    useLimitation states that gauge noise can create spurious light
    amounts, so this is source-native behaviour, not a defect.
  - Unlike the screened-out cricket candidate (1.9 MB, near-iid), this
    family is about 100 MB, uses all 256 values and has temporal storm
    structure.
- Rights: I read the useConstraints and otherConstraints in the downloaded ISO
  record myself.
- Novelty:
  - `novelty.py --terms` finds no prior use of the HPD archive, DOI or
    collection.
  - `--type/--instrument/--archive` returned 0/0/0.
  - `--url` crashes on a novelty.py URL-parse bug ('Invalid IPv6 URL'), so
    I grepped the host path, `HPD_v0`, `C00988` and the DOI across the
    manifests, the registry and the ledger: no match.
  - Downstream source_data has hourly precipitation only at u16/u32/u64.
