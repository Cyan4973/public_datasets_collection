# movebank_lotek_collar_activity_xy_u8

Lotek WildCell GPS-collar dual-axis activity values of white-bearded
wildebeest in Kenya (2010-2013), from the CC0 Movebank Data Repository package
[doi:10.5441/001/1.h0t27719](https://doi.org/10.5441/001/1.h0t27719)
(Stabach et al. 2020, "White-bearded wildebeest in Kenya"). One uint8 sample
per collar deployment.

## Material

Each Lotek WildCell collar has an on-board two-axis activity sensor. The
firmware summarises it every 5 minutes into one value per axis: X
(forward/backward) and Y (sideways), each an unsigned integer 0..255. Movebank
publishes these values in the `accessory.csv` table. The `tag-tech-spec` column
holds the string `X:Y`, and `sensor-type` is `accessory-measurements`. The
package README defines this field for the dataset:

> THIS DATASET: Values are activity X and activity Y, separated by ":".
> Activity values are provided by Lotek collars and represent results
> summarized in 5-minute intervals.

`download.sh` checks this sentence on every run.

The reference table lists 36 deployments, one collar per animal: Mara (15),
Athi-Kaputiei Plains (12) and Amboseli Basin (9). All are tag-manufacturer
`Lotek`, tag-model `WildCell GPS`. So there is one instrument line, one
quantity and one 5-minute cadence.

### Scope decision: wildebeest only

The scout card also proposed the Idaho/Utah coyote and cougar package
(doi:10.5441/001/1.7d8301h2). It is not included, for two reasons:

- That package's README defines its `acceleration X/Y` columns with the generic
  Movebank wording, "Acceleration values provided by the tag ... units: m/s^2".
  It never documents them as Lotek 0..255 activity values.
- It mixes several collar generations: 16 deployments with model `N/A` from
  2004-2005, plus a GPS3300S and a GPS6000 from 2013-2015.

Mixing collar generations of undocumented scaling to gain samples would break
homogeneity, so this recipe stays with the single documented WildCell
population.

## Layout

- One series, `lotek_activity_xy_u8`. One sample per reference deployment
  (`d<ordinal>_tag<tag-id>_<animal-id>.bin`).
- Each sample holds the deployment's kept 5-minute records in
  (timestamp, event-id) order, written as interleaved bytes `X0 Y0 X1 Y1 ...`.
  Each `X:Y` record is one natural frame, and the interleaving keeps the two
  axes of one interval adjacent, as in the source row.
- No timestamps, ids or temperatures are emitted.

## Value distribution and zeros

Zero is the most common value. On the kept collars, 23-38% of values per axis
are zero (range probes in the author phase found 15-49% per chunk). Wildebeest spend long periods
resting, and the firmware reports 0 when the sensor detects no motion in the
interval. The zero share is a property of the material, not fill: the source
has no missing-value sentinel, and missing intervals are simply absent rows.

Some collars are broken:

- Collar 30073 (Nentepesi) reports `0:0` for its whole deployment.
- Some collars have a dead X axis for part of their life. One probe of collar
  30070 showed 100% zero X while Y varied.

Deployment-level drops, applied identically in `build.sh` and `verify.sh`:

- fewer than 1,000 values
- all values zero
- either axis constant over the whole deployment
- fewer than 16 distinct values
- one value above 90% of the sample

Partially dead axes inside an otherwise working deployment are kept as
published. Per-sample `zero_share`, `zero_share_x`, `zero_share_y`,
`mode_share` and `mode_value` are recorded in the index and the build log.

## Row rules

- **Kept:** 10 fields, the study name, a numeric event-id, a valid timestamp,
  `visible=true`, `sensor-type=accessory-measurements`, and `tag-tech-spec` made
  of two canonical decimal integers `X:Y`, each in 0..255.
- **Dropped and counted (not errors):** rows with an empty spec or another
  sensor type. They are never zero-filled.
- **Dropped and counted, fatal above 1% of rows:** malformed specs (`12:`,
  `07:3`, `15.0:3`), out-of-range specs (`256:3`) and structurally invalid rows.
- **Dropped and counted:** rows with `visible=false`, and rows outside every
  deployment window.
- **Duplicates:** about 0.1% of records share a timestamp with the previous
  one. They have distinct event-ids, typically a `0:0` record followed by a
  non-zero one at a `:05` minute. Both are kept in event-id order and counted
  per sample. A repeated event-id is fatal.
- **Gaps:** gaps are not filled. `non_300s_steps` counts them per sample.

## Scripts

- `download.sh` fetches four resources and checks each one:
  - item and bundle JSON: CC0 `dc.rights`, DOI, pinned uuids, sizes and MD5s
  - `README.txt`: pinned, CC0 text and the activity definition present
  - `reference-data.csv`: pinned, 36 Lotek WildCell rows
  - `accessory.csv`: 192,738,961 bytes, resumable, published MD5 and pinned
    SHA-256, then a full structural scan

  It never fetches `gps.csv`.
- `build.sh` runs the synthetic self-test, then the build.
- `verify.sh` re-parses `accessory.csv` with an independent split-based parser
  and re-derives assignment, drops, every sample byte and the index statistics.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/movebank_lotek_collar_activity_xy_u8/`.

## Realized scope

The first build (2026-11-30) found much less than the author phase expected:

- `accessory.csv` has 1,221,573 rows. All of them are valid
  `accessory-measurements` rows, with 0 malformed, 0 other sensor types,
  0 `visible=false` and 0 outside every window.
- These rows come from only **10 of the 36** reference deployments. The other
  26 collars have no activity records in the package (their GPS fixes are in
  `gps.csv`, which is not used). They are dropped as `under_1000_values` with
  0 records.
- Collar 30073 (Nentepesi, 235,336 records, constant `0:0`) is dropped as
  `all_zero`.
- Collar 30070 (Sawani, 67,448 records, X = 0 for the whole deployment) is
  dropped as `constant_axis`.

| sample | values | zero X | zero Y | distinct | max |
|---|---:|---:|---:|---:|---:|
| d04_tag2835_Motorogi | 103,050 | 0.32 | 0.30 | 163 | 212 |
| d08_tag2830_Naiba | 47,010 | 0.34 | 0.31 | 181 | 232 |
| d20_tag30076_Nenkitirua | 425,954 | 0.38 | 0.36 | 247 | 255 |
| d22_tag30085_Lengaruani | 345,460 | 0.38 | 0.38 | 251 | 255 |
| d25_tag2840_Sotua | 188,470 | 0.28 | 0.29 | 249 | 255 |
| d28_tag30086_NeMpaash | 271,394 | 0.26 | 0.25 | 249 | 255 |
| d29_tag30068_OleNagol | 40,024 | 0.23 | 0.25 | 196 | 248 |
| d31_tag30072_Paita | 416,216 | 0.28 | 0.28 | 229 | 255 |

The kept collars cover all three sites: Mara (2835, 2830; 2010), Amboseli
Basin (30076, 30085; 2010-2012) and Athi-Kaputiei Plains (2840, 30086, 30068,
30072; 2010-2012). All are WildCell GPS collars deployed in 2010.

Totals: 8 samples, 918,789 records, 1,837,578 bytes. The median sample has
229,932 values. The overall zero share is 0.32, and 0 is the mode of every
sample. There are 846 same-timestamp records (0.09%).

This is a small absolute volume (1.8 MB) behind a 193 MB CSV, but it is the
whole CC0 population of this sensor in the package. The CSV is mostly
per-row text overhead: ids, timestamps and the study name repeated on every
row. There is no leaner source and no field projection on the repository side.

## License

CC0 1.0 (DSpace `dc.rights = "CC0 1.0 Universal"`; README Terms of Use). Cite:
Stabach JA, Hughey L, Reid RS, Worden JS, Leimgruber P, Boone RB (2020). Data
from: Comparison of movement strategies of three populations of white-bearded
wildebeest. Movebank Data Repository. doi:10.5441/001/1.h0t27719.
