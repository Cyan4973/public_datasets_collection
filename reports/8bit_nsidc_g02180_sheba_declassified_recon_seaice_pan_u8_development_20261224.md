# NOAA@NSIDC G02180 SHEBA declassified reconnaissance imagery uint8: development report

## Outcome

`nsidc_g02180_sheba_declassified_recon_seaice_pan_u8` is accepted. It collects every published 5 km x 5 km subset of the SHEBA Reconnaissance Imagery (NOAA@NSIDC G02180 v1). These are declassified U.S. national-reconnaissance panchromatic images of the drifting SHEBA ice camp in the Beaufort/Chukchi pack ice. Each sample is one acquisition date's complete native uint8 grey-level raster, written unchanged.

The novelty label is `new_content_same_modality`, corrected from the card's `new_source`. 8-bit optical satellite image DN already exists locally: Landsat MSS (`mpc_landsat_c2_l1_mss_dn_u8`), MRO HiRISE and CTX EDR, and the G10022 ESSA film VIS scans. The new parts are the declassified ~1 m reconnaissance source and the Arctic sea-ice content (leads, ridges, melt ponds, freeze-up). Strict v2 finds no clone.

## Source and rights

- **Source:** Fetterer, F. and N. Untersteiner. 2000. *SHEBA Reconnaissance Imagery*, Version 1 (G02180). NSIDC, doi:10.7265/N50V89RX.
- **Files:** anonymous HTTPS at `https://noaadata.apps.nsidc.org/NOAA/G02180/subset/<date>/<date>_subset.tif`. There are 37 files totalling 858,428,478 bytes, dated 31-Mar-2004 in the listing.
- **Pins:** `selection.tsv` pins date, filename, byte size, raster size, layout (tile64x64, strip13 or strip14) and IFD offset for every file. Upstream publishes no checksums, so `download.sh` writes a sha256 ledger and build/verify refuse files that disagree with it.
- **Rights:**
  - The user guide states that the imagery was acquired for the Medea Environmental Intelligence and Applications Program, that the National Imagery and Mapping Agency "approved the release" at NSF's request, and that the set is "distributed through the NOAA program at NSIDC".
  - The landing page and the user guide set only a citation condition.
  - NSIDC's data-use page allows use of satellite imagery "free of charge, with proper credit".
  - The public-domain basis is therefore U.S. Government origin (17 U.S.C. 105) plus public release. This is the same basis as the accepted `nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8` and `noaa_ims_snow_ice_cover_u8`.
  - There is no explicit licence string, and the manifest says so. The citation is kept in the manifest.

## Shape and conversion

- **Natural record:** one subset GeoTIFF is one acquisition date, which is one sample. There is no tiling and no concatenation.
- **Scope:** all 37 subsets the archive offers: 13 dates from 1997-08-25 to 1997-10-12 and 24 dates from 1998-05-07 to 1998-09-24. The live `subset/` listing equals the pinned selection.
  - The other 20 of the 57 image dates have no subset.
  - `hires/` (full images of 200-700 MB each, with an embedded north arrow and scale bar) is a different product and is not used.
- **Decode:** a pure-stdlib reader for classic big-endian TIFF with a single IFD placed after the pixel data.
  - Layouts: 34 files use 64x64 tiles with padded edge tiles. 97aug25 and 98jun24 use 13-row strips (98jun24's last strip is padded to a full strip), and 98jun25 uses 14-row strips.
  - Tag checks: BitsPerSample 8, Compression 1, MinIsBlack, SamplesPerPixel 1, and a whitelist of the 27 observed tags.
  - Structure checks: no block may overlap another block, the header or the IFD.
  - Padding is cropped, and the image is written row-major with a top-left origin.
- **Not applied:** no rescaling, stretch inversion, reprojection or masking.
  - Off-swath pixels inside the subset square are stored as 0 and kept as stored.
  - Saturated 254/255 on bright snow is kept.
  - A file whose top code covers at least 80% of its pixels would be dropped; none is.
- **Independent check:** verify re-assembles each image row by row, a code path separate from build's tile scatter, and compares sha256 against every sample.

## Accepted output

- Samples: 37 (13 from 1997, 24 from 1998), one per date. None was dropped.
- Primary values = bytes: 844,074,183
- Values per sample: min 14,976,900 (98may20, 3870x3870), median 23,687,689, max 25,020,004 (5002x5002)
- Pixel size (ModelPixelScale): 1.0000-1.2925 m
- Code usage, which varies because each date has its own linear stretch:
  - 7 images use 39-77 codes on clean lattices (steps 2-7; the minimum is 98sep09 with 39).
  - 17 images use 100-221 codes.
  - 13 images use 237-256 codes with smooth histograms.
  - Order-0 entropy is 3.79-7.80 bits per pixel.
- Fill and saturation, pixel-weighted over all images: 6.8% at 0, 3.2% at 255 and 1.3% at 254.
  - Largest single-code shares: 98may07 (254 at 0.415), 98jun06 (255 at 0.293), 98aug30 (0 at 0.258), 97aug28 (0 at 0.235), 98jun09 (0 at 0.231) and 97aug25 (255 at 0.225).
  - The 0 shares are off-swath wedges of the rotated image swath.
- Strict v2: OK, with no redundant, sibling, fill or interleave flags.
  - This series: best_bf 1.392 (top op `zl.tokenize_numeric_sorted`), gap_pct -3.13, sampled mode share 0.234.
  - Nearest family: `local:ncei_digisonde_au930_16c_channel_amplitude_u8`, fdist 0.354, d_bf 0.195, c_top3 0.267. That is not a clone (the threshold is fdist < 0.15).

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/nsidc_g02180_sheba_declassified_recon_seaice_pan_u8` passed with no warnings.
- **verify.sh:** `bash staging/.../verify.sh`, run by me, exited 0 in 24 s.
  - The self-test passed, and 37/37 independent re-decodes were byte-identical to the samples.
  - Index fields, the drop rule, the duplicate check, floors, cap and manifest totals all matched.
- **Scripts:** `build.sh` uses only local files, and `g02180.py` imports no network modules. No credentials appear in any script.
- **Bytes:**
  - I wrote a separate stdlib TIFF decoder in /tmp. It byte-matched 12 samples: all three stripped files and nine tiled files (97aug28, 98may07, 98jun06, 98jun22, 98sep09, 98sep04, 97oct07, 97oct08, 98aug30).
  - I rendered a contact sheet of all 37 images and 10x thumbnails of 8. All show genuine pack ice with continuous texture across tile boundaries, off-swath black wedges and some natural cloud. None has burned-in annotation.
  - 97oct07 and 97oct08, which share size and layout, are different scenes.
  - The 200x200 corner blocks of the wedge images are entirely 0, which confirms the off-swath fill.
  - Histograms show either clean stretch lattices or smooth 256-code fills. Values below the MinSampleValue tag appear in small, smooth counts, which points to upstream resampling rather than a local remap.
- **Rights:**
  - I fetched the landing page myself: citation condition only, no licence text.
  - I extracted the user guide PDF text myself; it confirms the NIMA/NSF release, the Medea programme, NOAA-program distribution and the citation condition.
  - I fetched NSIDC's data-use page: imagery may be used free of charge with proper credit.
  - The basis matches G02172 and IMS. It is distinct from the ETOPO1 block, which compiled third-party sources.
- **Novelty:**
  - The stock `novelty.py` crashes on a malformed corpus URL ("Invalid IPv6 URL"), so I ran a /tmp copy that skips unparsable URLs.
  - `--url` and `--terms` matched only this recipe and its ledger row. Same-host matches are different NSIDC products.
  - `--type`, `--instrument` and `--archive` each returned 0.
  - `--vocabulary` shows existing 8-bit optical satellite imagery, hence the `new_content_same_modality` label.
- **Scope:** the live `subset/` listing has 37 date directories, identical to `selection.tsv`.
- **Residual notes:** none of these blocks acceptance.
  - The `sha256` column of `selection.tsv` is empty. Integrity rests on pinned size, layout and IFD offset plus the local ledger, which is common corpus practice.
  - The README's realized-build section says the entropy maximum is 7.47 bits; the index shows 7.80 (97sep08).
  - The README's download total (858,441,672 bytes) differs slightly from the log (858,433,308 bytes including the ledger).
