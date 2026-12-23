# geonet_dart_bpr_raw_water_pressure_kpa_f64

Raw seafloor water pressure (kPa, 15 s) from the bottom pressure recorders of
the GeoNet / Earth Sciences NZ DART tsunameter network, stored as
little-endian float64. There is one sample per station x sensorcode x
calendar-month CSV.

## Source

- AWS Open Data bucket `s3://geonet-open-data`, tilde v1 time-series tree
  `time-series/tilde/v1/domain=dart/station=<STA>/name=water-pressure/sensorcode=<NN>/method=raw/aspect=nil/start=YYYY-MM-01/`.
  Files are named `dart.<STA>.water-pressure.<NN>.raw.nil.kPa.kPa.YYYY-MM-01T00:00:00Z.csv.gz`.
  Access is anonymous HTTPS; the bucket is not requester-pays.
- Documentation: https://github.com/GeoNet/data-tutorials/tree/main/AWS_Open_Data
  and https://tilde.geonet.org.nz/.
- Instruments: DART 4G tsunameters with Paroscientific quartz bottom pressure
  recorders at 12 deep-water sites NZA-NZL (Hikurangi and Kermadec margins).
  Depths run from about 1.9 km (NZJ, about 19,670 kPa) to 5.9 km (NZE, about
  59,460 kPa).
- `sensorcode` increments with each BPR redeployment at a station (40, 41,
  42, 43).

## License and attribution

CC BY 3.0 NZ (https://creativecommons.org/licenses/by/3.0/nz/).

- GeoNet policy (https://www.geonet.org.nz/policy): "GeoNet content is
  copyright Earth Sciences New Zealand and is licensed under a Creative Commons
  Attribution 3.0 New Zealand License".
- AWS registry `geonet.yaml`: "GeoNet data are made available free of charge
  under CC3 licence ... Please acknowledge the GeoNet programme and its sponsors
  when using the data".

**We acknowledge the GeoNet programme and its sponsors: Earth Sciences NZ
(formerly GNS Science), MBIE, Natural Hazards Commission Toka Tu Ake (NHC),
LINZ and NEMA.** The same bucket and terms back the accepted
`geonet_benchmark_seismic_phase_pick_arrival_time_us_i64` and
`geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16` recipes.

## Scope (one regime)

- **Series:** `name=water-pressure` and `method=raw` only. The derived
  `water-height` / `water-height-detided` series and `water-temperature` are
  never used.
- **Sensorcodes:** 40 and 41 only, as the screener specified: the first two
  deployments at each station.
  - Later deployments (42, 43) carry the same instrument class.
  - They are left out on purpose to keep the pinned scope to the screened
    regime. They are a natural extension if more volume is ever wanted.
- **Months:** January and July of every year present. That gives 80 pinned
  objects (80,161,016 bytes gz) across all 12 stations:

  | Station | Objects |
  |---|---|
  | NZA | 8 |
  | NZB | 6 |
  | NZC | 8 |
  | NZD | 7 |
  | NZE | 8 |
  | NZF | 3 |
  | NZG | 7 |
  | NZH | 6 |
  | NZI | 6 |
  | NZJ | 7 |
  | NZK | 7 |
  | NZL | 7 |

  The months run 2020-01 to 2024-07.
- `discover.sh` regenerates `sources.tsv`. It does ListObjectsV2 per station
  prefix and pins key, size, ETag and LastModified.

## Conversion

- Each CSV has the header `timestamp,value,error,qc_flags`. The build takes
  `float(value)` (IEEE binary64, correctly rounded from the 6-decimal text) of
  every non-empty value. Rows stay in stored file order.
- Values are packed `<d` into
  `samples/<id>/water_pressure_raw_kpa_f64/<STA>_<sensorcode>_<YYYY-MM>.bin`.
- No offset removal, detiding or scaling.
- float64 is required, because values carry 11 significant digits (for
  example 27157.656494). The float32-exact share in probes is about 0%.

**Missing values and flags**
- Empty values are skipped.
- `error` and `qc_flags` do not filter anything. Their non-empty counts are
  written to `filtered/<id>/files.tsv`. In all 18 probed files both columns
  were empty on every row.
- Duplicate or backward timestamps and gaps are kept in stored order and
  counted in `files.tsv`. Probes showed none of the first two. Gaps are rare
  (for example one 12 h gap in a 2025 file).
- The probes showed no event-mode bursts; the cadence is a strict 15 s.

**Whole-file keep rule** (never a partial file)
- At least 20,000 values.
- Every value within 15,000..65,000 kPa.
- Monthly range (max - min) of at most 50 kPa.

The window is wider than the screener's suggested 15,000-30,000 kPa because
the deep Kermadec stations (NZE, NZG, NZH, NZI, NZF) sit at 52,000-59,500 kPa.
Realized drops (4 of 80 files): the July 2021 deployment months
`NZJ_40_2021-07`, `NZK_40_2021-07` and `NZL_40_2021-07` start with 460, 334
and 361 zero (deck) values respectively, followed by a descent ramp, and fail
the plausibility window; `NZG_41_2022-07` holds only 6,660 values (swap month)
and falls under the 20,000-value floor. Three kept files are partial months
above the floor: `NZD_40_2021-07` (51,840 values), `NZF_41_2021-07` (63,540)
and `NZG_40_2022-07` (165,612). Across the 76 kept files there are no empty
values, no non-empty `error`/`qc_flags`, no duplicate or backward timestamps
and no gaps over 15 s; monthly ranges are 11.8-20.9 kPa.
The build log and `files.tsv` list every drop with its
reason.

## Validation

**`download.sh`** deletes the payload and fails the run unless all of these
pass:
- size and MD5 match the pinned single-part ETag
- the gzip CRC is valid
- the header is exact
- every row has 4 fields and a timestamp inside the file month
- values are decimal
- the median and at least half of the values lie within 15,000..65,000 kPa
  (the plausibility test)

**`verify.sh`** re-reads every CSV with an independent reader (the `csv`
module plus `Decimal`) and:
- re-makes the keep/drop decisions
- byte-compares every sample
- checks the index fields, including min/max taken from the stored float64
  and the sha256
- checks the manifest totals
- rejects degenerate samples (fewer than 1,000 distinct values or a range
  under 1 kPa)

## Novelty and breadth

- No accepted recipe, registry row or downstream family uses the GeoNet tilde
  tree or the NZ DART network.
- Nearest same-type recipes:
  - `ooi_rca_axial_botpt_nano_bottom_pressure_f64`: OOI Axial BOTPT, psia,
    20 Hz, fine 1e-6 increments.
  - `ndbc_dart_bpr_water_column_height_mm_i32`: NOAA DART, derived
    water-column height in integer mm.
- Early Strict v2 gate (`zlsim.py gate`) on 12 sensorcode 40/41 probe files
  (scratch build, 2026-12-23): **STRONG**.
  - Nearest neighbour: `geobasis_nrw_lod2_citygml_building_vertex_easting_f64`
    at fdist 0.351.
  - Production gap: -30.7%.
  - BOTPT: fdist 0.469 (tr_ood) with d_bf 0.83, not a clone.
  - An earlier probe set that included sensorcode 42/43 files also gave
    STRONG.
- `tools/autocollect/novelty.py --url` crashes in this checkout
  (`ValueError: Invalid IPv6 URL`, from `urllib.parse` on Python 3.14) for
  every URL, so URL novelty was checked with `--terms` and by grepping
  manifests.

## Scripts

- `discover.sh`: metadata-only listing that produces `sources.tsv`.
- `download.sh`: resumable curl (`-C -`, `--speed-limit 1024
  --speed-time 120`, no `--max-time`) into `.part` files, followed by the
  validation above.
- `build.sh`: runs `scripts/dart_bpr.py selftest` (a synthetic round-trip),
  then `build`.
- `verify.sh`: runs `scripts/verify_dart.py`.
