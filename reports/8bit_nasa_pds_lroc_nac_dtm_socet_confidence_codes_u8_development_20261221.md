# LROC NAC DTM SOCET SET confidence-map uint8 development

## Outcome

Accepted `nasa_pds_lroc_nac_dtm_socet_confidence_codes_u8`. Each sample is the whole image object of one LROC Narrow Angle Camera digital terrain model confidence map, `NAC_DTM_<SITE>_CONF.IMG`. These maps come from the ASU LROC Science Operations Center, which runs SOCET SET v5.5 NGATE automatic terrain extraction on NAC stereo pairs (Henriksen et al. 2017, Icarus 283).

Every DTM post carries the stereo-matching outcome code from the per-site README "CONFIDENCE MAP TABLE LOOKUP":

| code | meaning |
|---|---|
| 0 | NoDATA / outside stereo overlap |
| 1 | shadowed |
| 2 | saturated |
| 3 | suspicious |
| 4 | interpolated / extrapolated |
| 10–14 | successful correlation quality levels |
| 15 | manually edited |

This is the first LROC product in the corpus at any width, and the first photogrammetric stereo-correlation confidence quantity. Categorical DEM-quality and geo code rasters are already a known modality (Copernicus EDM, ArcticDEM count, geomorphons, land cover), so novelty is `new_quantity`.

## Source and rights

- **Data set and store:** PDS `LRO-L-LROC-5-RDR-V1.0`, volume `LROLRC_2001`, `DATA/SDP/NAC_DTM/<SITE>/`, on the NASA PDS Imaging Node store `pds.mcp.nasa.gov` (`pds.lroc.im-ldi.com` 302-redirects there). Access is anonymous HTTPS.
- **Data objects:** 23 `NAC_DTM_<SITE>_CONF.IMG` files totalling 795,816,136 bytes. Each is pinned by size and MD5 (the PDS4 `<md5_checksum>`, equal to the S3 ETag); SHA-256 is recorded in `download_plan.tsv`. The per-site `README.TXT` (code table) and the PDS4 `CONF.xml` (MD5 provenance) add about 0.5 MB.
- **Discovery:** done at authoring time only, from the PDS Geosciences ODE REST listing (`pt=SDNDTM`): 672 products over 669 sites, of which 666 are unambiguous.
- **License:** NASA Science Data license (https://science.data.nasa.gov/about/license). Data from NASA-led missions are CC0 "unless the data file is marked with a restrictive notice or license", and "There are no restrictions on the usage of these data." LRO is NASA-led and LROC is its NASA-funded camera. None of the 23 READMEs or PDS4 labels contains any license, copyright or restriction text.

## Shape and conversion

- **Natural record:** one complete DTM-site confidence raster, `LINES × LINE_SAMPLES` posts, row-major. Each file is emitted as one sample, with no tiling.
- **Decoder:** a pure-stdlib, object-aware PDS3 label parser. It requires:
  - FIXED_LENGTH records
  - MSB_UNSIGNED_INTEGER, 8 bits, 1 band, CORE_NULL 0
  - RECORD_BYTES = LINE_SAMPLES
  - ^IMAGE = LABEL_RECORDS + 1 (LABEL_RECORDS is 2, or 3 for APOLLO16_2 and LARMORQ3)
  - FILE_RECORDS = LABEL_RECORDS + LINES, and a file size that matches
  - PRODUCT_ID equal to the site name, and PRODUCT_VERSION_ID `v1.9`
- **Conversion:** bytes `[(^IMAGE-1)*RECORD_BYTES, +LINES*LINE_SAMPLES)` are copied unchanged. The label is dropped; there is no remap and no fill substitution.
- **Policy, enforced in download, build and verify:**
  - Any value outside {0,1,2,3,4,10..15} is fatal.
  - A raster fails if its code-0 share is ≥ 0.65, any single code covers ≥ 0.80, or it has fewer than 4 distinct codes.
  - Duplicate rasters, and mismatches in size, MD5, README table or layout, are fatal.
- **Selection** (scripts/discover.py, authoring time):
  - Equirectangular pool: CONF.IMG files of 24–41 MB (252 sites), with every 5th site probed. All 16 polar sites in the 10–60 MB band were also probed.
  - Probe screen: layout, version and README table must check out, sampled values must be in the table, code-0 share < 0.55 and dominant share < 0.70.
  - 44 equirectangular sites and 1 polar site passed. The recipe pins 22 evenly spaced equirectangular sites plus BYRD01.
  - 10 sites carrying an un-remapped convention (values 5–9 and 16–120) were excluded despite identical README text.

## Accepted output

- **Primary series:** `socet_confidence_code_u8`, 23 samples, native uint8.
- **Primary values / bytes:** 795,684,118.
- **Sample size:** 27,074,060 to 41,536,092 values (median 33,786,480). Shapes run from 10,258 to 14,434 lines and from 2,213 to 3,558 samples per line.
- **Coverage:**
  - Projections: 22 EQUIRECTANGULAR, 1 POLAR STEREOGRAPHIC.
  - Post spacing: 8 sites at 2 m, 5 at 3 m, 9 at 5 m, 1 at 7 m.
  - Product version: all v1.9.
- **Aggregate code shares:** 0 = 20.727%, 3 = 3.737%, 10 = 0.584%, 11 = 1.981%, 12 = 6.359%, 13 = 21.426%, 14 = 45.183%. Code 4 is 0.002% and code 15 is trace; codes 1 and 2 are absent.
- **Per-site ranges:**
  - Code-0 share: 0.043 to 0.482 (the maximum is BYRD01).
  - Dominant share: 0.260 to 0.632 (the maximum is INACALDERA2).
  - Distinct codes: 7 to 9.
  - Transitions per byte: 0.034 to 0.409.
- **Compressibility:** zlib-6 3.7x to 7.4x on 8 MB interior slices.
- **Strict v2:** verdict OK.
  - best_bf 8.14 (top op `zl.delta_int`), production gap -1.58%.
  - Nearest neighbour: `tr_train:synthetic` at fdist 0.347, followed by swisstopo SMR25 palette 0.395, geomorpho90m 0.398, maine topobathy classification 0.407, and DWD state-of-ground 0.412 (d_bf 0.018, c_top3 0.062, but well past the fdist threshold).
  - No redundant, sibling, fill (mode share 0.588) or interleave flags.
- **Hash of the concatenated per-sample SHA-256 digests (index order):** `c8c194b6816ef520623935de2847131fa8924123848ab1731e639468678da300`.

## Judge checks

- **Gate:** `gate.py` PASS (23 samples, 795,684,118 values, median 33,786,480, width 8), no warnings.
- **Verify:** I ran `verify.sh` myself and got `verify ok samples=23 bytes=795684118`. This covers the selftest, the source MD5 re-check, an independent regex-only re-slice with byte equality, the index fields, min/max, sha256, the screens and the manifest totals.
- **Local-only build:** `build.sh`, `verify.sh` and `lroc_conf.py` contain no network code. `discover.py` uses curl through subprocess but is authoring-time only and is never invoked by the recipe scripts. No credentials appear anywhere.
- **Bytes:**
  - Row alignment is correct: the vertical equality fraction at lag W exceeds that at lag W±1 on every site tested (e.g. A12LMAS 0.793 vs 0.727, LICHTENBER9 0.854 vs 0.79).
  - Zero runs at row edges change linearly with row index, which is the diagonal stereo-strip footprint.
  - ASCII renders show speckled 10–14 quality texture with clustered code-3 failures. NEWCRATER4 has an all-NoDATA row mid-raster, which is native.
  - All values lie in the table, every sample is one natural raster, and all digests are distinct.
- **Labels and READMEs:** I inspected a full PDS3 label (APOLLO16_2: LABEL_RECORDS 3, SCALING_FACTOR 1.0, OFFSET 0.0, CORE_NULL 0, SOFTWARE ISIS 3.8.1 + SOCET SET v5.5) and the BYRD01 README table, which matches the reference.
- **Rights:** I fetched the NASA license page and confirmed the CC0 clause for NASA-led missions. Grepping the downloaded READMEs and PDS4 labels for license, copyright, restriction or rights terms found nothing.
- **Novelty:**
  - `novelty.py --terms` matches only this candidate. `--type/--instrument/--archive` returns 0/0/0.
  - `--url` crashes with the known IPv6 parse bug, so I grepped datasets/, the registry and the ledger by hand for the host and LROC terms: no accepted hits.
  - The closest precedent is the accepted `aws_copernicus_dem_glo30_editing_mask_codes_u8` (DEM editing codes, `new_quantity`). These confidence maps are far denser (3.7–7.4x vs 64x zlib).
- **Caveats (not blocking):**
  - Polar coverage is a single, nearly binary site (BYRD01).
  - Codes mix ordinal (10–14) and nominal (0, 3, 4, 15) meanings.
  - Post spacing varies from 2 to 7 m, which changes texture density but not the code lattice or the generation process.
  - The probe screen biases selection away from very high code-14 and high-fill sites; this is declared.
  - The 796 MB output is well above the ~100 MB that downstream sub-samples, but under the 1 GB cap.
