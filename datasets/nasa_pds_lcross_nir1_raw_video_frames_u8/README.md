# LCROSS Near-Infrared Camera 1 raw video frames (uint8)

Raw 8-bit frames from the NIR1 near-infrared camera (1.4–1.7 µm, InGaAs) on
NASA's LCROSS shepherding spacecraft (NASA Ames, 2009). The recipe takes them
from the PDS3 archive volume `LCRO_0001`, dataset
`LCROSS-E/L-NIR1-2-RAW-V1.0`, on the NASA PDS Imaging Node:

<https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001/>

Each sample is one complete video frame: 486 lines × 720 samples of
`MSB_UNSIGNED_INTEGER` 8-bit DN (349,920 values), written exactly as archived.

## What the bytes are

The 320 × 240 12-bit detector output was turned into an analog NTSC signal in
the camera. The spacecraft digitized that signal to a 720 × 486 RGB frame and
compressed it with a lossy wavelet codec for downlink. On the ground the frame
was decompressed, and the archive program kept the Red channel as this
single-band 8-bit `.IMG` (see `CATALOG/NIR1_RAW_DS.CAT`, which download.sh
fetches and pins). The frames therefore include the digitizer's
edge/blanking pixels (DN 0), which the archive does not clip. They also include
saturated and bloomed pixels from overexposure (PREIMPACT, IMPACT, EARTHLOOK)
and cosmic-ray hot pixels. Nothing is masked, rescaled or tiled.

## Selection

1. `INDEX/NIR1_RAW_INDEX.TAB` (1,987 rows, pinned by SHA-256).
2. Drop `TARGET_NAME = TEST_IMAGE`: 88 rows of camera ramps and all-high or
   all-low initialization frames, including all 46 QUICKLOOK rows. This leaves
   1,899 science frames (MOON 1,779, EARTH 120).
3. Sort by START_TIME and keep every 2nd frame (positions 0, 2, …): 950
   products. Phase counts: SWINGBY 152, EARTHLOOK1 25, MIRLOOK 32,
   EARTHLOOK2 35, PREIMPACT 592, IMPACT 114. Consecutive frames, a few seconds
   apart, are near-duplicates, which is why the recipe thins them. It never
   concatenates frames.
4. Exclusion rule, applied identically by build and verify: a frame is dropped
   if one DN value covers ≥ 80% of its pixels, if it has fewer than 8 distinct
   values, or if it is byte-identical to an earlier emitted frame. Dropped
   frames and their reasons are listed in
   `$DATA_DIR/filtered/<id>/ingest_stats.json`. On 24 probe frames spanning
   all phases, the largest single-value share was 47% (dark Earth-look
   frames), so few or no drops are expected.

Out of scope: NIR2 (the sibling camera, with an almost identical field of
view), VIS (colour context camera), MIR1/MIR2 (16-bit 160 × 120 thermal),
NSP/TLP (spectrometers and photometer), and every CAL product.

## Scripts

- `discover.py` regenerates `sources.tsv` from a local copy of the index and
  its label. It needs no network; the curl commands are documented inside it.
- `download.sh` does a liveness range GET, then fetches the pinned index,
  index label and dataset catalog (size + SHA-256), then re-derives the
  selection (`scripts/check_payload.py meta`). Next it fetches the 950
  `.LBL` + `.IMG` pairs with resumable curl, retries, and a 0.2 s pause after
  each transfer, so the request rate stays polite (~1,900 small files). It
  then validates every frame (`check_payload.py products`): exact size
  349,920, every label keyword as pinned and consistent with the index row,
  `LCROSS:NIR_ENHANCEMENT_MODE = OFF`, and pinned SHA-256 when present. It
  writes `SHA256SUMS`.
- The volume publishes no per-file checksums. After the first validated
  download, `scripts/freeze_checksums.py <download_dir> sources.tsv` copies
  `SHA256SUMS` into `sources.tsv`. From then on, download, build and verify
  enforce them.
- `build.sh` (`scripts/build.py`) works from local files only. It emits
  `samples/<id>/nir1_raw_dn_u8/<PRODUCT_ID>.u8` and
  `index/<id>/samples.jsonl`, whose per-frame metadata includes phase, target,
  OPR, integration time, gain, instrument temperature, min/max, distinct
  values, dominant fraction and SHA-256.
- `verify.sh` (`scripts/verify.py`) does not import the shared module. It
  re-parses the index as CSV and the labels with regexes, re-applies the
  exclusion rule, byte-compares every sample with its source `.IMG`, and
  checks the index fields and the manifest `sample_count` / `total_size_bytes`.

## Rights

The data are public NASA PDS mission data under the NASA SMD open scientific
data policy
(<https://science.nasa.gov/researchers/science-data/science-information-policy/>).
LCROSS was a NASA Ames mission, so the images are U.S. Government works. The
volume carries no explicit CC/PD text; rights rest on the same basis as the
accepted NASA PDS imaging recipes.

Citation: Colaprete, A., Lunar Crater Observation and Sensing Satellite Near
Infrared Camera 1 Raw Data V1.0, LCROSS-E/L-NIR1-2-RAW-V1.0, NASA Planetary
Data System, 2010.

## Realized output (build phase, 2026-12-24)

- 950 of 950 selected frames emitted, 0 excluded by the exclusion rule;
  332,424,000 bytes. Phase counts: SWINGBY 152, EARTHLOOK1 25, MIRLOOK 32,
  EARTHLOOK2 35, PREIMPACT 592, IMPACT 114.
- Per-frame dominant-value share: max 47.6%, median 9.6%. Distinct DN
  values: min 28, median 212. No byte-identical frames.
- SHA-256 for all 1,900 files (950 `.IMG` + 950 `.LBL`) were frozen into
  `sources.tsv` from the first validated download. They are our own pins,
  not upstream checksums. `check_payload.py products` then re-validated
  950 of 950 pinned frames.

## Novelty check

On the full 950-frame output, Strict v2 (`strict_v2.py gate`) returned
verdict OK, with no fill, interleave or sibling-clone warnings. best_bf was
4.27 (top op `zl.tokenize_numeric_sorted`). The nearest families, as fdist /
d_bf:
JunoCam perijove RGB lossless u8 (0.239 / 0.32), pangaea KCC LASM ice
microstructure (0.249 / 0.57), TR-OOD JunoCam (0.305 / 0.31), NOAA GMGSI
LW-IR mosaic (0.326 / 0.87), Voyager 2 ISS Saturn raw (0.331 / 0.44),
video_luma_y_u8 (0.363 / 0.28), RBA camera frames (0.394 / 0.45). All are
far above the clone thresholds (fdist < 0.15 and d_bf < 0.05).
(An author-phase run on only 24 probe frames had given nearest fdist 0.364.)
