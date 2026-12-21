# EA1141 GE Senographe Pristina raw DBT projection uint16 development

## Outcome

Accepted `idc_ea1141_ge_pristina_dbt_raw_projection_u16`: 56 complete raw digital breast tomosynthesis (DBT) projection exposures from the ECOG-ACRIN EA1141 collection (TCIA, mirrored by NCI Imaging Data Commons).

Each sample is the full Pixel Data plane of one GE Senographe Pristina `3D_PROJ` DICOM instance:
- MG For Processing;
- `ImageType ORIGINAL\PRIMARY\TOMO_PROJ\PROJECTION`;
- PixelIntensityRelationship `LIN`;
- 2850 × 2394 pixels, 16 bits allocated, 14 stored;
- unsigned, identity rescale.

This is new content in a modality the corpus already has (X-ray projection imaging), not a new modality. The nearest local families hold different quantities:
- `tcia_cmmd_mammography_u16`: processed for-presentation 2D mammograms.
- `tcia_ldct_siemens_ct_projections_u16`: log-converted CT line integrals.

Strict v2 measured the family as STRONG.

## Source and rights

- Collection: *Abbreviated Breast MRI and Digital Tomosynthesis Mammography in Screening Women With Dense Breasts (EA1141)*, Version 2, DOI 10.7937/2bas-hr33.
- License: CC BY 4.0.
  - The TCIA collection page lists the image data (MR, MG, CT DICOM) under CC BY 4.0, with no limited-access tier.
  - The IDC v3 `/sql` index reports `license_short_name = 'CC BY 4.0'` and `source_DOI = 10.7937/2bas-hr33` for all 177 Pristina `3D_PROJ` series.
  - `download.sh` re-checks both for every pinned series on each run.
- Access: anonymous HTTPS from the AWS Open Data bucket `idc-open-data`, one object per instance. The S3 ETag equals the plain MD5.
- Safety: de-identified clinical imaging.
  - BurnedInAnnotation `NO` is enforced, and only Pixel Data enters the samples.
  - The manifest flags sensitive and personal data, following the `tcia_cmmd_mammography_u16` precedent.

## Shape and conversion

Population and natural record:
- The population is 177 series with 9 projections each: 1,593 projections, about 21.7 GB.
- The natural record is one projection instance, which is 13.65 MB.

Selection:
- The selection is deterministic, hash-ordered and pinned in `pinned_projections.tsv` (SHA-256 `371d4c31…`, enforced by `download.sh`).
- Round 1 takes the central projection of one series per patient, for all 35 patients.
- Round 2 takes the extreme-angle projection (±11.7–14.65°) of a second series for 21 patients, preferring a different laterality and view.
- One projection per series, so there are no near-sibling angles of the same compressed breast.
- Series whose estimated 16383 share was above 0.70 (five series) were skipped at discovery.

Conversion:
- A pure-stdlib explicit-VR walker validates the full regime per object.
- The 13,645,800-byte OW Pixel Data is then copied verbatim.
- No inversion (MONOCHROME1 kept), windowing, rescaling, cropping or tiling.

The value 16383 (the 14-bit ceiling) has two sources:
- GE's fill for the rectangular shutter/collimated area. An exposed fraction of 0.6435 gives exactly 0.356474 ceiling share; 0.3359 gives 0.664.
- Genuinely saturated open-field direct exposure.

It is kept as stored, in line with the missing-value policy. Build and verify fail if any plane reaches 0.80.

## Accepted output

- Primary samples: 56, from 56 distinct series and 35 of 35 patients.
- Values per sample: 6,822,900 (13,645,800 bytes).
- Primary values: 382,082,400.
- Primary bytes: 764,164,800.
- Download: 56 objects, 764,413,570 bytes, plus one ~85 KB SQL listing.
- Value range: 0..16383.
- 16383 share per plane: 0.000–0.682; overall 0.455.
- Views: R-MLO 18, L-MLO 14, R-CC 13, L-CC 11.
- Software versions: 2.1.11 (35 samples), 1.50 (15), 2.3.0 (6).
- Strict v2: STRONG.
  - best_bf 2.6554, top operation `zl.delta_int`, transformer gap −4.6%.
  - Nearest family: `tr_ood:ctu_uhb_ctg_fhr_u16` at fdist 0.4537.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

### Documentation corrections (no repair needed)

- **Share clusters.** The README attributes the ~0.67 share cluster to "open field with saturated background". For planes 1, 7, 24 and 31 (and their round-2 counterparts) it is instead a narrow rectangular shutter with exposed fraction 0.336. Saturation explains the other high-share planes.
- **Direct-exposure range.** The manifest's "direct exposure roughly 11000–15500" is too narrow. The direct-exposure plateau depends on technique and runs from about 3,300 (plane 6) through about 7,300 (plane 30) to about 14,100 (plane 16) or saturation. Breast tissue sits around 380–1,500.

## Judge checks

- **Gate.** `gate.py staging/idc_ea1141_ge_pristina_dbt_raw_projection_u16`: PASS, no warnings.
- **verify.sh.** Re-run by the judge: PASS in 79 s, reporting 56 projections, 35 patients, 56 series, range 0..16383 and ceiling share 0.000..0.682.
- **Local-only build.** `build.sh`, `verify.sh` and `dbt_dicom.py` contain no network calls.
- **Download provenance.** The download log shows the driver fetched all 56 objects with the current script (license check ok). The pin-file SHA-256 matches `download.sh`.
- **Bytes.** Checked on all 56 planes with `array('H')`:
  - The low-bit split between odd and even is 0.497–0.502, so the 14-bit width is honest with no widened codes.
  - Horizontal and vertical neighbour MAD are similar (25–73), against 41–5,647 at wrong strides, confirming geometry and byte order.
  - Spatial row and column profiles confirm the rectangular shutter layout.
  - The non-ceiling signal is noisy, with no non-ceiling value above 0.41% of a plane, so there is no second fill value.
  - Same-patient pairs always differ in laterality or view.
- **Rights.** The TCIA EA1141 page was fetched and shows CC BY 4.0 for the image row. All 177 cached IDC index rows show CC BY 4.0 and DOI 10.7937/2bas-hr33. No credentials appear in any script.
- **Novelty.**
  - `novelty.py` on the IDC/TCIA hosts and on the terms tomosynthesis/ea1141/pristina/dbt/senographe found no registry or downstream match.
  - `--type ct_projection` lists only LDCT (16-bit) and two 32-bit families.
  - `--instrument` and `--archive` return no matches.
  - The vocabulary shows `projection_radiograph` at 16 bits holding only processed CMMD mammograms and chest CR.
