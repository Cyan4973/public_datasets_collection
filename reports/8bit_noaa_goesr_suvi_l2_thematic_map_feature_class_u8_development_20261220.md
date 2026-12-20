# GOES-R SUVI L2 thematic map feature class uint8 development

## Outcome

Accepted `noaa_goesr_suvi_l2_thematic_map_feature_class_u8`. It takes the operational NOAA NCEI GOES-R Series Solar Ultraviolet Imager (SUVI) Level-2 thematic map product (`suvi-l2-thmap`, doi:10.25921/D60Q-G238). Each sample is one complete 4-minute map: a full-disk 1280x1280, 2.5 arcsec/pixel helioprojective raster, with a per-pixel solar feature class assigned by NCEI's probabilistic concentric random-forest classifier from the six SUVI EUV composites (94/131/171/195/284/304 Å).

This is the first SUVI product and the first automated full-disk solar EUV segmentation in the corpus. The nearest local subject is `noaa_ncei_mcintosh_archive_synoptic_feature_map_u8`, which holds hand-drawn Carrington-longitude synoptic maps from 1964–2008. Those differ in code set, geometry, instrument and era. Categorical class rasters as such are already a known 8-bit modality (Sentinel-2 SCL, MRMS precipflag, Cloudnet target classification, segmentation label maps), so the novelty is a **new source**, not a new modality.

## Source and rights

- Source: NOAA NCEI Satellite Space Weather Archive, an anonymous S3-compatible bucket at `https://archive.data.noaa.gov/satellite-spaceweather/GOES-R/GOES-{16,18,19}/SUVI/suvi-l2-thmap/YYYY/MM/DD/`.
- Pinning: 140 objects pinned in `sources.tsv` by `discover.sh` (key, size 1,653,120, S3 ETag = MD5, LastModified, INST_ID, ORB_SLOT, DATA_SRC).
- Selection: every 15th day from 2021-01-01 to 2026-12-15. Per satellite, the first map at or after 12:00 UTC with EMPTY=F, DEGRADED=F and ECLIPSE=0. 90 satellite-days were skipped because the whole day carried DEGRADED=T in the Realtime stream; 205 days fell outside coverage.
- Licence basis: U.S. Government work (NOAA NCEI, 17 U.S.C. 105).
  - The NCEI ISO 19115-2 record `gov.noaa.ncei.swx:suvi-l2-goesr` explicitly covers the thematic maps. Its only constraints are a citation request and NOAA liability disclaimers.
  - The data.gov catalog record "GOES-R Series Solar Ultraviolet Imager (SUVI) Level 2 Products" is harvested from that same ISO record and declares `https://creativecommons.org/publicdomain/zero/1.0/`. This is the same basis as the accepted McIntosh recipe.
- ReadMe caveat: the SUVI L2 Full Maturity ReadMe (Nov 2026, MD5 pinned by `download.sh`) says "Do not redistribute these files. Refer all users to the NCEI file distribution site". The judge reads this as a request to obtain the files from NCEI, not a licence restriction on a public-domain work. The recipe fetches only from NCEI and the repository stores no files.
- Citation: Darnel, Seaton, Hsu (2018), doi:10.25921/D60Q-G238.

## Shape and conversion

- Natural record: one SUVI L2 thematic-map FITS file.
- Parsing: header cards are read in 2880-byte blocks up to END. The parser requires SIMPLE, BITPIX=8, NAXIS=2, 1280x1280, no BZERO/BSCALE/BLANK, and TITLE "SUVI Level 2 Thematic Map Image".
- Output: the 1,638,400-byte primary image is copied unchanged in FITS storage order (NAXIS1 fastest).
- Validation only, not emitted: the BINTABLE label extension (TFORM `B` + `22A`, 9 rows: 0 unlabeled, 1 empty_outer_space, 3 bright_region, 4 filament, 5 prominence, 6 coronal_hole, 7 quiet_sun, 8 limb, 9 flare) is decoded and must match exactly in every file.
- Further checks:
  - DATASUM for the image and the table
  - code set {0,1,3..9}
  - DATE-BEG and INST_ID consistent with the file name
- Skip policy, shared by build and verify: EMPTY/DEGRADED maps, mode share ≥ 0.95, or fewer than 3 codes. Nothing was skipped.
- Streams: dr_ (Realtime) and dn_ (NCEI science run), versions v1-0-2/v1-0-3. The classifier models are rf_prob_model_g16, g16_sk15, g18_sk15 and g19_sk15. All use the same algorithm and code table, with consistent class shares.

## Accepted output

- Series: `thematic_class_u8`, uint8, role primary, native_numeric.
- Primary samples: 140 (GOES-16 38, GOES-18 60, GOES-19 42).
- Orbital slots: GOES-East 79, GOES-West 60, GOES-Test 1.
- Streams: dn_ v1-0-3 82, dr_ v1-0-3 35, dr_ v1-0-2 23.
- Primary values = bytes: 229,376,000.
- Sample size: 1,638,400 values (min = median = max).
- Time span: 2021-04-16T12:00 to 2026-12-01T12:08 UTC.
- Pooled class shares: 1 69.40%, 7 25.03%, 3 3.47%, 6 0.93%, 5 0.58%, 8 0.57%, 4 0.04%, 9 < 0.01%.
- Per-map class presence: code 9 in 10 maps, code 0 in none.
- Per-map mode share: 0.652–0.709.
- Per-sample zlib ratio: 0.0061 / 0.0096 / 0.0176 (min / median / max).
- Downloaded bytes: 231,662,719 (140 × 1,653,120 plus 206 KB of evidence).
- Aggregate SHA-256 of samples in sample_path order: `a5f02cca40373bef172c8654a95edc510eca4da6df84f503e8608e770ba0a498`.
- Strict v2 (driver): OK. Nearest `tr_train:cov_col_55` at fdist 0.2998, best_bf 158.75, gap_pct 10.74. No redundant series, sibling clones, fill warnings or interleave warnings.

Known product caveats are disclosed in the README and kept, since this is the product NCEI distributes:

- G16 registration is accurate only to about ±2 px.
- 73 maps postdate the 2025-05-21 L1b radiometric-unit bug.
- DEGRADED thinning leaves G16 with 4 maps in 2023 and G18 with 6 maps in 2022–23.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings.
- **Verify:** `bash staging/<id>/verify.sh` passed: 140 samples, 0 skipped, 229,376,000 bytes, independent decoder, byte and index-field equality.
- **Scripts:** read in full. build.sh uses only local files. download.sh is curl-only and contacts only NCEI endpoints. No credentials appear anywhere.
- **Headers:** dumped a G19 file myself. BITPIX=8, 1280x1280, data at byte 8640, DIAM_SUN 778.5 px, ALGORTHM/TRAINING present.
- **Bytes:** checked with stdlib Python.
  - Codes are {1,3..9}. Non-space rows span about 228–1043, matching the disk plus off-limb corona.
  - There are 7–11 runs per row, and the centre-row run profile has the expected space/prominence/bright/quiet/filament sequence.
  - Class shares are stable across satellites, models and the pre/post-bug periods.
- **Near-duplicates:** checked same-instant G16/G18 and G18/G19 pairs (57 of 82 selection days have two satellites).
  - They differ in 1.5–2% of all pixels and 22–25% of feature pixels.
  - Joint xz explains about 0% of one map from its partner, the same as for maps 15 days apart. They are not byte-level near-duplicates.
- **Rights:** read the ISO XML constraints and the ReadMe PDF (data-use section on p.6) myself. Found the data.gov record for the same ISO identifier, which declares CC0 1.0.
- **Novelty:** `novelty.py --terms` matched nothing outside this candidate. `--type/--instrument/--archive` returned 0/0/0. `--url` crashes on a pre-existing malformed URL in the recipe set (tooling bug), so I grepped the manifests for the archive host myself; there were no hits.
- **Novelty label:** relabelled from the card's `new_modality` to `new_source`, because 8-bit categorical class rasters already exist locally.
- **Optional hardening (not required):** a future maintenance pass could also make download.sh check the data.gov CC0 declaration, as the McIntosh recipe does.
