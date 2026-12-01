# Sentinel-3 OLCI L2 WFR OC4Me chlorophyll-a uint8 development

## Outcome

Accepted `mpc_sentinel3_olci_wfr_chl_oc4me_u8` from 36 pinned Sentinel-3A/3B OLCI OL_2_WFR `chl_oc4me.nc` members, mirrored by Microsoft Planetary Computer.

This is the first ocean-colour or chlorophyll family in the corpus. None exists locally, in the registry, or downstream (`training_data/numeric_datasets`, `transformer/source_data`) at any width.

- The only other Sentinel-3 recipe is `mpc_sentinel3_sral_sar_ku_waveform_u16`. It uses a different instrument (radar altimeter), a different quantity and different product files.
- The kind of material, 8-bit gridded satellite retrieval rasters (FPAR, NDSI, sea ice), already exists, so the novelty is a new quantity rather than a new modality.
- Measured zlsim breadth is OK. The nearest family is `mpc_landsat_c2_l1_mss_dn_u8` at distance 0.0783 (loss 0.0227).

## Source and rights

- **Source:** STAC collection `sentinel-3-olci-wfr-l2-netcdf`, asset `chl-oc4me`, blob `sentinel3euwest/sentinel-3/OLCI/OL_2_WFR___/YYYY/MM/DD/<SAFE>/chl_oc4me.nc`.
- **Access:** an anonymous SAS is fetched from `/api/sas/v1/token/sentinel3euwest/sentinel-3` on each run. There is no key, login or embedded secret.
- **Pins:** 36 exact items, NT timeliness, `_MAR_O_NT_003.SEN3`.
  - STAC filter: `s3:saline_water` ≥ 80, `eo:cloud_cover` ≤ 20, `s3:land` = 0.
  - Three granules per month from 2024-12 to 2025-11, alternating 2 S3A + 1 S3B and 1 S3A + 2 S3B.
  - Picks are evenly spaced over UTC time of day, which spreads them over longitude and so over ocean basins.
  - The selection is reproduced by `discover.sh` and `scripts/select_granules.py`.
- **Integrity:** exact size and MD5 per file (STAC `file:checksum` = Azure Content-MD5). The validator also checks product_name, processing_baseline `OL__L2M.003.05.01`, source `IPF-OL-2 07.06`, institution MAR, and the dtype, shape, chunking, filters, fill, scale and offset of `CHL_OC4ME`.
- **Download:** 497,400,570 bytes.
- **License:** Copernicus Sentinel Data legal notice (Regulation (EU) No 377/2014 and Delegated Regulation (EU) No 1159/2013). It grants reproduction, distribution, communication to the public and adaptation.
- **Required notice:** "Contains modified Copernicus Sentinel data 2024-2025". The Planetary Computer STAC license field ("proprietary") is not relied on.

## Shape and conversion

- **Natural record:** one OL_2_WFR 3-minute product frame.
- **Sample:** that frame's complete `CHL_OC4ME` raster, C order `[rows][4865]` with rows = 4090 or 4091 as stored, uint8.
- **Source variable:** HDF5 1-byte unsigned fixed-point with CF `scale_factor` 0.015748031437397003 (2/127) and `add_offset` −2.0 in log10(mg m-3) space. Codes 0..254 span about 0.01–100 mg m-3; `_FillValue` is 255.
- **Decode** (pure stdlib):
  - `h5lite.py` walks the HDF5 metadata (superblock v2, v2 object headers, compact links, dense attributes, v1 chunk B-tree). It is a docstring-only diff from the accepted SRAL copy.
  - `olci_chl.py` inflates the 9 chunks of 1364×1622. The declared shuffle is a no-op for 1-byte elements.
  - It then clips the padded right and bottom edge chunks.
- **Values:** emitted verbatim. There is no unpacking to mg m-3, no WQSF flag masking, no cropping or tiling.
- **Excluded:** `CHL_OC4ME_unc`, `CHL_NN`, TSM, reflectances, WRR, NR timeliness and other baselines.
- **Fill rule:** a granule whose fill share exceeds 0.40 is excluded whole, identically in build and verify.
  - The draft threshold of 0.30 was raised after the builder measured structural swath-edge fill. This is disclosed in README and manifest.
  - No granule reaches 0.40, so nothing is excluded.
  - Kept granules must also have at least 50 distinct valid codes and a median valid code in 20..200.

## Accepted output

| Quantity | Value |
|---|---|
| Primary series | `olci_wfr_chl_oc4me_log10_code_u8` (uint8) |
| Samples | 36 (18 Sentinel-3A, 18 Sentinel-3B; 26 × 4091 rows, 10 × 4090 rows) |
| Primary values / bytes | 716,449,090 |
| Sample size | min 19,897,850 / median 19,902,715 / max 19,902,715 bytes |
| Fill (255) | 203,121,415 values, 28.35% overall; per granule 0.1178–0.3731 (median 0.2838) |
| Distinct valid codes per granule | 196–255 |
| Median valid code per granule | 29–77 (0.029–0.163 mg m-3) |
| Excluded granules | 0 of 36 planned |
| Processing baseline / processor | `OL__L2M.003.05.01` / `IPF-OL-2 07.06` (all files) |
| sha256 over concatenated per-sample sha256 | `af0d1a65bf6a0cc5f90d3040b9c9a3e97bb6bfe6e76c9ca6dcd97c9188786902` |

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** re-ran myself with exit 0 in about 27 s. All 36 samples were byte-identical to the independent second decode (creation-order link lookup, streaming inflate, memoryview placement). Fill, distinct-code and median stats, sha256, index rows and manifest totals all matched.
- **Local-only build:** `build.sh`, `olci_chl.py`, `verify_chl.py` and `h5lite.py` make no network calls. The selftest passes.
- **Download log:** 36/36 files validated (size, MD5, HDF5 structure). It was run after the last edit to `download.sh`.
- **Bytes**, inspected with stdlib on 5+ samples:
  - **Main mode:** codes 40–80 (about 0.04–0.18 mg m-3), plausible oligotrophic open ocean. Horizontal |delta| is 1.7–2.8 and the zero-delta share 0.33–0.44, so the texture is real.
  - **Secondary mode:** smooth, at codes 130–160 (1–3 mg m-3), about 8% of valid pixels overall. In two granules, 99% of those pixels lie within 2 px of fill, i.e. cloud-margin retrievals. In S3B 2025-07-11 they occupy the eastern 20% of the swath.
  - These are native OC4Me outputs. The product is distributed without the WQSF quality mask, and the recipe correctly does not apply it. It is the same quantity, lattice and algorithm, not a separate regime.
- **Decode correctness:** continuity across every HDF5 chunk seam (rows 1363|1364 and 2727|2728, columns 1621|1622 and 3243|3244). Seam deltas equal neighbouring deltas, so no chunk is misplaced.
- **Fill structure:**
  - Fill is structural, not dominant: 38–68% fill in the westernmost column decile, plus cloud. The largest per-sample mode share is 0.37.
  - There is no single-value dominance, and the driver reported no fill warnings.
- **Near-duplicates:** four same-platform, same-relative-orbit pairs share only 0.4–3.4% equal valid pixels, with fill-mask Jaccard 0.20–0.28. All sample hashes are distinct.
- **Rights:** I fetched the legal-notice PDF myself (115,881 bytes), extracted its text with stdlib zlib, and confirmed the grant and the attribution requirement. A grep of the recipe for credentials found nothing.
- **Novelty:** `novelty.py --url/--terms` matched only this staging recipe and its ledger row. `--type`, `--instrument` and `--archive` matched 0 families. A direct listing of the downstream corpus found no ocean-colour material.
- **Minor documentation nuance, not blocking:** the manifest's `semantic_meaning` lists cloud among the causes of fill 255. Cloud-margin and some glint pixels in fact carry retrieved, unmasked values (the 1–3 mg m-3 mode). `representation_notes` already states that no WQSF masking is applied.
