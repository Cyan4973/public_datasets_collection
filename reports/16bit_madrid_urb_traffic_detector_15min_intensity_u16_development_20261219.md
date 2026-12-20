# Madrid URB traffic detector 15-minute flow intensity uint16 development

## Outcome

Accepted `madrid_urb_traffic_detector_15min_intensity_u16` after one repair cycle.

The family holds the per-measurement-point road-traffic flow intensity (`intensidad`, vehicles per hour, native integer) at 15-minute integration. It covers the City of Madrid's urban (`tipo_elem = URB`) inductive-loop measurement points. One sample is one measurement point over one calendar month, in time order, with gaps left as gaps.

There is no Madrid traffic source and no per-detector road vehicle-flow family, locally or downstream. The nearest traffic families measure other quantities:
- `webtris_midas_motorway_15min_avg_speed_mph_u8`: mean speed.
- `opendata_bcn_trams_traffic_state_u8`: congestion state.
- `usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16`: loop occupancy scans.

Cycle 1 found two defects in April, and the repair fixes both:
- **Synchronized publisher constant fill.** Runs of 5–41 slots start at the same slot on 67–978 detectors. These rows are now dropped as missing, not filled.
- **Duplicate measurement points.** Pairs 4290/4291, 6531/10472 and 6567/6587 are now excluded under a new `duplicate` reason.

## Source and rights

- Source: Ayuntamiento de Madrid, *Tráfico. Histórico de datos del tráfico desde 2013*, CKAN package `208627-0-transporte-ptomedida-historico` on datos.madrid.es.
- Licence: CC BY 4.0. The package record has `license_id cc-by`, `isopen true`, author Ayuntamiento de Madrid. Each pinned resource record (208627-156/159/162) also carries `license_id cc-by`.
- Resources (one DEFLATE CSV member each, about 800 MB uncompressed):

| month | ZIP bytes | CKAN MD5 | SHA-256 |
|---|---:|---|---|
| 04-2026 | 93,580,595 | `838c1809469c9181aa9213bee619c3a3` | `d9dcd8ed…0476c` |
| 07-2026 | 94,916,310 | `4174bac7b0b74b836b443ff3e30db922` | `053a2306…b27e` |
| 10-2026 | 96,206,607 | `e6d5bfa658eb4c0c1ead2d14b413ee95` | `62ad3308…f6ed` |

- `download.sh` makes these checks on every run:
  - it re-checks the licence;
  - it checks the ZIP magic, a single-entry EOCD, and the pinned member name, CRC32 and sizes;
  - it requires the MD5 to equal the CKAN hash and does a full inflate.
- January 2026 (resource 208627-153) was dropped. The publisher imputed it: every row is flagged clean, coverage is 99.7 %, and gaps are filled with flat plateaus.

## Shape and conversion

- **Streaming and row selection.** Each CSV member is streamed with `zipfile` and never extracted. Only `tipo_elem = URB` rows are kept. C30 and M30 ring-road rows (a ×12 lattice and a different integration) are counted and skipped.
- **Row policy.** The build drops these rows: `error != N`, negative values, `periodo_integracion = 0`, and timestamps that are off-grid or outside the month. Duplicate `(id, fecha)` rows keep the first. Partial periods (`periodo` 1–14) are kept, because the source already normalizes them to veh/h. The 2026-10-25 DST merged rows (19,178, with `periodo` 16–30) are kept. In the realized months no URB row was malformed or flagged, so these drop rules act only as guards.
- **Synchronized fill (row level).** Runs of 5 or more identical non-zero slots that start where at least 50 detectors start one are dropped. This removes 19,572 rows at five April start slots (04-01 11:00 and 11:15, 04-09 20:45, 04-10 19:45 and 20:00), with 17,784 of them on emitted samples. July and October drop none.
- **Detector-month exclusions.** Rules apply in this order:
  - `integration_anomaly`: 1,073 April detectors with `periodo > 15` on 04-01..13 and values at about half scale;
  - `low_coverage`: under 90 % of slots;
  - `constant`;
  - `single_value_fill`: one value at 80 % or more;
  - `stuck_run`: 16 or more identical non-zero slots;
  - `dead_day`: 96 or more zero slots;
  - `spike`;
  - `duplicate`: 95 % or more slot-aligned equal to a lower id.
- **Output format.** Values are written as `array('H')` little-endian, one file per detector-month.

## Accepted output

| month | URB detectors | kept | anomaly | low cov. | stuck | dead | spike | fill | duplicate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 04-2026 | 4,379 | 3,068 | 1,073 | 184 | 42 | 1 | 8 | 1 | 2 |
| 07-2026 | 4,376 | 3,954 | 0 | 403 | 2 | 0 | 13 | 1 | 3 |
| 10-2026 | 4,389 | 3,918 | 0 | 455 | 0 | 0 | 13 | 1 | 2 |

- Primary samples: 10,940
- Primary values: 31,910,365
- Primary bytes: 63,820,730
- Sample length: 2,592 min, 2,950 median, 2,976 max (coverage of at least 0.90 of the month's slots)
- Values: max 5,845 veh/h, 1.30 % zeros, 4,213 distinct values; p50 = 156, p90 = 692, p99 = 1,621
- Non-zero values divisible by 2 / 4 / 12: 50.3 % / 29.5 % / 10.5 %, so there is no lattice
- Strict v2: OK. best_bf is 1.959 (top op `zl.delta_int`). The nearest family is `tr_ood:chesscom_blitz_plies_u16` at fdist 0.214; bike counts and RadNet CPM are at 0.24–0.26. There are no clones, sibling clones, fill warnings or interleave warnings.

Known residuals, disclosed in the README:
- Pair 5994/5995 is 88–93 % equal, below the 95 % rule (3 samples).
- Roughly 50 unsynchronized April constant runs of 10–13 slots may survive.
- There is no winter month.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I ran `verify.sh` myself and it exited 0. It is an independent csv/datetime re-derivation that byte-compares all 10,940 samples. It also re-derives the sync-fill slots and rows and the duplicate pairs (random-band LSH), and its guards pass (largest kept run-start cluster 11/10/11).
- **Local-only build.** `build.sh` and `verify.sh` have no network calls. The local ZIP SHA-256 values equal the manifest pins.
- **Bytes.** I decoded 8 random samples with `struct '<H'`; they show plausible diurnal profiles. I also built a global histogram and quantiles. The excess of 5 and 7 at low values comes from the source normalizing partial periods to veh/h, which is native arithmetic.
- **Independent near-duplicate scan.** I hashed sampled 8-gram shingles per month. Only the disclosed 5994/5995 pair stands out (29–43 % shared); every other pair shares at most 4 %.
- **Residual fill.** In full-coverage samples, zero runs of 4 or more slots are short (at most 19 slots), nocturnal and unsynchronized. Non-zero constant runs of 5 or more are rare.
- **Scale check.** For kept April detectors, the p75 ratio of days 1–13 to the rest of the month is unimodal (median 0.83, an Easter-week dip). There is no residual cluster at the excluded anomaly's ~0.4 scale.
- **Rights.** I read the downloaded CKAN `package_show.json`. Package and resource licences are `cc-by`. There are no credentials and no personal data.
- **Novelty.** The `novelty.py` terms search, a manual grep for the madrid and datos.madrid hosts across `datasets/`, the registry, the ledger and `transformer/source_data`, and the type/instrument/archive query (0/0/0) all came back negative. `--url` mode crashes on a corpus-side URL, so I used the host grep instead.
