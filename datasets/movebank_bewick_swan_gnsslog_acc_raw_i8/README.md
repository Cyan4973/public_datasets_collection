# movebank_bewick_swan_gnsslog_acc_raw_i8

Raw neck-collar accelerometer codes of the 10 wild Bewick's swans
(*Cygnus columbianus bewickii*) tagged in 2016. All wore madebytheo
GNSSlogGPRS v2.5 GPS-GPRS collars. The source is the Movebank Data Repository
package for Nuijten et al. (2020) *Less is more: on-board lossy compression of
accelerometer data increases biologging capacity*, J. Anim. Ecol. 89:237-247,
doi:10.5441/001/1.8ms7mm80. It is published under **CC0 1.0**.

## Source and license

- Package: https://datarepository.movebank.org/handle/10255/move.1017 (Movebank
  study 1030734949, "Biotelemetry of Bewick's swans").
- License: the DSpace item has `dc.rights` = "CC0 1.0 Universal" and
  `dc.rights.uri` = http://creativecommons.org/publicdomain/zero/1.0/. The
  package README says: "This data file is licensed by the Creative Commons Zero
  (CC0 1.0) license". `download.sh` re-checks both on every run.
- Files used (pinned by DSpace uuid, size and MD5):
  `Biotelemetry of Bewick's swans-acceleration.csv` (102,168,058 B),
  `-reference-data.csv` (1,681 B) and `README.txt` (14,197 B).
- Not downloaded: `accessory.csv`, which holds the on-board summary
  statistics, i.e. the lossy-compressed product the paper studies, and
  `gps.csv`.

## Why `accelerations-raw` holds raw samples

The paper's abstract says that "bouts of 2 s of both raw ACC data and summary
statistics were collected in parallel". The acceleration table holds the raw
bouts. Every row has axes `XYZ` and 20.0 Hz per axis, and carries 120 values:
40 per axis, interleaved X,Y,Z. Probes of 6,822 bursts (head and tail of the
file) found every value on the lattice `code × 0.0234375 g`, with
6 g / 256 per code. Codes ran from -128 to 127, and 236 to 249 distinct codes
occurred per swan. The 3-decimal rendering is inverted exactly:
`code = round(v / 0.0234375)` must satisfy
`format(code*0.0234375, '.3f') == token`. The rendering leaves residuals of up
to 0.021 LSB (for example 0.539 → 22.997), so the check uses exact string
equality, not a float tolerance. Any value off the lattice is fatal.

## Output

| series | content | samples |
|---|---|---|
| `swan_collar_acc_x_i8` | X axis (frame offset 0), mode ≈ -33 codes, wide spread | 10 (one per swan) |
| `swan_collar_acc_z_i8` | Z axis (frame offset 2), carries gravity (mode ≈ +43 ≈ 1 g) | 10 (one per swan) |

- Each sample holds all kept bursts of one swan, sorted by
  (timestamp, event-id), with that one axis taken out of the burst. The values
  are raw int8. Sample lengths are multiples of 40 and vary with tag lifetime.
- The Y axis is not emitted. It is the horizontal sibling of X (mode ≈ 0) and
  would be an intra-recipe clone candidate.
- Paths:
  `.data/samples/movebank_bewick_swan_gnsslog_acc_raw_i8/<series>/<animal>.bin`.
  The index is `.data/index/movebank_bewick_swan_gnsslog_acc_raw_i8/samples.jsonl`.
  Per-swan row and drop accounting goes to
  `.data/filtered/movebank_bewick_swan_gnsslog_acc_raw_i8/ingest_stats.json`.

## Filters and policies

- Kept rows: `visible=true`, `sensor-type=acceleration`, axes `XYZ`,
  frequency `20.0`, and exactly 120 values. Every other row is dropped and
  counted per swan. More than 1% dropped rows is fatal.
- Fatal: wrong field count, an individual not in reference-data, a tag/animal
  mismatch, a bad timestamp, a repeated event-id, or an off-lattice or
  malformed value.
- A burst that byte-for-byte repeats the previous timestamp is dropped and
  counted. Distinct bursts that share a timestamp are both kept.
- Each sample needs ≥ 1,000 values, ≥ 32 distinct codes and a mode share of
  ≤ 50%. All 10 swans must be present in both series.

## Scripts

- `download.sh`: item and bundle JSON (license, DOI, bitstream pins), the
  README and reference-data (size, MD5 and SHA-256 pinned), then a resumable
  fetch of the acceleration CSV (`curl -C -` with a speed-limit stall guard,
  no `--max-time`). It then checks the size, MD5, header line, and a full
  parse with the lattice check.
- `build.sh`: runs the synthetic self-test, then the build (csv module plus
  arithmetic lattice inversion).
- `verify.sh`: independent split-based parser with a 256-entry
  string-to-code table. It re-derives every byte and checks the index,
  sha256, min/max from the stored int8, distinct counts, clip counts and the
  floors.

## Realized scope (build 2026-12-24)

- 112,936 bursts kept, 0 dropped, 0 identical duplicates, 0 same-timestamp
  distinct bursts. Every row in the file is an XYZ / 20.0 Hz / 120-value burst.
- All 10 swans are present. The published file covers 2017-02-01 to 2017-05-31
  for every swan (234E ends 2017-05-30 11:00), so per-swan lengths differ only
  through missing bursts: 10,343 (229E) to 11,520 (232E) bursts, i.e. 413,720
  to 460,800 values per axis, median 456,740.
- 20 samples, 9,034,880 bytes (4,517,440 per series). Distinct codes per sample:
  X 240-253, Z 193-234. Mode share: X ≤ 2.3%, Z ≤ 6.7%. The clip codes
  -128/127 occur only a few dozen times per swan.
- The X-axis mode differs between swans (-34, 36, 4, ...) because collars sit
  rotated differently on the neck. Z always peaks at +38..+44 (≈ 1 g).

## Novelty

`movebank_greylag_eobs_acc_raw_u16` is the only other raw biologging
accelerometer recipe. It holds e-obs 12-bit codes, from a different study and
a different tag maker. At 8 bits, the nearest family by bytes is
`movebank_lotek_collar_activity_xy_u8`: firmware activity summaries over
5 minutes from wildebeest collars, not raw g samples. zlsim/Strict v2
(build 2026-12-24) returned verdict OK, with no redundant series and no
sibling clone. Nearest feature distances:

- X: Lotek activity fdist 0.297; librequake lightmap 0.362
  (d_bf 0.050, not a clone).
- Z: librequake lightmap 0.233 (d_bf 0.052, c_top3 0.059, not a clone);
  Lotek 0.316.

The Empatica E4 8-bit wrist families
(`physionet_wearable_exam_stress_e4_acc_i8`, downstream
`e4_wrist_acc_xyz_i8`) are not among the 10 nearest neighbours of either
series. Own best ratios: X 1.82, Z 2.02 (top op `zl.delta_int`).
