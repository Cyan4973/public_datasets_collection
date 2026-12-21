# PATMOS-x v05r03 NOAA-19 ascending Bayesian cloud-probability int8 development

## Outcome

Accepted `ncei_patmosx_v05r03_noaa19_asc_bayesian_cloud_probability_i8`. The family holds the native int8 `cloud_probability` variable of the NOAA Climate Data Record PATMOS-x v05r03 (AVHRR Pathfinder Atmospheres – Extended, NOAA/NESDIS and UW-Madison CIMSS, archived at NCEI). Each pixel is the posterior probability, from the CLAVR-x naive Bayesian cloud mask, that a pixel is cloudy.

This is a new quantity in the corpus. Nearby accepted families are all different quantities:
- categorical cloud type: `nrel_nsrdb_goes_v322_cloud_type_codes_i8`, `sentinel2_l2a_scene_classification_u8`;
- cloud-top pressure counts: `ncei_isccp_h_hxg_ir_cloud_top_pressure_codes_u8`;
- cloud-top height: `noaa_goes18_abi_l2_acha_fulldisk_cloud_top_height_u16`;
- station or model cloud cover: `dwd_cdc_hourly_total_cloud_cover_okta_u8`, `open_meteo_hourly_cloud_cover`.

No local or downstream family is a continuous cloud-probability raster. It is not a new modality, since 8-bit gridded satellite cloud products already exist.

## Source and rights

- Source: `https://www.ncei.noaa.gov/data/avhrr-reflectance-cloud-properties-patmos-extended/access/2015/patmosx_v05r03_NOAA-19_asc_dYYYYMMDD_c20170603.nc`
- Granules: 53 (day of year 1, 8, …, 365 of 2015), 10,115,625,748 bytes as whole files
- Pinning: per-file Content-Length, Apache ETag and Last-Modified in `sources.tsv`, enforced by HEAD and by `If-Range` on every range GET
- Bytes fetched: 202,283,665 bytes of range data (about 3.8 MB per granule)
- Rights: U.S. Government NOAA CDR. Every granule carries the global attribute `license = "No constraints on data access or use."`, which check, build and verify require.
- NCEI ISO record `gov.noaa.ncdc:C00837`: citation request (doi:10.7289/V56W982J plus Heidinger et al. 2014, BAMS 95:909-922), a "version superseded" recommendation and the standard NOAA no-warranty disclaimers. It states no use or redistribution restriction.

## Shape and conversion

Each natural record is one PATMOS-x L2b daily granule: the NOAA-19 ascending-node orbits of one UTC day, composited onto the global 0.1° equal-angle grid. The variable is `cloud_probability` with shape (1, 1800, 3600), stored as HDF5 signed int8:
- chunks of 1x361x361, compressed with shuffle + deflate;
- a version-1 B-tree index of exactly 50 chunks;
- scale 1/254, offset 0.5, valid range -127..127, `_FillValue` -128.

The recipe range-fetches three pieces of each granule: the metadata prefix, the B-tree node and the chunk runs. It pastes them into a sparse image whose reader refuses any read of an unfetched byte. It then inflates each chunk, pastes the tiles, clips the edge tiles (1800 = 4x361+356 rows, 3600 = 9x361+351 columns) and writes the stored int8 codes unchanged, in row-major (latitude, longitude) order. Fill -128 stays in place.

The descending node (night, IR-only classifier), the other platforms and the other 50 variables are excluded.

## Accepted output

- Series: `cloud_probability_i8` (primary, native_numeric, int8, little-endian)
- Primary samples: 53
- Values per sample: 6,480,000 (minimum = median = maximum)
- Primary values: 343,440,000
- Primary bytes: 343,440,000
- Global fill fraction: 0.18% (0.07–0.27% per grid)
- Global top code: 126 (P≈0.996), 47.8% (46–51% per grid)
- Distinct codes: 256 in every grid
- Compression of one grid: xz-6 ratio 0.356, zlib-9 ratio 0.395
- Strict v2: OK. Nearest family is `tr_ood:isccp_hxg_iprs_0000utc_u8` (fdist 0.284, d_bf 7.6%, c_top3 18.8%, gap 0.0%, not a clone). Redundant, sibling, fill and interleave lists are empty.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings.
- **Verify:** I ran `bash staging/<id>/verify.sh` myself. It passed: all 53 grids were re-derived along the creation-order-index, row-by-row path and byte-compared, statistics were recomputed, duplicates rejected and manifest totals checked.
- **Build is local:** build.sh and verify.sh make no network calls.
- **Shared reader:** `h5lite.py` is byte-identical to the copy in the accepted `ncei_ghrsst_acspo_g16_abi_l2p_dt_analysis_i8` recipe.
- **Bytes** (stdlib Python, from `/tmp/autocollect/<id>/`), on samples 20150101, 20150702 and 20151231:
  - Mean absolute neighbour difference across the 361-px tile boundaries matches the tile-interior difference, so stitching is correct.
  - Latitude-band profiles behave physically: polar-summer bands over sunlit snow and ice hold mostly intermediate probabilities.
  - The small excess at code 0 (P=0.5) sits in those polar bands, with a longest zero run of 57 px, so it is not padding.
  - Fill comes in orbital-gap runs of at most 272 px.
  - Consecutive weekly grids are 34–37% identical, against a chance level of 25.3%: no near-duplicates.
- **Rights:** I extracted every useLimitation, useConstraints and otherConstraints block from the downloaded ISO XML: citation and disclaimers only. The per-file license attribute is enforced on all 53 granules. No credentials appear in any script.
- **Novelty:** `novelty.py --url` crashed on an unrelated corpus URL containing brackets (`ValueError: Invalid IPv6 URL`). I re-ran it through a /tmp wrapper that skips unparseable URLs. No other recipe uses the PATMOS-x archive path. `--type`, `--instrument` and `--archive` each return 0 families, and term hits are different quantities only.
- **Housekeeping:**
  - `scripts/__pycache__` reappears after runs; `.gitignore` excludes it.
  - The card's "1st and 15th of each month" plan was replaced by weekly sampling (53 samples rather than 24). The manifest and README describe the realized scope correctly.
- **Caveat:** NCEI marks v5.3 "Version Superseded". The files remain archived and pinned, so this is a reproducibility note, not a rights issue.
