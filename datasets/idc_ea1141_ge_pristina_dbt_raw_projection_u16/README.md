# EA1141 GE Senographe Pristina raw DBT projection views (uint16, 14 bits stored)

This recipe collects 56 complete raw digital breast tomosynthesis (DBT)
projection exposures from the ECOG-ACRIN EA1141 trial collection (TCIA,
mirrored by NCI Imaging Data Commons). Each sample is the full Pixel Data
plane of one DICOM instance: a single low-dose exposure at one tube angle,
2850 × 2394 pixels, stored as little-endian uint16 with 14 bits used
(0..16383). The 56 samples come from 56 distinct series and cover all 35
patients scanned on the GE Senographe Pristina.

## What the numbers are

The data are FOR PROCESSING detector images (`ImageType
ORIGINAL\PRIMARY\TOMO_PROJ\PROJECTION`, PixelIntensityRelationship `LIN`,
RescaleSlope 1, Intercept 0). They come from a GE Senographe Pristina
scintillator flat panel, at low kVp (34 kVp in the probed headers). A 3D_PROJ series holds 9
such exposures, swept over roughly ±12° to ±15°. They are not the processed
"for presentation" mammograms the corpus already has. Probed rows show three
value populations:

- breast tissue: about 500–3,000
- unattenuated direct exposure: about 11,000–15,500, or saturated at 16,383
  when the field is open
- the collimated or shuttered area, which GE writes as the 14-bit ceiling
  16,383

Values are copied as stored. They are MONOCHROME1 with PresentationLUTShape
INVERSE, and no inversion is applied. Nothing is windowed, cropped or
flat-field corrected. No DICOM metadata enters the samples.

## Source and license

- Collection: *Abbreviated Breast MRI and Digital Tomosynthesis Mammography in
  Screening Women With Dense Breasts (EA1141)*, Version 2, DOI
  [10.7937/2bas-hr33](https://doi.org/10.7937/2bas-hr33). The TCIA collection
  page lists the image data as **CC BY 4.0**.
- The IDC index (`/v3/sql`) reports `license_short_name = 'CC BY 4.0'` and
  `source_DOI = 10.7937/2bas-hr33` for all 177 Pristina 3D_PROJ series.
  `download.sh` re-checks both, plus identity and instance count, for every
  pinned series on each run.
- Access is anonymous. The TCIA page points to the Data Retriever, but the
  same DICOM objects are public on the AWS Open Data bucket `idc-open-data`
  (`https://idc-open-data.s3.amazonaws.com/<crdc_series_uuid>/<crdc_instance_uuid>.dcm`).
- Citation: Comstock C. et al. (2023), EA1141 (Version 2) [dataset], The
  Cancer Imaging Archive, https://doi.org/10.7937/2bas-hr33. Please also cite
  NCI Imaging Data Commons (Fedorov et al., RadioGraphics 2023).
- The images are de-identified clinical data. Follow the TCIA Data Usage
  Policy and do not attempt re-identification.

## Population and selection

IDC lists 177 series with `collection_id = 'ea1141'`,
`ManufacturerModelName = 'Senographe Pristina'` and
`SeriesDescription = '3D_PROJ'`. They cover 35 patients and 44 studies, with
9 instances per series (about 22 GB in total). Four 3D_PROJ-like series from
other models are excluded, as are the following separate regimes: 2D_RAW and
2D_PROC mammograms, ROUTINE3D/VOL reconstructions, Hologic Selenia, and other
GE models.

`scripts/discover.py` produced `pinned_projections.tsv`, and `download.sh`
enforces that file's SHA-256. The script needs network access and
`download.sh` never runs it. Discovery made about 1,400 small requests: 729
8 KiB header ranges (81 series × 9) plus 4.8 KB row ranges. The selection rule:

1. Order patients by `sha256("<dataset_id>:patient:<PatientID>")`, and each
   patient's series by `sha256("<dataset_id>:series:<SeriesInstanceUID>")`.
2. A series is eligible when:
   - all 9 instance headers pass the regime check below;
   - its instance numbers are 1..9 and its angles are distinct;
   - the chosen instance's estimated ceiling share is at most 0.70. The share
     is the fraction of pixels equal to 16383 in 10 complete rows
     (142 + 285·i), fetched by byte range.
3. **Round 1 (35 samples):** each patient contributes the *central*
   projection of its first eligible series, i.e. the instance with the
   smallest |DetectorSecondaryAngle (0018,1531)|.
4. **Round 2 (21 samples):** the first 21 patients each contribute the
   *extreme-angle* projection (largest |angle|) of their next eligible series.
   The rule prefers a different ImageLaterality and ViewPosition from the
   round-1 series, then a different laterality, then any.

Only one projection is taken per series, so no two samples are near-sibling
angles of the same compressed breast.

Realized pins:

- 56 series and 35 patients
- views: R-MLO 18, L-MLO 14, R-CC 13, L-CC 11
- software 2.1.11 (35 samples), 1.50 (15), 2.3.0 (6)
- extreme angles of ±11.7–11.8° or ±14.6°
- estimated ceiling shares from 0.00 to 0.68. They cluster at 0.36
  (shuttered field) and about 0.67 (open field with saturated background).
  Two open-field projections are not saturated at all (0.00).

Five distinct series were skipped for an estimated share above 0.70
(0.70–0.80). One IDC series
had no objects under its prefix and was skipped as well.

The full 1,593 projections (21.7 GB) exceed the 1 GB cap. This subset is
764 MB of complete natural records. Nothing is tiled or concatenated.

## Validation

`download.sh`:

- checks the pin file's SHA-256 and runs the parser self-test;
- re-checks license, DOI, identity and instance count on the IDC SQL API;
- probes liveness with a one-byte range GET;
- fetches each object with `curl -C - --speed-limit 1024 --speed-time 120`
  into a `.part` file. It then requires the exact pinned size, an MD5 equal
  to the pinned S3 ETag, the pinned header length and header SHA-256, a full
  regime check, and pixel statistics (below). Only then is the file renamed;
- writes `download_inventory.json` with each object's SHA-256.

Regime check (`scripts/dbt_dicom.py`, a pure-stdlib explicit-VR walker that
handles defined- and undefined-length sequences):

- Transfer syntax `1.2.840.10008.1.2.1`, SOP class MG For Processing,
  ImageType `ORIGINAL\PRIMARY\TOMO_PROJ\PROJECTION`, Modality MG,
  PresentationIntentType `FOR PROCESSING`
- GE HEALTHCARE / Senographe Pristina, SeriesDescription `3D_PROJ`, project
  tag EA1141, DetectorType SCINTILLATOR
- MONOCHROME1, LIN, samples per pixel 1, Rows 2850, Columns 2394,
  BitsAllocated 16, BitsStored 14, HighBit 13, PixelRepresentation 0,
  identity rescale
- BurnedInAnnotation NO, not lossy, a single frame
- Pixel Data is native OW of 13,645,800 bytes and is the last element of the
  object

Build and verify reject any plane with values above 16383, fewer than 512
distinct values, fewer than 1/4 distinct rows, or a 16383 share of 0.80 or
more. They also reject duplicate planes. `verify.sh` independently re-derives
everything:

- it finds Pixel Data with a tail locator and cross-checks it against the
  walker;
- it re-checks MD5 against the ETag and SHA-256 against the inventory;
- it compares each sample byte for byte;
- it recomputes every index row and the ingest statistics;
- it checks the manifest's `sample_count` and `total_size_bytes`, that every
  sample comes from a different series, and that all 35 patients are covered.

## Run

1. `bash staging/idc_ea1141_ge_pristina_dbt_raw_projection_u16/download.sh`:
   56 GETs of about 13.65 MB each, 764,413,570 bytes, plus one ~85 KB SQL call.
2. `bash staging/idc_ea1141_ge_pristina_dbt_raw_projection_u16/build.sh`
3. `bash staging/idc_ea1141_ge_pristina_dbt_raw_projection_u16/verify.sh`

Outputs, relative to `DATA_DIR` (default `.data`):

- `samples/idc_ea1141_ge_pristina_dbt_raw_projection_u16/pristina_dbt_projection_u16/dbt_proj_NN.bin`:
  56 files of 13,645,800 bytes (764,164,800 bytes, 382,082,400 values)
- `index/idc_ea1141_ge_pristina_dbt_raw_projection_u16/samples.jsonl`
- `filtered/idc_ea1141_ge_pristina_dbt_raw_projection_u16/ingest_stats.json`
- logs under `logs/idc_ea1141_ge_pristina_dbt_raw_projection_u16/`

## Novelty and caveats

- `novelty.py --terms tomosynthesis ea1141 pristina` finds no recipe,
  registry or downstream match. The nearest local families are
  `tcia_cmmd_mammography_u16` (processed for-presentation mammograms, 16
  bits stored), `tcia_covid19_ny_sbu_chest_cr_u16` (processed chest CR, 12
  bits) and `tcia_ldct_siemens_ct_projections_u16` (log-converted CT
  projection views). Raw linear low-dose DBT exposures, with a separated
  tissue/background bimodality and a ceiling-valued shutter area, have not
  been collected before. This is a new quantity within an existing modality
  (X-ray radiography), not a new modality.
- 16383 makes up roughly 36–68% of each plane, the shutter fill plus
  saturated background. That is a large constant run, but it is genuine
  stored detector output.
- Samples from the same patient (round 1 and round 2) show different breasts
  or views at different angles. Within the 3D_PROJ regime, they still share
  acquisition settings.
