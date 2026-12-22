# Sentinel-3A SLSTR L2 LST `cloud_in` cloud-test word, native uint16

`mpc_sentinel3_slstr_lst_flags_cloud_in_test_bitmask_u16` collects the
`cloud_in` raster from 92 complete Sentinel-3A SLSTR Level-2 land surface
temperature (SL_2_LST) granules. There is at most one daytime 3-minute frame
per (calendar month, latitude band) cell (92 of 96 cells filled), over 24 months (2023-07 to 2025-06) and
four 30° bands between 60° S and 60° N. The data comes from the Microsoft
Planetary Computer mirror of the ESA products.

## Material

- **Quantity:** `cloud_in`, the per-pixel result word of the operational SLSTR
  cloud-screening tests on the 1 km nadir thermal-infrared grid. It is
  published in the product's "Global flags" member `flags_in.nc` as a CF flag
  variable. Bit k is set when test k classified the pixel as cloudy; 0 means
  no test fired.
- **Encoding (producer-native):** HDF5 little-endian `uint16`, one
  whole-array chunk, shuffle (2-byte) + deflate. There is no `_FillValue`,
  `scale_factor` or `add_offset`. The file's `flag_masks` are 1, 2, 4, …,
  32768 and the `flag_meanings` are:

  | bit | test | bit | test |
  |---|---|---|---|
  | 0 | visible | 8 | thin_cirrus |
  | 1 | 1.37_threshold | 9 | medium_high |
  | 2 | 1.6_small_histogram | 10 | fog_low_stratus |
  | 3 | 1.6_large_histogram | 11 | 11_12_view_difference |
  | 4 | 2.25_small_histogram | 12 | 3.7_11_view_difference |
  | 5 | 2.25_large_histogram | 13 | thermal_histogram |
  | 6 | 11_spatial_coherence | 14 | spare |
  | 7 | gross_cloud | 15 | spare |

  Build and verify check this table byte for byte on every file. The spare
  bits must be zero. Each word is kept whole, with no bit splitting, masking
  or remapping.
- **Sample:** one granule is the full `[rows][1500]` raster (rows = 1200,
  1201 or 1202, as stored), C order, little-endian, about 3.6 MB. It is never
  tiled or cropped.
- **Homogeneity:**
  - one variable (`cloud_in`) with one fixed 16-entry flag table
  - one platform (Sentinel-3A), one processing centre (`PS1`), one timeliness
    (NT), one product baseline family (`_004`, `processing_baseline`
    `SL__LST.004.xx.xx`)
  - The 92 kept granules span four sub-baselines: `SL__LST.004.07.00` (4),
    `.004.07.02` (54), `.004.07.03` (24) and `.004.08.00` (10), with
    IPF-SL-2 06.21–06.24. All carry the identical 16-entry
    `flag_masks`/`flag_meanings` table (checked by download and verify). The
    realized set is listed in `build_summary.json`.
  - Daytime only. Night granules leave bits 0–5 (the visible/SWIR tests)
    permanently zero, which is a different regime. They are excluded by
    `sat:orbit_state = descending` together with a per-granule check that the
    `confidence_in` `day` bit (1024) is set on ≥ 99 % of pixels.
  - Sentinel-3B (`PS2`/`ESA` centres), the `_005` reprocessing (2026) and the
    `_003` baseline are excluded.

## Why this is a published product word, not a helper mask

Protocol rule 5 treats masks attached to another primary as auxiliary. One
example is the Landsat QA_PIXEL glacier candidate, which was screened out.
`cloud_in` differs from that case:

- It is the stand-alone output of SLSTR cloud screening, in its own product
  member (`flags_in.nc`, STAC asset `slstr-flags-in`, "Global flags for the
  1km TIR grid, nadir view"). The LST member is not fetched or emitted, so
  this is not a QA layer that rides along with an emitted measurement.
- The value records which of the 14 defined physical
  threshold/histogram/coherence tests fired at each pixel. The information is
  not computable from any other emitted series.
- It is far more combinatorial than a QA class mask. Over the 92 kept samples
  it has 30–211 distinct words per sample (278 overall) and 5.9–72 % of words
  above 255, and zlib-6 ratios of 6.9–25.3. Bits 0–11 and 13 are observed;
  bit 12 (3.7_11_view_difference) is never set, and bits 9 (medium_high) and
  10 (fog_low_stratus) appear in only 5 samples. The high byte is carried
  mainly by bits 8 (thin_cirrus, all 92 samples), 11 (11_12_view_difference,
  91) and 13 (thermal_histogram, 64), so this is not a hollow u8 in u16.
- The test set depends on the surface type (the `confidence_in` surface
  bits). Over land and inland water `cloud_in` carries only the land tests:
  bits 0, 1, 7, 8, plus 3 and 5 in some frames (2 and 4 near coasts). Bits 6
  (11_spatial_coherence), 11 (11_12_view_difference) and 13
  (thermal_histogram) appear only on ocean pixels.

Only `cloud_in` is emitted. `confidence_in` (surface class / day / twilight /
summary bits) is decoded solely to test the day bit. `bayes_in` (two
distinct values in probes), `pointing_in` (all zero) and the
`probability_cloud_*_in` variables are not emitted, not even as auxiliary
series.

## Selection (discover.sh, 2026-12-22)

For each calendar month from 2023-07 to 2025-06, `discover.sh` runs one STAC
search on `sentinel-3-slstr-lst-l2-netcdf` with these filters:

- platform Sentinel-3A
- `sat:orbit_state` descending (the 10:00 LTDN daytime half-orbit)
- `15 <= eo:cloud_cover <= 85`
- bbox latitude −62..62
- client-side: NT timeliness, an href ending `_PS1_O_NT_004.SEN3/flags_in.nc`,
  and flags_in `s3:shape [1200|1201|1202, 1500]`, which drops the short
  end-of-dump frames (about 794 rows)

The bbox-centre latitude assigns the band: B0 [−60, −30), B1 [−30, 0),
B2 [0, 30), B3 [30, 60). Within each of the 96 cells the eligible items
(9–244 per cell) are ranked by `sha256(item_id)`. This is a fixed
pseudo-random order, so picks spread over days, orbits, land/ocean surfaces
and cloud fractions instead of clustering at one extreme. Ranks 1–3 are
pinned. B0 is mostly Southern Ocean and is the thinnest band.

HEAD requests confirmed that the blob Content-Length and Content-MD5 match
the STAC `file:size` and `file:checksum` for all 288 files. The pinned files
total 320,574,859 bytes; the rank-1 files alone are 105.7 MB. Selected rank-1
granules have cloud cover 15.5–80.3 % (median 31 %) and a median STAC land
share of 64 %.

## Per-granule rule

The rule is identical in `build.sh` and `verify.sh`:

- `confidence_in` day bit on ≥ 99 % of pixels
- `cloud_in` spare bits 14/15 zero
- modal-word share ≤ 0.75 (under the gate's 80 % one-value warning)
- ≥ 30 distinct words
- share of words > 255 ≥ 0.02

For each cell, the rank-1 granule becomes the sample if it passes, else
rank 2, else rank 3. Otherwise the cell stays empty. At least 84 of the 96
cells must yield a sample. Rejected candidates and their statistics are
listed in `filtered/<id>/build_summary.json`.

What the rule removes in practice:

- The ≥ 30 distinct-word floor excludes **all-land frames**. Their `cloud_in`
  holds only the land tests (bits 0, 1, 7, 8), which allows at most 16
  words. In this build 20 of the 26 distinct-word rejections are 100 %-land
  frames with 16 or fewer words. Two more are degenerate frames where only
  bit 0 fires (2 words), and the rest have 12–24 words.
- The modal-share cap (14 rejections) removes land-dominated frames with a
  dominant clear word (modal word 0 in all 14; STAC land 71–100 %, 13 of 14
  at ≥ 83 %).
- As a result **every kept frame contains ocean or coastal pixels**: all 92
  carry bit 6 or bit 11, which are ocean-only tests. STAC land share runs from
  20.3 to 99.8 % (median 49 %). The collection is biased away from all-land
  frames, toward frames with ocean, coastal or mixed surfaces.

Sizing: at most 96 × 1202 × 1500 × 2 = 346,176,000 bytes. The manifest totals
are set from the realized build.

### Realized build (2026-12-22)

- 92 samples, 331,239,000 bytes, 165,619,500 uint16 values; shapes 1200×1500
  (85), 1202×1500 (6), 1201×1500 (1).
- 288 files decoded; 40 candidates rejected (26 for < 30 distinct words,
  14 for modal share > 0.75); 25 cells use a rank-2 or rank-3 backup. The
  distinct-word rejections are mostly all-land frames limited to the land
  tests (20 of 26 are 100 %-land with ≤ 16 words; 2 are bit-0-only frames);
  the modal-share rejections are land-dominated frames with a dominant clear
  word (STAC land 71–100 %, 13 of 14 at ≥ 83 %).
- Empty cells (all three ranks fail): 2023-09/B1, 2024-06/B1, 2025-03/B3,
  2025-04/B3. All three ranks of each are land-dominated (STAC land
  71–100 %). Eight of the 12 failed the distinct-word floor (all-land frames
  limited to the land tests, 12–24 words). The other four failed the
  modal-share cap, with a dominant clear word: three have 53–57 words and
  modal share 0.81–0.90, and one has 8 words and modal share 0.99.
- Every kept frame contains ocean or coastal pixels (all 92 carry bit 6 or
  11); STAC land share 20.3 .. 99.8 % (median 49 %).
- Bit presence over the 92 samples: bits 0, 1, 3, 5, 6, 7, 8 in 92; bit 11
  in 91; bit 13 in 64; bits 2, 4 in 42; bits 9, 10 in 5; bit 12 in 0; spare
  bits 14/15 in 0. Distinct words over the whole collection: 278.
- Processing baselines: SL__LST.004.07.00 (4), 004.07.02 (54), 004.07.03
  (24), 004.08.00 (10); IPF-SL-2 06.21 .. 06.24. All files carry the same
  16-entry `flag_masks`/`flag_meanings` (checked by download and verify).
- Day share (confidence_in bit 1024) is 1.0000 on every kept granule.
- Per-sample statistics (min / median / max): distinct words 30 / 67 / 211;
  share of words > 255 (high byte non-zero) 0.059 / 0.318 / 0.722; modal
  share 0.122 / 0.333 / 0.730; zlib-6 ratio 6.9 / 11.4 / 25.3; max word
  2496 .. 8252 (bit 13, thermal histogram, fires in most frames); spare
  bits never set. Modal word is 0 (clear) in 71 samples, otherwise e.g.
  2498, 64, 1, 192, 256.
- STAC cloud cover 15.1 .. 80.3 % (median 31 %), land share 20 .. 99.8 %,
  centre latitude -48.6 .. 56.2.

Each index row records, as evidence for the material question:
- the distinct-word count, modal word and share
- the high-byte share (words > 255) and per-bit counts
- min/max word and the zlib-6 ratio
- the day share
- baseline/processor, STAC cloud/land/centre latitude, and sha256

## Scripts

- `discover.sh` plus `scripts/select_granules.py`: metadata-only selection
  (STAC search and blob HEAD) that produced the pins.
- `download.sh`:
  1. Gets an anonymous Planetary Computer SAS and refreshes it every 15
     minutes and on each retry. The SAS is never logged.
  2. Runs resumable `curl -C -` with stall-based limits for each pinned
     `flags_in.nc`.
  3. Checks the HDF5 signature, the exact size and the MD5.
  4. Runs `scripts/slstr_cloud.py validate`: product name, baseline,
     processor, institution, the uint16 type, shape, chunking, shuffle+deflate
     and chunk count of `cloud_in` and `confidence_in`, both flag tables, and
     the absence of fill/packing attributes.
- `build.sh`:
  1. Runs a synthetic self-test: a two-level v1 B-tree with reversed leaves
     and edge chunks, plus a single whole-array chunk, both
     shuffle(2)+deflate and checked byte-exact. It also covers the filter-mask
     skip, missing-chunk and wrong-shuffle-size failures, and the rule
     boundaries.
  2. Decodes the files with `scripts/h5lite.py` (copied unchanged from the
     accepted OLCI LQSF recipe) and `scripts/slstr_cloud.py`.
  3. Writes `samples/<id>/slstr_lst_cloud_in_u16/<item_id>.bin` and
     `index/<id>/samples.jsonl`.
- `verify.sh`: `scripts/verify_cloud.py` works on a second path:
  1. Looks up the variables through the creation-order link index.
  2. Re-checks both flag tables.
  3. Inflates with a streaming decompressor and compares each sample row
     byte-lane by byte-lane against the *shuffled* planes.
  4. Re-derives the day share through strided memoryview decoding.
  5. Recomputes the statistics and the zlib ratio.
  6. Re-decodes rejected candidates to confirm they fail the rule.
  7. Checks the index, the build summary and the manifest totals.

Pre-download validation, on scratch copies of 9 probe files (3 cells × 3
ranks):

- the self-test passed
- validate passed on all 9 files
- an end-to-end build+verify kept 2 rank-1 granules and 1 rank-2 backup; the
  2024-04/B2 rank-1 Sahel frame was rejected with a modal-zero share of 0.771
- a one-bit corruption of a sample was caught by verify

## Novelty

- SLSTR is new to the corpus: `novelty.py` term search for `slstr` and
  `cloud_in` finds no recipe, registry entry or downstream family.
- The local Sentinel-3 families are OLCI WFR chl (u8), OLCI LFR LQSF (u32)
  and SRAL (u16 waveforms, i32 elevations); none is an SLSTR cloud-test word.
- The nearest local 16-bit flag rasters are
  `mpc_modis_mod09a1_sur_refl_state_500m_u16` (MODIS surface-reflectance QA
  state: cloud state, shadow, land/water, aerosol, cirrus, snow fields as
  multi-bit enumerations) and `ps1_gpc1_ipp_warp_mask_bitfield_u16`
  (Pan-STARRS detector/warp mask bits). `cloud_in` is a different bit
  semantics: independent single-bit test outcomes with strong co-firing
  structure. Whether its bytes are distinct enough is left to the Strict v2
  gate, so no claim is made beyond the measured statistics above.

## License

Copernicus Sentinel data legal notice
(<https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice>):
free, full and open access, with reproduction, distribution, communication to
the public and adaptation granted under Regulation (EU) No 377/2014 and
Delegated Regulation (EU) No 1159/2013. The Planetary Computer STAC
collection's `license` field reads `proprietary` without a link. It is not
the grant: the files are unmodified ESA Copernicus products covered by the
legal notice, the same evidence chain as the three accepted MPC Sentinel-3
recipes. Attribution: "Contains modified Copernicus Sentinel data 2023-2025".
