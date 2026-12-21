# Sentinel-3A OLCI L2 LFR LQSF flag word, native uint32

`mpc_sentinel3_olci_lfr_lqsf_flag_word_u32` collects the `LQSF` raster from
twelve complete Sentinel-3A OLCI Level-2 land, full-resolution (OL_2_LFR)
granules, one per calendar month from 2025-12 to 2026-11. Each 3-minute
daytime land frame becomes one sample. The data comes from the Microsoft
Planetary Computer mirror of the ESA products.

## Material

- **Quantity:** `LQSF`, "Classification flags, quality and science flags for
  Land pixels". This is the per-pixel packed flag word of the OLCI land
  product. It is published as its own product member, `lqsf.nc`, as a
  CF flag variable.
- **Encoding (producer-native):** HDF5 little-endian `uint32` with 25
  `flag_masks` that occupy bits 0..24. The masks are listed in the file out
  of bit order: COASTLINE is 2^21, CLOUD_AMBIGUOUS 2^23 and CLOUD_MARGIN
  2^24. Bit table (bit 0 = LSB):

  | bit | flag | bit | flag | bit | flag |
  |---|---|---|---|---|---|
  | 0 | INVALID | 9 | HISOLZEN | 18 | GIFAPAR_CLASS_BRIGHT |
  | 1 | WATER | 10 | SATURATED | 19 | GIFAPAR_CLASS_INVAL_REC |
  | 2 | LAND | 11 | WV_FAIL | 20 | OTCI_BAD_IN |
  | 3 | CLOUD | 12 | GIFAPAR_FAIL | 21 | COASTLINE |
  | 4 | SNOW_ICE | 13 | OTCI_FAIL | 22 | OTCI_CLASS_CLSN |
  | 5 | INLAND_WATER | 14 | LRAYFAIL | 23 | CLOUD_AMBIGUOUS |
  | 6 | TIDAL | 15 | GIFAPAR_CLASS_BAD | 24 | CLOUD_MARGIN |
  | 7 | COSMETIC | 16 | GIFAPAR_CLASS_WS | | |
  | 8 | SUSPECT | 17 | GIFAPAR_CLASS_CSI | | |

  Bits 25..31 are unused. Build and verify assert they are zero. There is no
  `_FillValue`. Each word is kept whole, with no bit splitting, masking or
  remapping.
- **Sample:** one granule is the full `[rows][4865]` raster (rows = 4090 or
  4091, as stored), C order, little-endian, about 79.6 MB per sample. It is
  never tiled or cropped (collect, don't prepare).
- **Homogeneity:**
  - one variable (`LQSF`), one fixed 25-entry flag table, checked on every
    file
  - one platform (Sentinel-3A) and one producer (PS1)
  - one processor, `IPF-OL-2 06.21`
  - one timeliness (NT) and one FR geometry
  - Two processing baselines occur: `OL__L2L.003.00.01` (2025-12 to 2026-09
    items) and `.003.00.02` (2026-10 to 2026-11 items). Both run the same IPF
    version with the same flag table, and validation accepts only these two.
  - Sentinel-3B (`ESA` centre) and baseline-002 items are excluded.

## Why this is a published product word, not a helper mask

Protocol rule 5 treats masks attached to another primary as auxiliary. One
example is the Landsat QA_PIXEL glacier candidate, which was screened out.
LQSF has the standing of the accepted MOD09A1 `sur_refl_state_500m` family
instead:

- It is a separate member of the OL_2_LFR product (`lqsf.nc`, STAC asset
  `lqsf`, "Land quality and science flags"), with its own title "OLCI Level 2
  LAND Product, Classification, Quality and Science Flags Data Set".
- It carries the land product's **classification**: land, water, inland
  water, coastline, tidal zone, snow/ice, cloud, ambiguous cloud and cloud
  margin.
- It also carries the **science classes** of the two land retrievals: the
  GIFAPAR class (bad, water/snow, CSI, bright, invalid reconstruction) and the
  OTCI input/class flags.
- These values are not computable from the other product members, so the
  word is information in its own right.
- No other member of the product is emitted, and this recipe is not a slice
  of a recipe that already ingests GIFAPAR or OTCI.

The values carry no magnitude. They are a low-cardinality, run-heavy,
motif-rich raster in which bit fields of different meaning share one 32-bit
integer, the same kind of material as the 16-bit MOD09A1 state word. The
upper bytes are genuinely used. In probes, 19–96 % of words were ≥ 65536,
through CLOUD_MARGIN, CLOUD_AMBIGUOUS, COASTLINE, the GIFAPAR classes and the
OTCI flags, so this is not a hollow u16 in u32. The content rule enforces at
least 5 %.

## Selection (discover.sh, 2026-12-20)

`discover.sh` runs one STAC search per calendar month from 2025-12 to 2026-11
on `sentinel-3-olci-lfr-l2-netcdf`, with these filters:

- platform Sentinel-3A
- `sat:orbit_state` descending (the daytime half-orbit)
- `s3:land >= 50`
- `20 <= eo:cloud_cover <= 50`
- client-side: `s3:saline_water <= 5`, NT timeliness, an href ending
  `_PS1_O_NT_003.SEN3/lqsf.nc`, and lqsf `s3:shape [4090|4091, 4865]`

It ranks the eligible items by (`s3:land` descending, `eo:cloud_cover`
ascending, item id) and pins ranks 1 and 2. Between 25 and 339 items per
month were eligible. Discovery confirmed by HEAD request that blob
Content-Length and Content-MD5 match the STAC `file:size` and
`file:checksum`. 256 KiB header range reads confirmed the baseline,
processor, institution, shape, chunking, filters and flag table on all 24
files. The 24 files total 115,488,291 bytes and are pinned in `download.sh`.

**Why partly cloudy land rather than the highest land fraction.** The
screener proposed one S3A granule per month with the highest land fraction
and a modal share ≤ 0.70. In this catalogue `s3:land` and `eo:cloud_cover`
are complementary, so the top-land frames are cloud-free deserts. Two
probes (2026-01-02 and 2026-07-24, s3:land 96, cloud 0, Sahara) were
dominated by one word, `0x142004` (bright land, OTCI failure), covering
68 % and 75 % of the frame with only 27 and 53 distinct words. Requiring
20–50 % cloud brings the cloud, margin, ambiguous, snow and water classes and
vegetated-land retrieval classes into a land-dominant frame. Probes of the
pinned 2026-01 and 2026-07 rank-1 granules gave a modal share of 0.21 and
0.57, 73 and 139 distinct words, and 66 % and 19 % of words ≥ 65536.

## Content rule

The rule is identical in `build.sh` and `verify.sh` and is computed on the
stored uint32 words:

- modal-word share ≤ 0.70 (well under the gate's 80 % one-value warning)
- share of words ≥ 65536 ≥ 0.05
- at least 20 distinct words

For each month, the rank-1 granule becomes the sample if it passes. If it
fails, the rank-2 backup is used if it passes. Otherwise the month stays
empty. At least 11 of the 12 months must yield a sample. Rejected candidates
are listed in `filtered/<id>/build_summary.json` with their statistics. Any
word with bits 25..31 set is fatal.

Sizing: 12 × about 79.6 MB ≈ 955 MB, under the 1 GB cap. The total depends
only on the row counts (4090 or 4091 per granule), so it cannot exceed
12 × 79,612,860 = 955,354,320 bytes. The realized build (2026-12-20) kept
every rank-1 granule (no backup used): ten 4091-row and two 4090-row rasters
(2026-07, 2026-09), 238,822,850 words, `sample_count = 12`,
`total_size_bytes = 955291400`.

## Scripts

- `discover.sh` plus `scripts/select_granules.py`: metadata-only selection
  (STAC search and blob HEAD) that produced the pins.
- `download.sh`:
  1. Gets an anonymous Planetary Computer SAS (refreshed on retry, never
     logged).
  2. Runs resumable `curl -C -` with stall-based limits for each pinned
     `lqsf.nc`.
  3. Checks each file for exact size and MD5.
  4. Validates each file with `scripts/lqsf.py validate`: product_name,
     title, baseline, processor, institution, uint32 type, shape, chunking,
     shuffle+deflate, chunk count, and the exact `flag_masks` /
     `flag_meanings` table, plus the absence of fill/packing attributes.
- `build.sh`:
  1. Runs a synthetic self-test: a two-level v1 chunk B-tree with reversed
     leaves, shuffle(4)+deflate chunks, and edge chunks on both axes, checked
     byte-exact. The test also covers the filter-mask skip, missing-chunk and
     wrong-shuffle-size failures, and the content-rule boundaries.
  2. Decodes the files with `scripts/h5lite.py` (copied unchanged from the
     accepted OLCI WFR recipe) and `scripts/lqsf.py`.
  3. Writes `samples/<id>/olci_lfr_lqsf_flag_word_u32/<item_id>.bin` and
     `index/<id>/samples.jsonl`. Each index row holds the shape, modal word
     and share, distinct count, share of words ≥ 65536, per-bit counts,
     min/max word, baseline and sha256.
- `verify.sh`: `scripts/verify_lqsf.py` works on a second path:
  1. Looks up `LQSF` through the creation-order link index.
  2. Re-checks the flag table.
  3. Inflates every chunk with a streaming decompressor and compares each
     valid chunk row of the sample byte-lane by byte-lane against the
     *shuffled* planes. This is the inverse direction of the build's
     unshuffle.
  4. Recomputes the statistics through `memoryview.cast('I')`.
  5. Re-decodes rejected candidates to confirm they really fail the rule.
  6. Checks the index, the build summary and the manifest totals.

Pre-download validation on scratch copies of probe files covered:

- the synthetic self-test
- a cross-check against an independent scratch decoder on the 919-row
  2026-12-19 S3B granule and on a full 4090-row granule (byte-identical)
- a one-bit corruption, caught by verify
- an end-to-end build+verify in which a 0.75-modal Sahara rank-1 granule was
  correctly replaced by its backup

## Novelty

- The only local Sentinel-3 OLCI family is `mpc_sentinel3_olci_wfr_chl_oc4me_u8`.
  It uses a different product (WFR, the marine processor) and a different
  file (`chl_oc4me.nc`), and it stores 8-bit log-chlorophyll codes.
- The only local packed QA-word raster is
  `mpc_modis_mod09a1_sur_refl_state_500m_u16`, which is 16-bit and comes from
  a different instrument and flag semantics.
- No local 32-bit family is a packed flag raster. The downstream 32-bit
  flag-like families (CMS trigger/status bits) are per-object event tables,
  not spatially coherent rasters.
- Measured breadth: on the realized build (2026-12-20), `zlsim.py gate`
  (Strict v2) returned verdict OK, not redundant, with no fill, interleave or
  sibling-clone warnings. The nearest 32-bit neighbour was
  `tr_train:coco_panoptic_segment_id_u32` at feature distance 0.397 (threshold
  0.15). The family's own best compression ratio is about 60x, top operation
  `zl.delta_int`. The pooled mode share is 0.63.

## License

Copernicus Sentinel data legal notice (free, full and open; reproduction,
distribution and adaptation granted). Attribution: "Contains modified
Copernicus Sentinel data 2025-2026".
