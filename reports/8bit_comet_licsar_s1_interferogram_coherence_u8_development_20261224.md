# COMET LiCSAR Sentinel-1 interferometric coherence uint8 development

## Outcome

Accepted `comet_licsar_s1_interferogram_coherence_u8`. It holds complete native-uint8 LiCSAR `geo.cc.tif` interferometric coherence rasters, one short-baseline (6- or 12-day) Sentinel-1 IW pair per frame, for 49 frames on 49 distinct relative-orbit tracks.

How it relates to existing recipes:
- `comet_licsar_s1_unwrapped_phase_f32` comes from the same producer and host. It is a different file (`geo.unw.tif`), a different physical quantity (unwrapped phase in radians) and a different width. That recipe's four frames are explicitly excluded here.
- `earthbigdata_s1_global_coherence_vv_coh12_u8` holds Earth Big Data / JPL seasonal median 12-day coherence on 1° tiles, with DN = coherence × 100. This recipe holds single-pair, speckle-limited coherence × 255 on each frame's native footprint.
- Novelty kind: `new_content_same_modality`.

## Source and rights

- Source: official COMET LiCSAR products in the public NCEO geohazards JASMIN group workspace, `https://gws-access.jasmin.ac.uk/public/nceo_geohazards/LiCSAR_products.public/<track>/<frame>/interferograms/<d1>_<d2>/<d1>_<d2>.geo.cc.tif`.
- Selection: 49 files pinned in `sources.tsv` by size, Last-Modified and SHA-256, 202,573,443 bytes in total. JASMIN publishes no checksums, so the hashes were recorded at the first download, and download, build and verify all enforce them.
- Rights:
  - The CEDA record `52cda2e0e6c04272ae15ac836c1e8493` ("LiCSAR interferometry products") lists `geo.cc.tif` ("the coherence image of the interferometric pair") among the products. It states public access and the Open Government Licence v3.0.
  - The COMET-LiCS portal states that downloadable Sentinel-1 results are "Derived Works of Copernicus data". They fall under the Sentinel data terms, which allow reproduction, distribution and adaptation with a "Contains modified Copernicus Sentinel data" notice.
  - The manifest keeps the COMET acknowledgement (data years 2021-2026) and the citations (Lazecký et al. 2020; CEDA record).

## Shape and conversion

- Natural record: one complete coherence raster per frame interferogram, row-major, north to south and west to east, emitted whole and not tiled.
- Every file must be a classic little-endian TIFF with one band, uint8 (BitsPerSample 8, SampleFormat 1), strips, Deflate (Compression 8), Predictor 2 and a 0.001° pixel scale.
- Decoding: zlib inflate per strip, then a per-row running sum mod 256. Codes are copied unchanged.
- RowsPerStrip varies across files (1, 2, 3, 6 or 7) and is handled generically.
- Zero is the upstream off-swath / no-data code and is kept as 0.
- Download, build and verify reject any raster that is constant, has fewer than 100 distinct codes, or has one value covering more than 70% of the pixels.
- Selection rule:
  - Track positions are t_k = 1 + floor(3.5k), alternating ascending and descending passes.
  - In each frame, the newest publicly readable 6- or 12-day pair with the pinned layout is taken.
  - Frames estimated to be more than 60% fill (ocean-dominated) are skipped.
  - Track 67 has no qualifying frame, which leaves 49 frames.
- Excluded files: `mag_cc`, `bovldiff`/`sbovldiff`, `diff_pha`, `unw`, PNG previews and epoch products.

## Accepted output

- Primary series: `geo_cc_coherence_u8` (uint8, `native_numeric`)
- Samples: 49 (49 frames, 49 tracks; 23 ascending, 26 descending)
- Baselines: 37 twelve-day, 12 six-day
- Pair years: 2026 ×30, 2025 ×9, 2024 ×7, and one each in 2021, 2022 and 2023
- Primary values = bytes: 494,956,987
- Minimum sample: 1,627,100 values
- Median sample: 9,035,150 values
- Maximum sample: 38,425,134 values (053D, West Antarctica, 12903 × 2978)
- Zero (off-swath) fraction per raster: 0.296 to 0.541, 0.376 overall; it is also each raster's largest single-value share
- Distinct codes per raster: 108 to 256
- Strict v2 (driver measurement): verdict OK, best_bf 1.875, gap -0.63%, sampled mode_share 0.517.

| Nearest family | fdist | d_bf | c_top3 | Clone? |
|---|---|---|---|---|
| Landsat MSS DN (local) | 0.136 | 0.41 | 0.41 | no |
| EarthBigData coh12 (local) | 0.98 | 0.034 | 0.025 | no |

No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself: exit 0 in 39.6 s, "verify ok samples=49 bytes=494956987".
  - Every sample was re-derived byte for byte by the independent decoder.
  - Source SHA-256 values were checked against `sources.tsv` and the index.
  - All 49 hashes are pinned and all 49 sample hashes are unique.
  - The build log shows "selftest ok cases=44".
- **Bytes:** I computed full histograms of all 49 samples with stdlib Python and rendered downsampled previews of 095D, 137D and 053D.
  - Rows decode on the correct stride and show real geography: the Alps and the Venice lagoon, the Turkmen Caspian coast, and the West Antarctic ice sheet.
  - All four corners are 0 in every raster. Open water is dark but nonzero, so 0 means off-swath only.
  - Valid codes follow land cover. Tropical and vegetated frames have medians of 8 to 13; arid Syria and Iran have medians of 208 to 226.
  - Code 255 essentially never occurs.
- **Rights:**
  - I fetched the CEDA record. It names `geo.cc.tif`, states open access and gives OGL v3.
  - I fetched the COMET portal with curl. It carries the "Derived Works of Copernicus data" statement and the acknowledgement requirement.
  - No credentials appear in any script, and `licsar_cc.py` imports no network modules. `discover_probe.py` is documentation only and is never called by download, build or verify.
- **Novelty:**
  - `novelty.py --url` crashed with "Invalid IPv6 URL". This is a tool bug triggered by some other recipe's manifest, not by this recipe. I grepped instead: across manifests, the registry and the pipeline ledger, the only other LiCSAR or `nceo_geohazards` recipe is the f32 unwrapped-phase one.
  - `novelty.py --type insar_coherence` returns only the EarthBigData family.
- **Minor inaccuracies, not worth a repair:**
  - The README says the realized zero fractions are "0.31 to 0.53"; the actual range is 0.296 to 0.541.
  - The builder summary claimed 243 to 256 distinct codes; the actual range is 108 to 256, the low end being the Antarctic frame 053D. This claim is not in the recipe.
  - The exact numbers above are the authoritative ones.
- **Residual risk:** 30 of the 49 pairs date from 2026, so upstream could reprocess them. The pinned SHA-256 values make any such change fail loudly instead of drifting silently.
