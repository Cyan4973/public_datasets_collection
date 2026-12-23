# TCIA CMMD native 8-bit full-field digital mammogram pixels (uint8)

100 complete full-field digital mammograms (CC and MLO views) from 36 distinct
patients of The Chinese Mammography Database (CMMD) on The Cancer Imaging
Archive. Each sample is the complete DICOM Pixel Data plane of one mammogram:
2294 x 1914 uint8 grey levels in source row-major order (4,390,716 bytes).

## Source and license

- Collection: CMMD, https://www.cancerimagingarchive.net/collection/cmmd/,
  DOI https://doi.org/10.7937/tcia.eqde-4b16 (released 2021-04-06; 1,775 MG
  series, 5,202 images, one series per patient).
- License: **CC BY 4.0**. The collection page lists the MG DICOM images under
  CC BY 4.0, and every NBIA `getSeries` row for CMMD reports `LicenseName`
  "Creative Commons Attribution 4.0 International License" and `LicenseURI`
  https://creativecommons.org/licenses/by/4.0/. `download.sh` re-checks this
  on every row before fetching.
- Required attribution: Cui, C., Li, L., Cai, H., Fan, Z., Zhang, L., Dan, T.,
  Li, J., and Wang, J. (2021). The Chinese Mammography Database (CMMD): An
  online mammography database with biopsy confirmed types for machine
  diagnosis of breast. The Cancer Imaging Archive.
  https://doi.org/10.7937/tcia.eqde-4b16. Data hosted by TCIA.
- Access: public anonymous NBIA REST API v1. No credentials are needed.

## Selection

`scripts/cmmd_u8.py select` (run by `discover.sh`; re-checked by `download.sh`
against the live catalog each time):

1. Take the CMMD MG series whose `FileSize / ImageCount` falls in the
   single-byte 2294x1914 bucket, 4,390,716 to 4,490,716 bytes per image. Every
   one of the 1,774 single-byte series sits at exactly 4,393,146 bytes per
   image. The one double-byte series (about 8.79 MB per image), already
   collected as `tcia_cmmd_mammography_u16`, is excluded, so no file is shared
   with that recipe.
2. Sort by SeriesInstanceUID and take every 50th from index 0. That gives 36
   series: 22 hold 2 images and 14 hold 4, for 100 images. Every CMMD series is
   a different patient, so the 36 series are 36 distinct patients.

The result is pinned in `pinned_series.tsv`: UID, image count and catalog
FileSize total. The total output is 439,071,600 bytes. That is above the
downstream sampling budget of about 100 MB per family but well under the 1 GB
cap. Every 50th series was chosen to spread the samples over many patients
rather than to fill the cap.

## Download

`download.sh` stores the `getSeries` catalog JSON and asserts that it still
reproduces the pins and the license. It then fetches each series from
`getImageWithMD5Hash?SeriesInstanceUID=...`, which returns a deflate ZIP
holding `0000000k.dcm` plus a server-side `md5hashes.csv`.

- The ZIP is generated on the fly: member timestamps differ on each request,
  so ZIP hashes cannot be pinned.
- The server also ignores Range, so a partial ZIP cannot be resumed. Each
  archive (1-4 MB) is therefore refetched whole, with `--retry` and a stall
  guard (`--speed-limit 1024 --speed-time 120`) and no `--max-time`.
- Each archive must pass `check-zip` before it is accepted:
  - the exact member set must be present;
  - every DICOM member must match the server MD5;
  - the member sizes must sum to the pinned catalog FileSize;
  - every instance must pass the full pixel-schema parse and a degeneracy
    check.
- Member SHA-256 values are recorded in `downloads/<id>/inventory/` on the
  first fetch. Any refetch that differs fails, and build and verify enforce
  the recorded values.
- The realized download is 102,028,074 bytes (36 ZIPs plus the 1.2 MB catalog).

## Conversion

`scripts/dicom_walk.py` is a pure-stdlib Explicit VR Little Endian walker. It
handles 4-byte-length VRs and both defined-length and undefined-length
sequences and items (FFFE,E000 / E00D / E0DD), and must consume the file
exactly. It was self-tested on synthetic DICOM: nested sequences, a decoy Pixel
Data tag inside a sequence, and rejection of truncated, unterminated and
encapsulated files.

For each instance, `build.sh` asserts all of the following:

- TS 1.2.840.10008.1.2.1, SOP class MG For Presentation, Modality MG,
  `FOR PRESENTATION`, the pinned SeriesInstanceUID;
- SamplesPerPixel 1, MONOCHROME2, Rows 2294, Columns 1914;
- BitsAllocated 8, BitsStored 8, HighBit 7, PixelRepresentation 0;
- LossyImageCompression 00 and identity rescale;
- Pixel Data is the final native OB element of exactly 4,390,716 bytes.

It then copies the Pixel Data bytes unchanged to
`samples/<id>/cmmd_mammogram_pixel_u8/sNN_0000000k.bin`. No windowing,
inversion, cropping, masking, flipping or normalization is applied. Any
deviating instance fails the whole recipe; nothing is skipped or mixed.

`verify.sh` does not use the walker. It re-derives each sample independently:

- it takes Pixel Data from the file tail and checks the preceding 12-byte
  (7FE0,0010) OB header;
- it re-reads the schema tags with a naive tag-pattern scan that rejects
  ambiguous matches;
- it rechecks the server MD5s and the inventory SHA-256 values;
- it recomputes every index field (histogram via `Counter`, transitions via run
  counting) and compares the index row for row;
- it checks manifest `sample_count` and `total_size_bytes`;
- it rejects duplicate, constant or degenerate planes.

## What the values are

These are the **published 8-bit "For Presentation" pixels**, which are CMMD's
native distributed representation. The headers declare:

- ImageType `DERIVED\PRIMARY`;
- PixelIntensityRelationship `LOG` (sign -1 in the probed headers);
- WindowCenter 128 / WindowWidth 256, explained as "Full width of 8 bit data",
  with a `SIGMOID` VOI LUT function;
- LossyImageCompression `00`;
- 0.0941 mm pixel spacing.

The hospital-side processing that produced the 8-bit images (vendor
presentation processing, any windowing or bit-depth reduction) is not
documented by the collection, and this recipe makes no claim about it.

The **zero background is real**. Outside the breast the stored value is exactly
0 for 48-90% of each image (71.7% over the 100 built images; 23 images are at
80% or more). This is the air or collimated region of the projection, not
padding, so it is kept. The Strict v2 fill warning (one value at 80% or more
of a sample) may be raised for those images. Inside the breast, values reach
171-255 depending on the image.

## Safety

CMMD is de-identified by TCIA (PatientIdentityRemoved YES, PS3.15 Annex E).
Only Pixel Data is emitted. The index carries TCIA's public pseudonymous
Series and SOP Instance UIDs, the source member name and ImageLaterality (L/R)
for provenance. It carries no patient IDs, ages, dates, diagnoses or clinical
data. Do not attempt re-identification; follow the TCIA data usage policy.

## Files

- `download.sh`, `build.sh`, `verify.sh`, `discover.sh`
- `pinned_series.tsv`: the 36 pinned series
- `scripts/dicom_walk.py`: the walker
- `scripts/cmmd_u8.py`: select, check-pins, check-zip, build
- `scripts/verify_cmmd_u8.py`: the independent verifier
- Logs: `$DATA_DIR/logs/tcia_cmmd_native8bit_mammogram_pixels_u8/`
