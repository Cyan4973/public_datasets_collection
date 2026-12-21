# LROC NAC DTM SOCET SET confidence-map codes (uint8)

`nasa_pds_lroc_nac_dtm_socet_confidence_codes_u8`

Native 8-bit confidence maps of the LRO LROC Narrow Angle Camera digital terrain models (PDS data set
`LRO-L-LROC-5-RDR-V1.0`, volume `LROLRC_2001`, `DATA/SDP/NAC_DTM/<SITE>/NAC_DTM_<SITE>_CONF.IMG`).
The ASU LROC Science Operations Center makes each DTM from two NAC stereo pairs with SOCET SET v5.5 NGATE
(ISIS 3 + SOCET SET; Henriksen et al. 2017, Icarus 283). The confidence map records the stereo-matching
outcome at every DTM post.

| code | meaning (README "CONFIDENCE MAP TABLE LOOKUP") |
|---|---|
| 0 | NoDATA, outside boundary (e.g. out of stereo pair overlap) |
| 1 | Shadowed |
| 2 | Saturated |
| 3 | Suspicious (edge, corner, did not correlate, etc.) |
| 4 | Interpolated / Extrapolated (e.g. from neighbor pixels) |
| 10-14 | Value range of successful correlations |
| 15 | Manually edited |

One sample = the whole image object of one site's `CONF.IMG` (all `LINES x LINE_SAMPLES` posts,
row-major, the 2-record PDS3 attached label dropped), unchanged. One primary series,
`socet_confidence_code_u8`, 23 samples, 795,684,118 bytes (median 33.8 M values per raster).

## Source and access

- Files: `https://pds.mcp.nasa.gov/data/store/img/lunar_reconnaissance_orbiter/pds4/lroc/lro-l-lroc-5-rdr/LROLRC_2001/DATA/SDP/NAC_DTM/<SITE>/`
  (the NASA PDS Imaging Node store; `pds.lroc.im-ldi.com/data/LRO-L-LROC-5-RDR-V1.0/...` 302-redirects there).
  Anonymous HTTPS on S3/CloudFront, byte ranges supported.
- Per site `download.sh` fetches `NAC_DTM_<SITE>_CONF.IMG` (pinned size + MD5), `NAC_DTM_<SITE>_README.TXT`
  (code table) and `NAC_DTM_<SITE>_CONF.xml` (PDS4 label with `<file_size>` and `<md5_checksum>`).
  The MD5 in `sources.tsv` comes from the PDS4 label and equals the S3 ETag. SHA-256 could not be
  pinned without downloading the files at authoring time, so `download.sh` records it in `download_plan.tsv`.
- Discovery: the directory listing is a broken JS front end, so sites come from the PDS Geosciences ODE REST API
  (`pt=SDNDTM`, `results=f`): 672 products, 672 CONF.IMG entries over 669 sites. Three sites listed by two
  products (AESTUUM2 and NASSAU01, each with one older entry on the old host and a different size; ESALL_SR12)
  are excluded as ambiguous, leaving 666.
- Total download: 795,816,136 bytes of CONF.IMG plus about 0.5 MB of README/XML.

## Selection (`scripts/discover.py`, run once at authoring time, 2026-12-21)

1. Equirectangular pool: sites whose CONF.IMG is 24,000-41,000 KB (252 sites). Every 5th site in sorted order
   was probed (51). Polar-stereographic: all 16 P sites of 10,000-60,000 KB were probed.
2. The probe uses small requests only: PDS4 label, 16 KB label head, README, and 24 blocks of 4 rows at evenly
   spaced lines (about 7% of rows).
3. A site passes if its label layout checks pass, PRODUCT_VERSION_ID is `v1.9`, its README table equals the
   reference table above, all sampled values lie in {0,1,2,3,4,10..15}, the sampled code-0 share is < 0.55,
   and the sampled dominant-code share is < 0.70.
4. 44 equirectangular sites and 1 polar site passed. The recipe pins 22 equirectangular sites, evenly
   spaced in sorted order, plus the one passing polar site (BYRD01).

Exclusions seen in the probe (these are why the value-alphabet check is per-file and fatal):

- ALPHONSUS and MASKELYNE (equirectangular) and 8 polar sites (ANTONIADI, GRAIL, NRTHCRTRI1, NRTHCRTRI2,
  NRTHCRTRIII, SCHRODVENT, SEARESGRBN, SIMPELIUS01) contain values outside the table: 5-9 and 16-120,
  peaking near 90-96 for ALPHONSUS and MASKELYNE. These look like un-remapped raw correlation scores,
  yet these sites ship **the same README table**. A README check alone is therefore not enough.
- High dominance or fill: ATLAS5, ENDYMION, FRSHCRATER15, HORTENSIUS1 (code 14 at 71-81%), and polar
  MALAPERT01, MALAPERT02, NOBILE02.
- Polar SCHRODVENT2/3/4: the file is 1 byte longer than `(LABEL_RECORDS + LINES) * RECORD_BYTES`.
- FECUNPIT (HTTP 404 on the store) and SIMPELIUS02 (probe request hung).

So polar coverage is a single site. The polar products that use the documented table are mostly high-fill
or near-binary (0/14). BYRD01 itself is almost binary: about 47% code 0, 50% code 14.

## Pinned sites and realized code shares

Exact full-raster shares from the build (2026-12-21, `filtered/<id>/ingest_stats.json`, also logged in
`build.latest.log` and re-derived by `verify.sh`). Rows are in sample order. Codes 1 (shadowed) and 2 (saturated)
never occur. Code 4 occurs in 5 sites (15,791 posts in total) and code 15 in 8 sites (1,733 posts), both < 0.05%.
Maximum code-0 share is 0.482 (BYRD01). Maximum dominant share is 0.632 (INACALDERA2, code 14).

| site | lines x samples | post (m) | full-raster shares (%) 0 / 1 / 2 / 3 / 4 / 10 / 11 / 12 / 13 / 14 / 15 | distinct | transitions/byte |
|---|---|---|---|---|---|
| A12LMAS | 10683 x 2790 | 4.99 | 23.8 / 0.0 / 0.0 / 4.3 / 0.0 / 0.1 / 0.5 / 3.6 / 20.8 / 46.9 / 0.0 | 7 | 0.2193 |
| APOLLO16_2 | 14282 x 2213 | 2.00 | 4.3 / 0.0 / 0.0 / 4.4 / 0.0 / 0.4 / 2.3 / 11.5 / 37.5 / 39.7 / 0.0 | 7 | 0.3432 |
| APOLLO17_6 | 14388 x 2408 | 2.00 | 11.6 / 0.0 / 0.0 / 3.3 / 0.0 / 0.5 / 2.5 / 10.3 / 32.9 / 38.8 / 0.0 | 7 | 0.3135 |
| ARISTARCHU5 | 14327 x 2329 | 2.00 | 4.3 / 0.0 / 0.0 / 7.8 / 0.0 / 7.0 / 16.3 / 24.8 / 26.0 / 13.8 / 0.0 | 7 | 0.4086 |
| BYRD01 | 10258 x 2825 | 7.0 | 48.2 / 0.0 / 0.0 / 2.1 / 0.0 / 0.0 / 0.0 / 0.0 / 0.6 / 49.0 / 0.0 | 7 | 0.0339 |
| CHAUCERP02 | 11080 x 2561 | 4.99 | 29.2 / 0.0 / 0.0 / 3.0 / 0.0 / 0.0 / 0.1 / 0.8 / 8.7 / 58.2 / 0.0 | 7 | 0.1371 |
| FRSHCRATR22 | 10310 x 2626 | 4.99 | 23.4 / 0.0 / 0.0 / 5.0 / 0.0 / 0.1 / 0.4 / 3.1 / 19.3 / 48.8 / 0.0 | 8 | 0.2355 |
| GRUITHUIS13 | 14282 x 2767 | 2.00 | 12.5 / 0.0 / 0.0 / 4.3 / 0.0 / 1.3 / 5.2 / 14.3 / 32.2 / 30.1 / 0.0 | 9 | 0.3173 |
| HAHNCRATER2 | 11887 x 3449 | 4.99 | 36.6 / 0.0 / 0.0 / 1.6 / 0.0 / 0.0 / 0.0 / 0.2 / 5.4 / 56.1 / 0.0 | 7 | 0.0728 |
| HORTENSIUS7 | 14280 x 2366 | 2.00 | 4.3 / 0.0 / 0.0 / 5.1 / 0.0 / 0.3 / 2.0 / 9.3 / 31.3 / 47.6 / 0.0 | 7 | 0.3018 |
| INACALDERA2 | 12627 x 2915 | 4.99 | 17.9 / 0.0 / 0.0 / 2.8 / 0.0 / 0.0 / 0.1 / 1.0 / 15.0 / 63.2 / 0.0 | 7 | 0.1544 |
| LARMORQ3 | 14408 x 2225 | 2.00 | 17.6 / 0.0 / 0.0 / 4.7 / 0.0 / 1.9 / 5.6 / 12.5 / 26.1 / 31.7 / 0.0 | 9 | 0.3272 |
| LICHTENBER9 | 14298 x 2627 | 2.00 | 12.0 / 0.0 / 0.0 / 3.8 / 0.0 / 0.1 / 0.8 / 3.9 / 20.7 / 58.6 / 0.0 | 8 | 0.2103 |
| MARCH17 | 12882 x 3041 | 4.99 | 22.8 / 0.0 / 0.0 / 3.6 / 0.0 / 0.0 / 0.4 / 4.9 / 26.0 / 42.4 / 0.0 | 8 | 0.2093 |
| MESSIER1 | 11801 x 2738 | 4.99 | 20.3 / 0.0 / 0.0 / 4.3 / 0.0 / 0.7 / 1.7 / 3.7 / 15.0 / 54.2 / 0.0 | 9 | 0.1936 |
| MOZARTW | 10411 x 3423 | 4.99 | 20.1 / 0.0 / 0.0 / 4.6 / 0.0 / 0.0 / 0.5 / 4.2 / 22.8 / 47.9 / 0.0 | 7 | 0.2223 |
| NEWCRATER4 | 12645 x 3089 | 2.99 | 39.3 / 0.0 / 0.0 / 3.4 / 0.0 / 0.1 / 0.5 / 2.6 / 12.6 / 41.4 / 0.0 | 7 | 0.1398 |
| OPNHEIMRE2 | 11515 x 2851 | 2.99 | 25.1 / 0.0 / 0.0 / 2.8 / 0.0 / 0.0 / 0.2 / 1.8 / 15.6 / 54.4 / 0.0 | 7 | 0.1672 |
| RANGER9 | 14434 x 2361 | 2.00 | 4.5 / 0.0 / 0.0 / 5.3 / 0.0 / 0.5 / 3.4 / 14.2 / 36.2 / 35.9 / 0.0 | 7 | 0.3206 |
| RIPHDARNEY1 | 11674 x 3558 | 2.99 | 30.3 / 0.0 / 0.0 / 3.5 / 0.0 / 0.2 / 1.6 / 7.9 / 25.6 / 30.9 / 0.0 | 8 | 0.2162 |
| RUMKERDOME8 | 11299 x 2907 | 4.99 | 31.5 / 0.0 / 0.0 / 2.8 / 0.0 / 0.0 / 0.1 / 1.0 / 10.3 / 54.4 / 0.0 | 7 | 0.1295 |
| THEOPHILUS1 | 11939 x 2733 | 2.99 | 26.3 / 0.0 / 0.0 / 2.7 / 0.0 / 0.3 / 1.6 / 6.9 / 23.3 / 38.9 / 0.0 | 8 | 0.2553 |
| VITELLO2 | 13721 x 2988 | 2.99 | 12.1 / 0.0 / 0.0 / 1.6 / 0.0 / 0.1 / 0.5 / 3.2 / 24.5 / 58.0 / 0.0 | 9 | 0.2140 |

Post spacing (MAP_SCALE): 8 sites at 2 m, 5 at 3 m, 9 at 5 m, 1 at 7 m (BYRD01). Every file has PRODUCT_VERSION_ID `v1.9`.

## Build and verify

- `build.sh` runs a synthetic-PDS3 self-test (label parse, slice, size-mismatch and bad-code rejection,
  README-table parse). Then for every site it re-checks size + MD5, the PDS4 label MD5, the README table,
  the PDS3 layout (FIXED_LENGTH, MSB_UNSIGNED_INTEGER, SAMPLE_BITS 8, BANDS 1, CORE_NULL 0,
  RECORD_BYTES = LINE_SAMPLES, ^IMAGE = LABEL_RECORDS + 1, FILE_RECORDS = LABEL_RECORDS + LINES, file size =
  (LABEL_RECORDS + LINES) x RECORD_BYTES), the PRODUCT_ID and PRODUCT_VERSION_ID `v1.9`, and the pinned
  LINES/LINE_SAMPLES. It slices `[(^IMAGE-1)*RECORD_BYTES, +LINES*LINE_SAMPLES)` and writes
  `samples/<id>/socet_confidence_code_u8/NAC_DTM_<SITE>_CONF.bin`.
- Missing-value policy (same in build and verify): code 0 is a native class and is kept in place. Any value
  outside {0,1,2,3,4,10..15} is fatal. Code-0 share >= 0.65, any code >= 0.80, < 4 distinct codes, or a
  duplicate raster is fatal.
- `verify.sh` re-slices every source with an independent regex-only label parser and requires byte equality
  with the sample. It also re-checks index fields (including min/max and sha256), the same screens,
  sample directory contents and manifest totals.

## Novelty and breadth

- Nothing from LROC, SOCET SET or photogrammetric matching confidence is among the local recipes, the registry,
  the pipeline ledger or the downstream corpus (the scout's novelty.py checks; a grep for `lroc`/`socet`/`nac_dtm`
  over `datasets/*/manifest.toml` and `attempts/dataset_status.tsv` finds nothing). The nearest local families are
  other categorical rasters: `aws_copernicus_dem_glo30_editing_mask_codes_u8` (DEM editing provenance),
  ArcticDEM-style counts, geomorphons and classification maps.
- Strict v2 on the built rasters (`zlsim.py gate`, build phase 2026-12-21; the gate samples 12 evenly spaced
  samples): verdict **OK**, no redundant series, no fill warning (mode_share 0.588), no interleave warning.
  Best depth-3 ratio 8.14 (top op `zl.delta_int`), production gap -1.58%. Nearest neighbours by fdist:
  `tr_train:synthetic` 0.347, `swisstopo_smr25_national_map_palette_index_u8` 0.395,
  `opentopography_geomorpho90m_geomorphon_landform_u8` 0.398, `tr_ood:maine_topobathy_classification_u8` 0.407,
  `dwd_cdc_subdaily_state_of_ground_code_u8` 0.412. The DWD state-of-ground family is close on compression
  (d_bf 0.018, c_top3 0.062) but far on features (fdist 0.412 vs the 0.15 threshold). Copernicus EDM, CDL
  confidence and cloudnet classification are not among the 10 nearest.
  (The authoring-time slice probe gave the same verdict with nearest fdist 0.378.)

## Caveats

- Values are codes: 10-14 are ordinal, while 0-4 and 15 are nominal. Codes 1 and 2 are absent from all pinned
  sites, and codes 4 and 15 are rare. In practice the alphabet is {0, 3, 10..14} plus traces of 4 and 15.
- Post spacing differs between sites (2-7 m), but the generation process and code table are identical.
  Texture density (transitions per byte 0.034-0.409 on the full rasters) varies with terrain, illumination and spacing.
- BYRD01, the only polar site, is nearly binary: 48.2% code 0 and 49.0% code 14 (0.034 transitions per byte).
- Site selection used probe estimates for the fill and dominance screens. Build and verify re-apply both
  screens to the full rasters, and all 23 sites pass with margin (largest code-0 share 0.482, largest dominant
  share 0.632).

## License

CC0-1.0 under the NASA Science Data license (https://science.data.nasa.gov/about/license): data from NASA-led
missions are Creative Commons Zero "unless the data file is marked with a restrictive notice or license";
"There are no restrictions on the usage of these data." LRO is a NASA-led mission, and LROC is its NASA-funded
camera, operated by ASU. The pinned labels and READMEs carry no restrictive notice. Please cite the LROC RDR
data set and Henriksen et al. (2017).
