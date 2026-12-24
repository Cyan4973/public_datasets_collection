# MRO CTX EDR SQROOT-companded 8-bit DN development

## Outcome

`nasa_pds_mro_ctx_edr_sqroot_companded_dn_u8` is accepted. It is the first MRO Context Camera (CTX) family in the corpus. Its samples are the raw Experimental Data Record images of Mars: pushbroom strips from a 5000-element linear CCD. On board, each pixel is digitized to 12 bits, mapped to 8 bits through the SQROOT companding table, compressed for downlink and decompressed on the ground.

The recipe is a new source and instrument in a modality the corpus already has: 8-bit raw space frames such as HiRISE LUT8, Cassini ISS LUT8, Voyager ISS, JunoCam and the Viking Lander camera. On the bytes it is far from all of them. Strict v2 measured it OK, with nearest fdist 0.254, and no planetary camera family is among its 10 nearest neighbours.

## Source and rights

- **Source:** NASA PDS Imaging Node, `https://planetarydata.jpl.nasa.gov/img/data/mro/ctx/`, data set `MRO-M-CTX-2-EDR-L0-V1.0`, 5,626 volumes (`mrox_0001 .. mrox_5626`).
- **Files:** 24 `<volume>/data/<PRODUCT_ID>.IMG` EDRs, 36,246,464 bytes each, 869,915,136 bytes in total.
  - The node publishes no checksums. Each file is pinned in `sources.tsv` by exact size and by the SHA-256 of its 5056-byte attached PDS3 label.
  - The label's IMAGE `CHECKSUM` (32-bit byte sum) is recomputed by download, build and verify, so the label hash pins the pixel content.
  - `download_plan.tsv` records each file's full SHA-256.
- **Evidence file:** `mrox_5509/aareadme.txt`, pinned at 9,099 bytes with MD5 `5714fcb59d9e18126bd5d5cd67255d0c`. It says the archive "was compiled for the National Aeronautics and Space Administration (NASA) by Malin Space Science Systems personnel" and carries no copyright or restriction text.
- **Rights:** NASA SMD Scientific Information Policy (public NASA PDS mission data). Information from SMD-funded research is held "as a public trust" and "made publicly available", and "mission data are released as soon as possible". This is the same basis as the accepted HiRISE, Voyager ISS, Cassini ISS and JunoCam PDS recipes. Credit: NASA/JPL/Malin Space Science Systems.

## Shape and conversion

Each natural record is one complete EDR image product: the full `IMAGE` object, `7168 x 5056` uint8, row-major (line = acquisition time, sample = CCD pixel). The scripts parse the attached label, seek to `(^IMAGE-1)*RECORD_BYTES = 5056`, read `LINES*LINE_SAMPLES` bytes, check the byte sum against the label checksum, and write the bytes unchanged.

- The label declares `LINE_PREFIX_BYTES = 0` and `LINE_SUFFIX_BYTES = 0`. The CTX SIS states that with `SAMPLING_FACTOR 1` and `SAMPLE_FIRST_PIXEL 0` each line contains 38 prefix and 18 suffix dark/masked pixels as part of the image, so they are kept as archived. Unlike HiRISE, where the prefix and suffix are separate line-prefix and line-suffix bytes, here they are image samples.
- **Selection** (`discover.py`, transcript in `discover.log`):
  - one evenly spaced volume per slot, `v = 1 + floor((2j+1)*5626/48)`, with fallback to `v+1..v+7`;
  - index filter: Mars target, 5056 samples, no summing, 3072-7168 lines, DATA_QUALITY OK, incidence < 80 deg;
  - candidates walked from a golden-ratio-rotated start; the first one whose label passes all checks is taken.
- **Label checks** (download, build, verify): SQROOT, SAMPLING_FACTOR 1, SAMPLE_FIRST_PIXEL 0, 8-bit unsigned, RECORD_BYTES 5056, `^IMAGE 2`, FILE_RECORDS = LINES + 1, CTX, MARS, data set id.
- **Exclusion rule** (build and verify, identical): drop a file if one DN covers ≥ 80% of its pixels, if it has fewer than 16 distinct DN, or if more than 2% of its lines are all zero.
- `INSTRUMENT_MODE_ID` (16 NIFL, 8 ITL) is not pinned. Per the SIS it is only the commanding mechanism.

## Accepted output

- Pinned source EDRs: 24 (one per slot; slots 0 and 1 fell through to mrox_0119 and mrox_0353)
- Excluded by the rule: 0
- Primary samples: 24
- Primary values and bytes: 869,793,792
- Sample size: 36,241,408 values each (shape `[7168, 5056]`)
- Coverage:
  - orbits 3,832 to 90,731, START_TIME 2007-05-22 to 2025-12-04;
  - centre latitudes -85.67 to +83.38, incidence 34.9 to 75.9 deg;
  - commanding: 16 NIFL, 8 ITL.
- DN range 0 to 189, 190 contiguous levels in aggregate (no empty internal codes), aggregate p1/p50/p99 = 24/89/158, top aggregate DN share 2.99%.
- Per sample: 51 to 122 distinct values (median 64.5), mode share 0.036 to 0.105, zero all-zero lines.
- Aggregate decoded SHA-256 (samples concatenated in index order): `6c7e37bc234c535afb7e8532d5932564915bedf9d90985ea7e9916078571568b`
- Strict v2 (best_bf 4.18, top operation `zl.range_pack`, gap -3.52%):
  - nearest families: AMPds2 apparent power factor u8 (fdist 0.254, d_bf 0.29, c_top3 0.70); DMSP OLS night visible (fdist 0.32-0.33, d_bf 0.30);
  - MPEG-2 slice quantiser scale is compression-equivalent (d_bf 0.0016, c_top3 0.080) but feature-distant (fdist 0.364), so it is not a clone;
  - no clones, siblings, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` gave PASS with no warnings (values = bytes = 869,793,792, median 36,241,408).
- **Verify:** `bash staging/<id>/verify.sh` succeeded (24 samples, 190 DN levels).
  - verify.py has its own regex label parser.
  - It re-slices each IMG and byte-compares the sample, recomputes the checksum, re-applies the exclusion rule, and checks index fields, duplicates, extra files and manifest totals.
  - build.sh and build.py read only local downloads and sources.tsv; curl appears only in download.sh.
- **Bytes:** standalone stdlib scripts under `/tmp/autocollect/<id>/` scanned all 24 samples.
  - Histograms are contiguous.
  - Imaging-column zero fraction is 0 and there are no saturated pixels.
  - Neighbour differences are below about 1 DN with coherent line-mean drift, so this is genuine imagery.
  - Edge-column means confirm the 37-38 prefix and 18 suffix dark columns at the black level, matching the SIS.
- **Compression homogeneity:** the SIS permits lossy transform compression and the EDR label does not record the mode. A 16-phase block-boundary test on every sample found no 8/16-pixel artifacts (horizontal max/mean 1.02-1.06, a constant CCD column phase; vertical 1.01-1.02). This fits the lossless predictive mode, which the SIS expects for the majority of images.
- **Label:** I read a real attached label (J17_051365_1497_XN_30S037W). Every keyword the recipe checks is present as documented, and the label contains no personal data beyond the mission's rationale text, which is never emitted.
- **Rights:** I fetched the NASA SMD policy page with curl (WebFetch was blocked for that domain) and quoted it above. The pinned AAREADME MD5 matches. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` matches no CTX family locally, in the registry or downstream.
  - `--url` crashes on a malformed corpus URL (a known tool bug), so I grepped datasets/, attempts/dataset_status.tsv and pipeline/candidates.tsv by hand: no manifest uses `/mro/ctx`.
  - `--type raw_space_frame` lists the other 8-bit planetary cameras; all are different instruments.
- **Strict v2:** I read `.data/pipeline/logs/<id>/zlsim_gate.20261224_023355.json`. No neighbour meets all four clone criteria.
- **Minor documentation imprecisions (not blocking):**
  - The `download.sh` header comment says "2007-2026"; the images end 2025-12-04.
  - The manifest's semantic_meaning says "losslessly or predictively compressed". The SIS options are lossless predictive or lossy transform, and the block test above shows the pinned images are not transform-coded.
- **Size:** at 870 MB the recipe uses most of the 1 GB headroom. The fixed 36 MB natural records plus the cap allow at most about 27 samples, so 24 is within the acceptable band and the samples are not tiled, per collect-not-prepare.
