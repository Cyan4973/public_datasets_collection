# Movebank Gray Hawk Ornitela per-fix raw magnetometer (int16 milli-units)

Source: Movebank Data Repository package **doi:10.5441/001/1.664** (handle 10255/move.3475), Stewart MT
2026, *Data from: Study "Multi-Scale Spatial and Movement Ecology of Gray Hawks in a Fragmented
Subtropical Landscape"*. It covers Gray Hawks (*Buteo plagiatus*) in the Lower Rio Grande Valley, Texas,
2020-2026, tracked with Ornitela OrniTrack-10 / OrniTrack-10E solar GPS-GSM backpack tags.

License: **CC0 1.0**. The item has `dc.rights = 'CC0 1.0 Universal'` and
`dc.rights.uri = http://creativecommons.org/publicdomain/zero/1.0/`. The README "Terms of Use" says: "As of
the time of publication, this data package is licensed by the Creative Commons Zero (CC0 1.0) license:
http://creativecommons.org/publicdomain/zero/1.0". Both are re-checked on every download, build and verify.

## What is collected

At every GPS fix an Ornitela tag also stores one raw magnetometer triplet (`mag:magnetic-field-raw-x/y/z`).
The schedule is nominally one fix every 30 minutes, stretched to 60 or 120 minutes when the battery is low.
Values are published with up to 3 decimals and are nominally gauss. Typical magnitudes of 0.4-1 match the
~0.47 G local field plus an uncalibrated per-tag hard-iron offset; the Movebank dictionary says "units: not
defined, may include an unknown offset". Each value is a single native snapshot, not resampled. It is the
projection of the geomagnetic field onto the tag axis, so it moves with the bird's heading and attitude.

- One sample = one deployment (tag-local-identifier x individual-local-identifier; 18 tags were redeployed
  on a second bird, and each deployment is its own record), in timestamp order.
- Two primary series, one per axis, each homogeneous and never interleaved:
  `ornitrack_gps_fix_mag_raw_{x,y}_milli_i16`. Both use the same row set. Z is parsed and used by the row
  filters and the degeneracy rule, but it is not emitted (see below).
- Conversion: the exact decimal token is multiplied by 1000 into an int16 (e.g. `'0.085'` -> 85,
  `'-0.1'` -> -100, `'1.301'` -> 1301). There is no calibration, offset removal or rounding. Tokens off the
  0.001 lattice are fatal, with one exception: 1,260 of 2,139,972 tokens (0.06%, mostly tags 200205,
  193734 and 193725) are published as float64 repr noise such as `'0.14400000000000002'`. These are
  accepted only when they have 4-20 decimals and lie within 1e-9 of a 0.001 lattice point. They are snapped
  to that point and counted, and more than 0.5% of tokens would be fatal.

The dataset id carries `_x_` because the card proposed X only. Y and Z come from the same rows at no extra
download cost. At build time, Strict v2 / zlsim flagged Z as a sibling clone of X (fdist 0.096, d_bf 0.013,
c_top3 0.043), so Z is not emitted. Y was not flagged and is kept. Its nearest library fdist is 0.284, and its
best OpenZL op is `range_pack`, against `tokenize_numeric_sorted` for X.

## Filters (all counted in `filtered/<id>/ingest_stats.json`)

1. Tag homogeneity: the reference data are joined on (tag-id, animal-id). Only Ornitela OrniTrack-10/10E
   deployments are kept: 61 of the 62. The Cellular Tracking Technologies ES420 deployment (Orange 6/Z) is
   dropped.
2. Only `sensor-type = gps` rows are used. In probes every row was gps with a triplet; any other sensor
   type is dropped and counted.
3. Rows are dropped when `visible != true`, when any of `algorithm-/manually-/import-marked-outlier` is true,
   or when a token is empty.
4. All-zero triplets are dropped. The SMS-transmitted duplicate rows carry `0.0,0.0,0.0` and are also
   invisible.
5. A triplet with any axis outside int16 is dropped, never clipped; more than 50 such rows is fatal. A ~1672 G
   value of this kind was seen in a sibling Ornitela study.
6. Rows outside the reference deploy-on..deploy-off window are dropped.
7. Each deployment is sorted by (timestamp, event-id). For a repeated timestamp the lowest event-id is kept,
   and conflicting duplicates are counted. Native-order inversions are counted too (the file is already
   grouped by deployment and time-ordered).
8. Deployments are excluded when they have fewer than 1,000 kept fixes, or when more than 20% of their
   steps are shorter than 600 s (a high-rate burst schedule is a different temporal regime), or when any axis
   has fewer than 50 distinct codes or one code holding 80% or more.

## Probe evidence (author phase, range requests)

- Four 2 MB mid-file ranges held 24,251 rows: all `gps`, all with a triplet; 30 rows were invisible (SMS
  duplicates with an all-zero triplet). Within a deployment the dt mode is 1800 s, with secondary 3600 and
  7200 s steps. Sub-600-s steps make up 0-1.3% per deployment.
- Per axis and deployment there are 550-1,450 distinct codes, and the mode share is under 0.8%. Ranges are
  about -1260..+2590 milli-units; one tag (223579 / Orange 5/Z) has a large X offset (+519..+2593).
- The build parser (csv + Decimal) and the verify parser (own splitter + integer arithmetic) agreed exactly
  on these rows.

## Scripts

- `download.sh` fetches the item and bundle JSON, the README and the reference CSV (size, MD5 and SHA-256
  pinned). It then fetches the 239,177,366-byte study CSV: resumable `curl -C -`, stall-bounded
  `--speed-limit/--speed-time`, no `--max-time`, published MD5 and size pinned, SHA-256 logged.
  `check-meta` validates the license, DOI and exact bitstream set. `check-csv` validates the pinned header,
  the first 20,000 rows and the reference composition (62 deployments, 61 OrniTrack).
- `build.sh` runs the synthetic self-test, then `check-meta`, then the build (csv.reader + Decimal).
- `verify.sh` re-parses independently with a quote-aware line splitter, integer string arithmetic and
  calendar.timegm, and applies the float-artifact rule in pure integer arithmetic. It re-derives the counters, exclusions, every sample byte and every index statistic. It
  rejects stray files and degenerate samples, and checks the manifest totals.

## Realized build

- 718,529 CSV rows. 3,729 come from the CTT ES420 deployment and are dropped. 1,476 are invisible (SMS
  duplicates). There are no outlier flags, no empty or all-zero visible triplets, no non-gps rows, no
  out-of-int16 values, no duplicate timestamps and no native-order inversions. 713,324 rows are kept before
  the deployment rules.
- 61 OrniTrack deployments. 9 are excluded, all for having fewer than 1,000 fixes (4-498). No deployment
  hit the high-rate rule (the maximum burst share among kept deployments is 18%) or the degeneracy rule.
- 52 deployments are kept (OrniTrack-10E x32, OrniTrack-10 x20), with 1,140 to 54,577 fixes each
  (median 10,025). 710,714 values per axis; 52 samples and 1,421,428 B per series; 2,842,856 B in total.
- Inter-fix steps: mostly 30 min, then 15 min, 60 min and 120 min. The median step per deployment is
  about 900 s (7 deployments), about 1,800 s (35) or about 3,600 s (10).
- Per sample there are 519-1,362 distinct codes, and the maximum mode share is 0.9%. Most values lie within
  about +-3,000 milli-units. Some features are kept as native values, not clipped: about 30 isolated spikes
  (for example tag 200945 / Orange 1/K reaching -14,796 and +14,153 on X), and one tag (191649 / Black 1/2)
  whose Y axis carries a constant hard-iron offset of +5,821..+6,703 across all its 2,196 fixes.

Download: 239,287,744 B in total (study CSV 239,177,366 B).
