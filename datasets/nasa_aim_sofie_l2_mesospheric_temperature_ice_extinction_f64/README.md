# AIM SOFIE Level-2 v1.3 temperature and 3.064 um ice-extinction profiles, float64

The Solar Occultation For Ice Experiment (SOFIE) on NASA's AIM satellite
(Aeronomy of Ice in the Mesosphere, a Small Explorer, 2007-2023) measured
solar transmission through the limb at sunrise and sunset. Its Level-2 v1.3
processor retrieves, among ~50 variables, the tangent-point temperature and
the extinction coefficients of 14 channels on a fixed altitude grid from
150.0 km down to 3.0 km in 0.2 km steps (736 levels). The archive distributes
one netCDF-3 file per day (`SOFIE_Level2_YYYYDDD_01.3.nc`, 8-31 events).

Two primary series, one homogeneous quantity each:

| series | variable | unit | content |
|---|---|---|---|
| `sofie_temperature_f64` | `Temperature` | K | ~125-300 K, valid ~102-10 km |
| `sofie_extinction_3064_f64` | `Extinction_3064` | 1/km | PMC water-ice channel, 1e-14 floor .. ~1e-3, valid ~95-15 km |

One sample = one variable of one daily file: the full `(event, 736)` array
in record order, event-major, as little-endian float64, with the native fill
kept in place.

- Days: 340 pinned days, 2007-145 .. 2023-053, every year 2007-2023
  (`sources.tsv`)
- Realized output (build 2026-12-19, no (day, series) skipped): 680 samples,
  8,518 events, 6,269,248 values = 50,153,984 bytes per series, 100,307,968
  bytes total. Fill share: Temperature 37.5%, Extinction 46.7%. Extinction
  has 574,689 exact `1e-14` floor values (17% of its non-fill). Every non-fill
  value is 6-significant-digit. Float32-exact: Temperature 31,179 of
  3,921,172 non-fill (0.8%), Extinction 0.
- Download: 1,931,749,872 bytes (340 whole files, 2.3-7.1 MB each) plus the
  license page

## Source and selection

NASA GSFC's HelioCloud bucket `gov-nasa-hdrl-data1` mirrors SPDF/CDAWeb. It
is anonymous HTTPS and not requester-pays. The S3 listing of
`spdf/cdaweb/data/aim/sofie/data/Level2/data_files/` (6 pages, continuation
tokens) holds 5,023 daily `SOFIE_Level2_YYYYDDD_01.3.nc` keys: 4,993 under
`Level2/<year>/` (2007-135 .. 2023-031) and 60 under a separate `2023/`
folder (2023-001 .. 2023-061). The 30 overlapping days have identical size
and ETag, so there are 4,993 unique days, 27.8 GB in total. All ETags are
single-part (= MD5). The path layout differs by year, so keys are taken from
the listing, never constructed.

`discover.sh` (authoring-time, metadata only) regenerates `sources.tsv`:
- it takes unique days sorted by YYYYDDD, preferring the `Level2/<year>/` key;
- days are eligible if the object is >= 1,000,000 bytes (4,945 of 4,993). This
  drops near-empty days with fewer than ~4 events;
- it selects indexes floor((2k+1) N / 680), k = 0..339, i.e. about every
  14.5th eligible day.

Per year: 2007 16, 2008 22, 2009 23, 2010 24, 2011-2014 25 each, 2015 21,
2016 19, 2017 6, 2018 8, 2019 24, 2020 25, 2021-2022 24 each, 2023 4. 2017
and 2018 are thin because the archive itself is thin there (94 and 124 days).

As an authoring check, the first 32 KiB (header) of all 340 objects were
range-fetched and parsed. All have DP_Version 01.3 and altitude = 736, with
the expected Temperature and Extinction_3064 attributes. There are two
layouts, 50 variables (record size 223,812 bytes, 188 files) and 51 variables
(adds `O3_band2`, 229,700 bytes, 152 files), and 8-31 events per day.

## Homogeneity

- One instrument, one processing version (DP/PF/SW/Calib_Version 01.3,
  checked per file) and one altitude grid. The grid is pinned byte-for-byte:
  `Altitude` must equal round(150.0 - 0.2 i, 1).
- Each series is a single variable in a single unit. Sunrise and sunset
  events (Mode 0/1) are the same retrieval and stay interleaved in the
  file's record order.
- Event counts vary per day (8-31). This changes the sample length, not the
  regime. AIM's orbit drift moved the tangent latitudes from 65-82 deg early
  on to a wider spread later (2.8-78 deg on 2017-050). The retrieval and the
  quantity are unchanged.
- Only one extinction channel is emitted. 3.064 um is the PMC ice channel the
  mission is named for. The other 13 channels, the gas mixing ratios, the
  precision fields and the WACCM-extended `Temperature_ext` would be sibling
  or derived series.

## Missing values

- Fill: the native `-1e24` (`fill_value` and `missing_value` attributes)
  marks altitudes outside the retrieval range. It forms long contiguous runs
  at the top and bottom of each profile. Fill is kept in place, so every
  sample stays an exact `(events x 736)` array. It is about 37-48% of
  Temperature values and about 46-47% of Extinction values in the probe days.
- Retrieval floor: Extinction_3064 contains exact `1e-14` values where the
  extinction is below detectability (5-26% of non-fill values in the probes).
  They are kept as stored.
- Counts per sample are in the index (`fill_count`, `floor_1e-14_count`).
  Index `min`/`max` are taken over the stored values including fill, so
  `min = -1e24`.
- Non-fill values must be finite and within the variable's valid range
  [0, 1000]. Anything else is fatal.
- A (day, series) with >= 80% fill is skipped by build and verify alike and
  recorded in `filtered/<id>/ingest_stats.json`. None is expected.

## Conversion

`scripts/nc3.py` is a pure-stdlib netCDF-3 reader. It handles:
- classic `CDF\x01` and 64-bit-offset `CDF\x02` (8-byte `begin`);
- STREAMING `numrecs` (derived from the file size);
- the single-record-variable unpadded special case.

It recomputes every variable's `vsize` and checks that every extent lies
inside the file. The record size is the sum of all record variables' padded
per-record sizes. For each record r, the 736 big-endian doubles at
`begin + r * recsize` are read, concatenated in record order and written as
little-endian float64. There is no arithmetic.

## Width

The SOFIE writer rounds every value to 6 significant decimal digits before
storing it as NC_DOUBLE (e.g. `238.899`, `1.46372e-03`).
- In the probe days, every non-fill value equals `float('%.6g' % x)`.
- Only about 0.8% of Temperature values and 0% of Extinction values are
  float32-exact, so float32 cannot reproduce the stored bits.
- Float64 is the publisher's native storage. The content is decimal
  6-digit, not full double-precision retrieval output.

The index records `six_sig_digit_values` and `float32_exact_values` per
sample, and verify recomputes both. A strict judge may call this decimal
widening. The precedents are the accepted text-decimal float64 families
(e.g. PubChem masses), but here the binary doubles are the archive's own
storage, not a local parse of text.

## Rights

The NASA Science Data license page says data from NASA-led missions are CC0
unless a file carries a restrictive notice. `download.sh` fetches the page
and checks the sentence. AIM is a NASA SMEX mission. The files' global
attributes carry no license or restrictive notice: Title, DP_Type, Source
'SOFIE DPC', Mission 'AIM', versions, Description, History, Comments
(precision definitions), Gen_Date, Level2_db. The CDAWeb notes page
(`NotesA.html`) timed out from the authoring environment and was not read.

## Novelty

`tools/autocollect/novelty.py --terms SOFIE "polar mesospheric" "solar
occultation" AIM` finds no SOFIE, AIM-mission or solar-occultation material.
The only hits are on the unrelated substring "aim", e.g. FHI-aims. The
nearest local relatives are the other SPDF/CDAWeb float64 families,
`icon_ivm_a_l27_ion_drift_velocity_f64` and
`spdf_wind_waves_tnr_l2_psd_f64`. Both are in-situ or radio space-physics
time series, not limb-retrieved atmospheric profiles. Novelty kind: new
source / instrument / measurement type (solar-occultation atmospheric
profile).

An early Strict v2 run (`zlsim.py gate`) on 8 probe days (2007-2023, not in
`sources.tsv`) returned **STRONG** for both series, with no sibling clones,
no redundant series and no fill warnings:

| series | best_bf | gap_pct | nearest family (fdist) |
|---|---|---|---|
| Temperature | 8.32 | -9.9 | `morphodunes_piv_uv_f64` (0.50) |
| Extinction | 3.42 | -19.5 | `morphodunes_piv_uv_f64` (0.56) |

On the real 680-sample output (build phase) the verdict is again
**STRONG**, with no redundant series, sibling clones, fill or interleave
warnings: Temperature best_bf 8.22, gap -8.3%, nearest
`morphodunes_piv_uv_f64` (fdist 0.49); Extinction best_bf 3.33, gap -20.7%,
nearest `morphodunes_piv_uv_f64` (fdist 0.55).

## Scripts

- `download.sh` runs, in order:
  - the self-test and the `sources.tsv` SHA-256 check;
  - the license page check and a liveness check (1-byte range GET);
  - per key, a resumable curl (`-C -`, speed-limit stall detection, no
    `--max-time`) into `.part`, then size, MD5 = ETag and `sofie.py
    validate`. `validate` covers identity attributes, dims, the pinned grid,
    Date containing the file day (all events within +-1 day; some files end
    with events on the next UT day), variable types and attributes, and
    value ranges.
- `build.sh`: the self-test, then `sofie.py build`, which writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: the self-test, then `verify_samples.py`, which:
  - re-reads each series from the in-memory file with a record size
    recomputed from shapes and checked against the file size;
  - byte-compares every sample and recomputes every index field;
  - rejects short, constant, low-diversity and duplicate samples;
  - requires every year 2007-2023 and checks the manifest totals.
- `discover.sh`: authoring-only regeneration of `sources.tsv`.
- `scripts/selftest.py`: synthetic netCDF-3 files in all supported variants,
  plus synthetic SOFIE days, including ones with the wrong version or the
  wrong day.
