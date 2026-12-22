# Sentinel-3A SLSTR L2 LST cloud_in cloud-test word uint16 development

## Outcome

Accepted `mpc_sentinel3_slstr_lst_flags_cloud_in_test_bitmask_u16`. Each sample is the producer-native `cloud_in` variable of one Sentinel-3A SLSTR SL_2_LST granule, taken from the granule's `flags_in.nc` ("Global flags for the 1km TIR grid, nadir view"). `cloud_in` is the per-pixel packed result word of the operational SLSTR cloud-screening tests: bit k is set when test k classified the pixel as cloudy.

SLSTR is new to the local and downstream corpora. The family is distinct from the existing 16-bit flag rasters (MODIS MOD09A1 surface-reflectance state, Pan-STARRS warp mask, HST WFC3 DQ). Strict v2 measured it STRONG: the nearest family is `tum_rgbd_depth_u16` at fdist 0.445, and the transformer gap is -10.6%.

The recipe went through one documentation-only repair cycle. Bit 12 is never observed, and the rule's bias towards ocean and coastal frames, plus the cause of the empty cells, were not stated. All are now documented accurately.

## Source and rights

- **Source:** the Microsoft Planetary Computer STAC collection `sentinel-3-slstr-lst-l2-netcdf`, with blobs under `sentinel3euwest.blob.core.windows.net/sentinel-3/SLSTR/SL_2_LST___/`. Access uses an anonymous short-lived SAS; there is no account or key.
- **Pins:** 288 exact items, `S3A_SL_2_LST_*_PS1_O_NT_004.SEN3/flags_in.nc`. These are ranks 1–3 of 96 (month, latitude band) cells, ranked by sha256(item id). Exact size and MD5 are pinned for each file (STAC `file:checksum` = Azure Content-MD5). The total is 320,574,859 bytes.
- **License:** the Copernicus Sentinel Data legal notice (Regulation (EU) No 377/2014, Delegated Regulation (EU) No 1159/2013). It gives free, full and open access with reproduction, distribution, communication to the public and adaptation. Attribution required: "Contains modified Copernicus Sentinel data 2023-2025". The MPC STAC `license: proprietary` field is not relied on.

## Shape and conversion

- **Natural record:** one 3-minute daytime granule, i.e. the full `cloud_in` raster of `[1200|1201|1202][1500]` uint16 words in row-major order.
- **Decode:** pure-stdlib HDF5 walk with `h5lite.py` (copied from the accepted OLCI LQSF recipe), then zlib inflate, 2-byte unshuffle and row assembly. Words are written unchanged, little-endian.
- **Flag table:** the 16-entry `flag_masks`/`flag_meanings` table is checked on every file:
  - bit 0 visible, bit 1 1.37_threshold
  - bits 2–5: 1.6/2.25 µm small and large histogram
  - bit 6 11_spatial_coherence, bit 7 gross_cloud, bit 8 thin_cirrus, bit 9 medium_high, bit 10 fog_low_stratus
  - bit 11 11_12_view_difference, bit 12 3.7_11_view_difference, bit 13 thermal_histogram
  - bits 14–15 spare
- **Per-granule rule (identical in build and verify):**
  - day bit 1024 of `confidence_in` on ≥ 99% of pixels
  - spare bits zero
  - modal share ≤ 0.75
  - ≥ 30 distinct words
  - ≥ 2% of words above 255
- **Cell choice:** each cell takes the rank-1 granule if it passes, else rank 2, else rank 3.
- **Effect of the rule:** it removes all-land frames, which carry only the land tests, and land frames dominated by clear pixels. Every kept frame therefore contains ocean or coastal pixels, and this bias is documented.

## Accepted output

- **Candidates:** 288 decoded. 40 rejected: 26 for having fewer than 30 distinct words, 14 for modal share above 0.75. 25 cells use a rank-2 or rank-3 backup.
- **Empty cells (4):** 2023-09/B1, 2024-06/B1, 2025-03/B3, 2025-04/B3. All three ranks of each are land-dominated.
- **Primary output:** 92 samples, 165,619,500 values, 331,239,000 bytes. Shapes are 1200×1500 (85), 1202×1500 (6) and 1201×1500 (1).
- **Per-sample statistics (min / median / max):**
  - distinct words: 30 / 66.5 / 211 (278 over the whole collection)
  - share of words above 255: 0.059 / 0.318 / 0.722
  - modal share: 0.122 / 0.327 / 0.730
  - zlib-6 ratio: 6.86 / 11.40 / 25.34
  - highest word: 2,496 to 8,252
- **Bit presence across the samples:**
  - bits 0, 1, 3, 5, 6, 7 and 8: 92
  - bit 11: 91
  - bit 13: 64
  - bits 2 and 4: 42
  - bits 9 and 10: 5
  - bit 12: 0
  - spare bits 14 and 15: 0
- **Baselines:** SL__LST.004.07.00 (4), 004.07.02 (54), 004.07.03 (24) and 004.08.00 (10), from IPF-SL-2 06.21–06.24. All have identical flag tables.
- **STAC metadata of kept frames:** land share 20.3–99.8% (median 49%), cloud cover 15.1–80.3%, centre latitude -48.6 to 56.2.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** `verify.sh` run by the judge: rc=0, 92 samples, 40 rejected.
- **Local build:** build.sh, verify.sh and the scripts contain no network calls. No SAS signature appears in any recipe or driver download log.
- **Independent decode:** for 6 random samples, the judge scanned the source `.nc` for zlib streams that inflate to the sample size and undid the 2-byte shuffle without the recipe's code. Each sample matched exactly one stream byte for byte. The other full-size stream has the day bit on 100% of pixels (`confidence_in`).
- **Statistics:** recomputed over all 92 samples with stdlib `array` and `Counter`. Distinct-word counts, modal words, highest words, bit presence, ocean-bit presence, shapes and baselines all match the index and the docs. All 92 sample hashes are distinct.
- **Rejections:** the breakdown was re-derived from `build_summary.json` and the download plan.
  - Distinct-word rejections: 20 of 26 are 100%-land frames with ≤ 16 words, and 2 are 2-word frames.
  - Modal-share rejections: the modal word is 0 in all 14, with STAC land 71–100% (13 at ≥ 83%).
- **License:** the judge fetched and read the Copernicus legal notice PDF.
- **Novelty:** the terms search plus a grep of manifests, registry and ledger find no other SLSTR recipe. `novelty.py --url` crashes on a pre-existing corpus URL ("Invalid IPv6 URL"), a tooling bug outside this recipe. The type and archive queries show no same-type recipe.
- **Precedent for flag words as primary:** MOD09A1 state u16, PS1 warp mask u16, HST WFC3 DQ u16, OLCI LQSF u32, JWST DQ u32.
- **Residual nit (not blocking):** the docs say all-land frames have "at most 16 words", but one 100%-land rejected frame has 18. The stated counts remain accurate.
