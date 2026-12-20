# USGS LCMAP CONUS v1.3 SCSTAB spectral stability period uint16 development

## Outcome

Accepted `usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16`. This is the USGS LCMAP CONUS Collection 1.3 Spectral Stability Period (SCSTAB) layer for product year 2021. For each 30 m pixel it gives the number of days the pixel has been in its current CCDC spectral state as of 2021-07-01. Each sample is one complete 5000x5000 Landsat ARD tile, emitted as native little-endian uint16.

The quantity is new to the corpus: a per-pixel time-since-change from continuous change detection. Values sit on a lattice of Landsat acquisition dates. Undisturbed pixels form large plateaus near the full 1982–2021 record, and recently changed pixels (crop rotation, harvest, fire, development) take short values. Existing geo rasters are class codes, smooth indices or physical fields. Novelty kind: `new_quantity`. Geo product rasters are an existing modality, so this is not `new_modality`.

## Source and rights

- Source: Microsoft Planetary Computer collection `usgs-lcmap-conus-v13`, blob container `landcoverdata/lcmap`, mirroring USGS EROS LCMAP CONUS v1.3 (DOI 10.5066/P9C46NG0), released August 2022 for 1985–2021.
- Access: public container read with the anonymous short-lived SAS token from `/api/sas/v1/token/landcoverdata/lcmap`, requested at run time. No account or key; the same pattern is already accepted for the `mpc_*` recipes.
- Download: 18 pinned SCSTAB COGs, 573,596,643 bytes, with Content-Length and Content-MD5 pinned per file and SHA-256 receipts written.
- License: US Government (USGS) work, public domain. The per-product FGDC metadata declares `<accconst>none</accconst>` and `<useconst>none</useconst>`. The STAC collection names USGS as producer, processor and licensor and cites the same DOI. Its generic STAC `license` field reads `proprietary` with no link, which is the Planetary Computer default also seen on accepted `mpc_*` recipes. The grant relied on is the FGDC constraints plus USGS public-domain status.

## Shape and conversion

- Natural record: one complete LCMAP ARD tile raster, 5000x5000 pixels (150 km x 150 km), 25,000,000 values. Not sub-tiled.
- Decoding: pure stdlib. Classic little-endian TIFF IFD0 is strictly checked: 5000x5000, BPS 16, SampleFormat 1, Deflate, Predictor 1, 512x512 tiles, 100 entries, 'AEA WGS 84' citation, 30 m scale, tie point equal to the ARD tile origin. Tiles are inflated with exact-length checks, the 120-pixel overhang is cropped, and the grid is written row-major north→south, west→east. No rescaling, masking, remapping or resampling. Overviews are ignored.
- Missing values: no nodata tag, and all tiles have full square footprints, so there is no outside-area fill. Value 0 lies below the FGDC rdommin of 1 and is undocumented. It is kept in place and counted, and a per-tile share above 0.01 is fatal. Values above 14,426 days (1982-01-01 → 2021-07-01) are fatal.
- Tile selection: STAC 2021 returned 422 items, 306 with full square footprints. 38 were screened on three full-resolution blocks each; three plateau-dominated tiles (screen mode share 0.64–0.72) were excluded. 18 tiles were pinned across 11 land-use regions: Corn Belt, Plains, southern Plains/NM, Great Basin, northern Rockies, Pacific Northwest, Southwest, eastern forest, Southeast, Mississippi Delta, Central Valley.

## Accepted output

- Primary series: `lcmap_conus_v13_scstab_2021_days_u16`
- Samples: 18
- Values per sample: 25,000,000
- Primary values: 450,000,000
- Primary bytes: 900,000,000
- Value range: 0–14,426 days
- Distinct values per tile: 1,762–3,415
- Mode share per tile: 0.052–0.507; the highest is 009007, Great Basin, on 13,543 days = 1984-06-02
- Share below 3,650 days per tile: 0.018–0.801; overall 0.272
- Zero share per tile: 0–0.00013; overall 0.000014
- Pixels on the 14,426-day bound: 101, across 4 tiles (85 in 002006)

## Judge checks

- `gate.py`: PASS with no warnings. 450,000,000 values, 900,000,000 bytes, median 25,000,000, width 16.
- `verify.sh` run independently: exit 0 (32 s). All 18 tiles were re-decoded byte-identical by the separate reader; index statistics were recomputed and matched; origins, regions and totals all agree.
- Bytes: histograms and seams were inspected on all 18 samples with stdlib `array`.
  - Top values convert to real Landsat acquisition dates, for example 14108 → 1982-11-15 and 13556 → 1984-05-20. Short values 9–33 and 297–313 map to June 2021 and August 2020.
  - Mean neighbour differences across tile seams and at the cropped edge match in-tile values, so there is no misplacement.
  - Zeros are rare and spatially clustered.
  - The 14,426-day pixels match the STAC asset note that the current state may be a period outside stable segments.
  - No duplicate grids; ARD tiles do not overlap.
- Rights: I fetched the FGDC XML at the cited URL myself and confirmed accconst/useconst none, the DOI, and attrunit Days. I fetched the STAC collection and confirmed the licensor (USGS) and DOI. No credentials appear in any script.
- Novelty: the `novelty.py` term search for lcmap/ccdc/spectral stability/scstab/time since change matched only this candidate. Type, instrument and archive returned 0/0/0. `--url` mode crashes on an existing recipe URL ("Invalid IPv6 URL"), a tool bug; a manual grep of manifests, the registry and the ledger found no related product. Strict v2 OK: nearest `tr_train:power_global_reactive`, fdist 0.313, d_bf 0.12, c_top3 0.21, gap 0.52%. No redundant series, sibling, fill or interleave flags.
- Notes, not blocking:
  1. The FGDC process description says the final year of the series (2021 for v1.3) is provisional. The bytes are still the published product.
  2. The README says the 14,110-day maximum is "≈ 1982-08"; it is actually 1982-11-13.
  3. Tiles 012013 and 011014, labelled southern Plains/Texas, are centred in eastern and south-central New Mexico.

  Fix notes 2 and 3 in a later metadata pass.
