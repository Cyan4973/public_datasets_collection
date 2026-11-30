# Movebank Lotek WildCell collar activity uint8 development

## Outcome

Accepted `movebank_lotek_collar_activity_xy_u8` from the CC0 Movebank Data
Repository package "White-bearded wildebeest in Kenya"
(doi:10.5441/001/1.h0t27719, Stabach et al. 2020).

The family holds the on-board two-axis activity sensor output of Lotek WildCell
GPS collars. The firmware summarises each axis over every 5-minute interval
into an unsigned 0..255 value: X is forward/backward, Y is sideways. It is
distinct from the accepted `movebank_greylag_eobs_acc_raw_u16`, which has a
different manufacturer (e-obs), different material (raw 12-bit accelerometer
ADC bursts at 12 Hz) and a different width. Here the material is the firmware's
5-minute movement-intensity index, with no raw g samples. Novelty kind:
`new_quantity`. zlsim verdict: OK. The nearest family is
`zenodo_nakhlite_ebsd_band_contrast_slope_u8`, at distance 0.0816 with 18.6%
compression loss.

## Source and rights

- Source: Movebank Data Repository (DSpace 7) item
  `5b6706c8-e7e5-46e4-82ba-da5a82324298`, handle 10255/move.1095
- `accessory.csv`: 192,738,961 B, MD5 `65db4b9f755de53a784cabeb1a0f1cbb`,
  SHA-256 `8ece871785e4b608ab8b4507dcded18326d37e224c127a47ab4aaa8f29693a7f`
- `reference-data.csv`: 9,770 B (36 deployments, all Lotek WildCell GPS)
- `README.txt`: 13,782 B
- `gps.csv` (animal locations) is never fetched.
- License: CC0 1.0. DSpace `dc.rights` = "CC0 1.0 Universal" with the CC0 URI.
  The package README Terms of Use says "This data file is licensed by the
  Creative Commons Zero (CC0 1.0) license".

The README defines the field for this dataset: "THIS DATASET: Values are
activity X and activity Y, separated by ":". Activity values are provided by
Lotek collars and represent results summarized in 5-minute intervals."

## Shape and conversion

Each natural record is one collar deployment from `reference-data.csv`: its
accessory-measurement rows, matched by animal-id, tag-id and the deploy-on/off
window. Rows are ordered by (timestamp, event-id).

Each `tag-tech-spec` value must be two canonical decimal integers in 0..255.
Anything else is rejected, never rounded. Values are written as interleaved
uint8 X0 Y0 X1 Y1 ..., with no scaling, smoothing or gap filling. Timestamps,
ids and temperatures are not emitted.

Deployments are dropped when they have under 1,000 values, are all zero, have
a constant axis, have under 16 distinct values, or have a mode above 90%. The
same rules are re-derived in verify.

The source has no missing-value sentinel; missing intervals are simply absent
rows. Zero is the sensor's "no motion" reading, from resting animals.

The coyote/cougar package proposed by the scout is excluded. It mixes collar
generations, and its README uses only generic m/s^2 wording.

## Accepted output

- Source rows validated: 1,221,573, all valid accessory-measurement rows (0
  invalid, 0 other sensor types, 0 outside every window)
- Reference deployments: 36. Only 10 have activity rows; the other 26 have
  none (dropped as `under_1000_values`).
- Dropped as broken:
  - 30073 Nentepesi, `all_zero` (235,336 records of 0:0)
  - 30070 Sawani, `constant_axis` (67,448 records, X = 0 throughout)
- Primary samples: 8. Sites: Mara 2, Amboseli Basin 2, Athi-Kaputiei Plains 4.
  Records span 2010-05-26..2012-10-29.
- Records emitted: 918,789
- Primary values: 1,837,578. Primary bytes: 1,837,578.
- Sample size: minimum 40,024, median 229,932, maximum 425,954 values
- Per-sample zero share: 0.24..0.38, mode always 0. Distinct values per sample:
  163..251.
- Aggregate SHA-256 (ingest_stats):
  `2acee381dfce009de97f6ec62947289b0fb48701335c48a478643ccc1be6f019`

The manifest description and README intro say "2010-2013"; that is the
package's span. The realized records end on 2012-10-29, as the Realized-scope
section states.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run by the judge. "verify ok: rows=1221573 invalid_rows=0
  non_activity_rows=0 samples=8 values=1837578 median_values=229932.0". The
  verify parser is an independent split-based one; it re-derives every byte,
  the drops and the index fields. `build.sh` reads only local files (no curl or
  http).
- Bytes (stdlib, all 8 samples):
  - Values 1..5 never occur on either axis. This is a firmware dead band, native
    to the source.
  - X/Y correlation 0.77..0.95; lag-1 autocorrelation of X 0.78..0.87.
  - The Y axis runs larger than X (medians X 15..38, Y 18..59).
  - The longest identical-pair run is 33..316 records of 0:0 (rest periods).
  - No week-long dead-axis windows remain in the kept samples.
  - Source steps for tags 2840 and 30085: 300 s for about 98% of records, 600 s
    for about 2% (unfilled), and about 0.1% same-timestamp pairs. All timestamps
    sit on 5-minute boundaries.
- Rights:
  - Read `README.txt` Terms of Use and the item JSON (`dc.rights`, DOI) directly.
  - A grep of all scripts for credentials found none.
  - No personal data; animal locations are never fetched.
- Novelty:
  - `novelty.py --url` (DOI) matched only the shared DOI host and the e-obs
    greylag u16 family.
  - `--terms` lotek/wildcell/wildebeest matched no other recipe, registry row or
    downstream family.
  - `--type/--instrument/--archive`: 0/0/0.
  - Vocabulary: `animal_biologging_acceleration` exists only at 16 bits (raw).
- Population: a small DSpace search probe found two other "Lotek activity"
  packages; neither is the same quantity.
  - Ya Ha Tinda elk (move.489, CC0) packs per-GPS-fix Lotek axis activity counts
    with DOP inside `gps.csv`: a different cadence and collar line, in a
    location file.
  - Alberta elk (move.1067) is CC BY 4.0 and defines no activity X/Y field.

  This makes 8 samples the honest homogeneous population. The 10 deployments
  with activity rows are the recovered collars (auto-released or taken from
  carcasses), which explains the 10/36 coverage.
- Volume:
  - 1.84 MB is native per-record firmware output, not a local aggregate. The
    193 MB download is per-row text overhead, and no leaner anonymous CC0 source
    exists.
  - Comparable accepted 8-bit families are as small or smaller:
    `zenodo_mturk_fitbit_heartrate_u8` 3.6 MB/27 samples,
    `uci_mhealth_activity_state_u8` 1.2 MB/10, `statlog_landsat_satellite_u8`
    0.23 MB/8.
