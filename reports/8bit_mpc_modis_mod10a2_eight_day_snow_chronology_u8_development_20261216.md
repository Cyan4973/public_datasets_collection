# Terra MODIS MOD10A2 8-day snow chronology uint8 development

## Outcome

Accepted `mpc_modis_mod10a2_eight_day_snow_chronology_u8`. The recipe collects complete native-uint8 `Eight_Day_Snow_Cover` grids from Terra MOD10A2 Collection 6.1.

This family is distinct from the accepted `mpc_modis_mod10a1_ndsi_snow_cover_u8`:

- **MOD10A1 (accepted):** stores the daily NDSI x 100 (0-100) plus in-band class codes.
- **MOD10A2 (this recipe):** stores the producer's 8-day snow "chronobyte". Each bit records whether the daily input mapped the cell as snow on that day of the period (bit 0 = day 1 ... bit 7 = day 8). It uses the whole 0-255 lattice.

The two come from different product files. The MOD10A1 README already lists MOD10A2 as a separate family.

## Source and rights

- **Source:** Microsoft Planetary Computer COG mirror of NSIDC MOD10A2.061 (`modiseuwest/modis-061-cogs/MOD10A2/`), STAC collection `modis-10A2-061`.
- **Access:** the anonymous, short-lived read SAS signature from `planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs`. It is held in memory only and never logged.
- **Pinning:** 148 item IDs (with production timestamps) are pinned in `sources.tsv`, each with byte size and Azure Content-MD5. SHA-256 receipts are written at download time. Download total: 304,032,389 bytes.
- **Rights:**
  - The STAC collection says `proprietary`, with NSIDC as licensor.
  - NASA CMR's collection record for MOD10A2 v61 (NSIDC_CPRD) has UseConstraints: "These data are freely, openly, and fully available to use without restrictions, provided that you cite the data according to the recommended citation."
  - The manifest records CC0 per NASA Earthdata guidance, plus the required DOI citation (10.5067/MODIS/MOD10A2.061). This is the same basis as the accepted MOD10A1 sibling.

## Shape and conversion

Each natural record is one MOD10A2 granule tile-period: a complete 2400x2400 sinusoidal grid.

**Decode:**
- Pure-stdlib reader for classic little-endian TIFF IFD0: uint8, Deflate, predictor 1, 512x512 tiles, 25 tiles.
- Each tile is inflated with exact-length checks.
- The edge padding is cropped (2400 = 4x512 + 352) and the grid is written row-major (y, x).
- Overview IFDs are ignored. No bits are unpacked, counted or remapped.

**Header validation:** SHORTNAME MOD10A2, VERSIONID 61, Terra, granule ID, tile, period dates, 8 input days, DOI, long_name, units `bit`, the bit-order Key, `_FillValue` 0, valid_range 0..255.

**Fill:** 0 is both the declared fill and "snow not observed on any day". It is kept in place.

**Selection:** fixed, no ranking.
- Pool: every Terra item in rows v02-v04 for six periods 32 days apart (2023-11-01 to 2024-04-06), 360 items.
- Stage 1: overview zero fraction <= 0.40, giving 148 items. The threshold was set after inspecting the probe table to keep the output under 1 GB; this is disclosed.
- Stage 2: full-grid zero fraction <= 0.60, most common value < 80%, at least 32 distinct values.

## Accepted output

- **Pool:** 360 items. **Downloaded:** 148. **Kept:** 120. **Dropped:** 28, all for full-grid zero fraction (0.61-0.89).
- **Primary series:** 1 (`modis_mod10a2_eight_day_snow_chronology_u8`, uint8).
- **Samples:** 120 x 5,760,000 values = 691,200,000 bytes. Source bytes of the kept items: 273,309,863.
- **Scope:**
  - 30 tiles, h09-h14 (North America), h19-h21 (Europe), h21-h27 (Asia).
  - Per period: 19 / 15 / 17 / 27 / 26 / 16.
  - Per row: v02 39, v03 55, v04 26.
- **Per-sample statistics:**
  - Zero fraction 0.011-0.596 (median 0.29).
  - Most common value at most 59.6% of cells.
  - Distinct values 170-256 (median 256).
  - Every day bit is present in every sample.
- **Temporal variation:** between consecutive periods of the same tile, 48-99.5% of cells change.
- **Aggregate SHA-256** of the samples in index order: `7e8e1e7e5c44b186167cd94f2e311871f0e55bda287688b16a8af16056222d8a`.
- **Strict v2:** OK. Nearest family is local MOD10A1 NDSI at fdist 0.2307, d_bf 0.319, c_top3 0.322, not a clone. Best bf 4.73 via `zl.sparse_num`. Transformer gap -8.9%.

## Judge checks

- **Gate:** `gate.py` passes. The only warning is the `token` shell variable holding the anonymous SAS signature. A grep for `sig=` over logs, receipts, index and filtered output finds only the scrubber regex in download.sh.
- **Verify:** I re-ran `verify.sh` myself and it passed in 26.5 s. It uses an independent TIFF reader, re-derives the plan from the probe table, re-applies stage 2 to all 148 files, and requires byte-identical samples and matching statistics.
- **build.sh:** uses only local files and has no network calls.
- **Bytes:** I wrote my own stdlib decoder and decoded the 300x300 overview IFD of 4 source COGs.
  - Correlation with 8x8 block means of the built samples: 0.94-0.98. Transposed control: -0.11 to 0.39.
  - Row-to-row equality at tile seams matches the neighbouring rows, so assembly and crop are correct.
  - Histograms show coherent day-bit structure that shifts with the season, e.g. 120 = 01111000 dominant in an April tile.
- **Rights:** checked against the NASA CMR UseConstraints for the exact collection. The NSIDC and Earthdata pages return 403 to automated fetches.
- **Novelty:**
  - `novelty.py --terms` and `--type/--instrument/--archive` find no matches outside this candidate.
  - `--url` crashes with an unrelated `Invalid IPv6 URL` ValueError, so I grepped by hand: MOD10A2 appears only in the MOD10A1 README, as an excluded separate family.
- **Bitfield concern:** the chronobyte is MOD10A2's primary science SDS (Maximum_Snow_Extent is summarized from it), not QA or bookkeeping. Coded and class 8-bit rasters are accepted precedent: `noaa_ims_snow_ice_cover_u8`, `sentinel2_l2a_scene_classification_u8`, `modis_active_fire_mask_u8`.
- **Minor documentation nits (not blocking):**
  - The `select_plan.py` docstring mentions a nonexistent `scripts/rule.py`.
  - The builder's summary gave the dropped-zero range as 0.62-0.72; the actual range is 0.61-0.89. The recipe README does not state a range.
