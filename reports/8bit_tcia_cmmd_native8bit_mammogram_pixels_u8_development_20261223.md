# TCIA CMMD native 8-bit mammogram pixels uint8 development — 2026-12-23

## Outcome

`tcia_cmmd_native8bit_mammogram_pixels_u8` is accepted. It holds 100 complete 2294×1914 native unsigned 8-bit full-field digital mammogram planes from 36 distinct patients of TCIA's Chinese Mammography Database (CMMD).

This recipe is distinct from the accepted `tcia_cmmd_mammography_u16`. That recipe collected the collection's single double-byte series: two images at about 8.79 MB per image. This recipe collects the collection's majority format: the 1,774 single-byte series, stored natively as BitsStored=8. It excludes the u16 series through a per-image FileSize bucket, so no source file is shared. It is the first 8-bit mammography in the corpus. Its novelty is new content in a known modality (projection radiography already exists at 8 bits as ChestX-ray14, and mammography at 16 bits), not a new modality.

## Source and rights

- Source: TCIA CMMD (DOI 10.7937/tcia.eqde-4b16, released 2021-04-06): 1,775 MG series, 5,202 images, one series per patient.
- Access: the public anonymous NBIA REST API v1. Selection and license come from `getSeries?Collection=CMMD`, and images from `getImageWithMD5Hash?SeriesInstanceUID=…`.
- License: CC BY 4.0. The collection page lists CC BY 4.0 for the MG DICOM images, and every one of the 1,775 catalog rows carries LicenseName "Creative Commons Attribution 4.0 International License" with the CC BY 4.0 URI. `download.sh` re-checks every row on each run.
- Attribution: Cui et al. (2021), CMMD, TCIA, plus the DOI. The TCIA usage policy (no re-identification) applies.
- Safety: the data is de-identified (PatientIdentityRemoved YES, BurnedInAnnotation NO). Only Pixel Data is emitted, and the index carries pseudonymous TCIA UIDs and laterality only.
- Integrity: the server builds the ZIPs on the fly, so they cannot be hash-pinned. Instead, every DICOM member must match the server's `md5hashes.csv`, the members of each series must sum to the pinned catalog FileSize, and build and verify enforce the member SHA-256 values recorded at download.

## Shape and conversion

- Selection, using metadata only: series whose FileSize/ImageCount lies in [4,390,716, 4,490,716] bytes (all 1,774 single-byte series, each at 4,393,146 B/image), sorted by SeriesInstanceUID, every 50th from index 0. That gives 36 series: 14 with 4 images and 22 with 2.
- Natural record: one DICOM MG For Presentation instance, i.e. one complete CC or MLO view of one breast.
- Decode: a stdlib Explicit VR LE walker that skips sequences structurally and must consume the file exactly. Each instance must match a fixed schema:
  - TS 1.2.840.10008.1.2.1 and the MG For Presentation SOP class;
  - SamplesPerPixel 1, MONOCHROME2, 2294×1914;
  - Bits 8/8/7 and PixelRepresentation 0;
  - LossyImageCompression 00 and identity rescale;
  - Pixel Data as the final 4,390,716-byte OB element.
- Pixel Data is copied byte for byte in row-major order. There is no windowing, inversion, crop, flip or mask, and any deviating instance fails the recipe.
- The values are the published presentation grey levels: DERIVED\PRIMARY, PixelIntensityRelationship LOG with sign -1, and WC 128 / WW 256 "Full width of 8 bit data". The hospital-side 8-bit processing is undocumented, and the recipe makes no claim about it.
- Background: the area outside the breast is stored as exact zero, 48.1–90.2% per image and 71.7% overall. It is kept as stored.

## Accepted output

- Series: 1 (`cmmd_mammogram_pixel_u8`, primary, native_numeric, uint8)
- Samples: 100 (36 patients; laterality 54 L / 46 R)
- Values per sample: 4,390,716 (2294 × 1914)
- Primary values and bytes: 439,071,600
- Source DICOM bytes: 439,314,600; realized download 102,028,074 bytes (36 ZIPs plus the 1.2 MB catalog)
- Per-image zero fraction: min 0.481, median 0.726, max 0.902 (23 images at 0.80 or more)
- Per-image maximum: 171–255; distinct values 158–256; adjacent-value transitions 400,748–2,163,336
- 100 distinct pixel SHA-256 values
- Strict v2: OK; best_bf 3.53 (zl.sparse_num); gap_pct 0.15; nearest family tr_ood:cassini_radar_bidr_sigma0_db_u8 at fdist 0.2145 (not a clone)

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, which I ran myself: verify_ok (36 series, 100 images, 439,071,600 bytes, zero fraction 0.7173, 54 L).
- Build and verify scripts: they read only local files, and no network or credential strings appear in them.
- Selection: `cmmd_u8.py select` on the stored catalog reproduces `pinned_series.tsv` exactly. The catalog has 1,775 rows, all MG, all CC BY 4.0 and all with the CMMD DOI. It holds 1,774 series at 4,393,146 B/image and 1 at 8,783,866 B/image.
- Headers: I parsed three series with my own walker and confirmed the claimed tags. Those include BurnedIn NO, PatientIdentityRemoved YES, Lossy 00, LOG with sign -1, SIGMOID VOI and the 0.0941 mm SCINTILLATOR detector.
- Bytes (12 samples):
  - Row-major geometry is confirmed: neighbour differences are about 1–4 at stride 1 and 1914, against 16–33 at stride 2294.
  - Tissue lies entirely on the side the laterality tag predicts.
  - Non-zero entropy is 6.4–7.1 bits, with few histogram gaps, so these are not widened codes.
- Duplicates: on a subsampled grid the closest pair differs by 4.6 mean grey levels, between different patients.
- Novelty: the term search matches only the u16 CMMD sibling and its downstream mirror. `novelty.py --url` crashed with an IPv6 parse bug, so I grepped manifests instead, and only the u16 recipe references CMMD; its series UID is excluded here. Neither the downstream 8-bit corpus nor the transformer u8 set contains mammography.
- Fill warning: justified. The zero value is the source's air or collimated background (exact zero across the whole half of the image away from the breast), the u16 sibling shows the same property, and it is documented.
- Rights: I opened the collection page and confirmed CC BY 4.0 for the MG DICOM images, with no non-commercial or data-use-agreement terms.
