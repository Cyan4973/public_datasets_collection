# physionet_mps_czt_spect_volume_i16

Reconstructed **myocardial perfusion SPECT volumes** (99mTc-sestamibi)
from a GE Discovery NM 530c CZT multi-pinhole cardiac gamma camera, published
as the PhysioNet *Myocardial perfusion scintigraphy image database* 1.0.0
(UFG / Hospital Israelita Albert Einstein, Brazil). Each DICOM object holds one
50 x 70 x 70 volume (4.0 mm voxels). The recipe emits the native signed 16-bit
Pixel Data of each distinct object as one raw little-endian int16 sample of
245,000 values (490,000 bytes).

- Source: https://physionet.org/content/myocardial-perfusion-spect/1.0.0/
  (DOI 10.13026/ce2z-dw74, only version, published 2025-09-09)
- License: Open Data Commons Open Database License v1.0 (`LICENSE.txt`), open
  access policy: "Anyone can access the files, as long as they conform to the
  terms of the specified license." Attribution and share-alike apply to the
  database.
- Citation: Calixto, W., Nogueira, S., Luz, F., & Ortiz de Camargo, T. F.
  (2025). Myocardial perfusion scintigraphy image database (version 1.0.0).
  PhysioNet. https://doi.org/10.13026/ce2z-dw74

## What is downloaded

Only these files (about 50.8 MB):

- `DICOM/*.dcm`: 103 files, each pinned by name, size and sha256 in
  `scripts/dicom_pins.tsv`. The sha256 values equal the upstream
  `SHA256SUMS.txt`, and the recipe cross-checks them against that file.
- `SHA256SUMS.txt` (its own sha256 is pinned), `LICENSE.txt` and
  `data_description.txt`.

The download skips the `NIfTI/` preprocessed volumes and masks,
`demographics.csv`, `README.txt` and `extract_dicom_metadata.py`.

## Decode

`scripts/mps_spect.py` is a strict, pure-stdlib DICOM reader:

1. It checks the preamble and `DICM` at offset 128, then parses the
   explicit-VR file meta group (0002). The transfer syntax must be
   `1.2.840.10008.1.2` (implicit VR little endian), and the media SOP class
   must be NM Image Storage.
2. It walks the top-level data set element by element. Undefined-length
   sequences are skipped item by item, including nested ones.
3. It validates SOP class/instance (the instance must match the file name),
   modality NM, manufacturer GE MEDICAL SYSTEMS, ImageType RECON TOMO /
   EMISSION, software VNA-NORMATIZADOR, MONOCHROME2, SamplesPerPixel 1,
   Rows/Columns/NumberOfFrames 70/70/50, BitsAllocated/Stored/HighBit
   16/16/15, and PixelRepresentation 1 (signed).
4. Pixel Data (7FE0,0010) must be the final element and exactly 490,000 bytes.
   The recipe copies it byte-for-byte; the bytes are already little-endian
   int16 in frame-row-column order.

RescaleSlope/Intercept are absent in the probed files. If present, they are
recorded in the index and never applied. The `selftest` subcommand checks the
parser on synthetic objects: a valid one, one with nested undefined-length
sequences, and rejected variants (explicit-VR transfer syntax, wrong frame
count, short Pixel Data, a trailing element, bad magic, truncation).
`build.sh` runs this self-test before building.

## Duplicates and repeat studies

`data_description.txt` reports 83 unique patients, 101 studies and 103 DICOMs.
All 103 file sha256 values differ. The build also hashes each decoded Pixel
Data array. An exact duplicate of an earlier file (sorted by file name) is
dropped and listed in `filtered/<id>/ingest_stats.json`. Repeat studies of the
same pseudonymised patient are kept when their pixels differ. The stats file
reports the fraction of differing voxels for every such pair, plus counts of
distinct PatientID/StudyInstanceUID values. No identifiers are written to the
samples or the index.

Realized: 0 exact pixel duplicates, so all 103 volumes are kept. The headers
give 81 distinct PatientIDs and 81 StudyInstanceUIDs (the description says 83
patients and 101 studies); 32 files share a PatientID, giving 40 same-patient
pairs. Every such pair differs in 45.7-49.5% of voxels, about the whole
non-zero support, so these are separate acquisitions, not re-exports.

## Acquisition labels

`data_description.txt` says "rest-only protocols", but the per-file ImageID
(0054,0400) tag says otherwise: 81 `ReconRest`, 2 `ReconRest-1`, 6 `ReconRest
prone`, 8 `ReconStress gate` and 6 `ReconStress pron`. Files from the same patient also share
one StudyInstanceUID. All of them are the same
quantity (reconstructed 99mTc-MIBI uptake) from the same camera, collimator,
70x70x50 4 mm grid and normaliser, and their statistics match: zero fraction
0.50-0.55 and overlapping distinct-value ranges in every label group. So the
recipe keeps them in one series and records the label per sample as
`image_id` in the index. The series is not called "rest".

## Notes on the values

- **Normalisation is upstream.** The depositors' archive normaliser
  (`VNA-NORMATIZADOR v0.1.0`, SoftwareVersions tag) rescaled every volume to
  0..32767 before publication. The DICOM declares Smallest/LargestImagePixelValue
  0/32767 and window 16383/32767. So the stored int16 values are relative
  uptake intensities with a per-volume maximum of 32767, not absolute counts.
  This normalisation is part of the published pixel data. The recipe stores
  the published values unchanged and adds no remapping of its own.
- **Zero domination is expected.** 50.5-54.7% of each volume is exactly 0
  (median 52.2%). These voxels lie outside the
  reconstruction support or below the normaliser floor. They are real stored
  values of the reconstructed volume, so they are kept. The recipe does no
  crop or mask. The non-zero part is high-entropy: 2,339-19,374 distinct values
  per volume (median 14,207). Only one volume has fewer than 5,000.
- **Homogeneity:** one scanner model, one collimator (MPH_27_45), one tracer
  (rest plus some stress/prone views, see above), one reconstruction grid and one normaliser.
  `data_description.txt` states the metadata are identical across all 103
  DICOMs. The anonymised ManufacturerModelName tag reads `UFC`, so the recipe
  does not gate on the model string.

## Novelty

There is no SPECT or gamma-camera family in the corpus. The nearest families
are `tcia_lung_pet_ct_dx_u16` (whole-body PET, unsigned 16-bit, different
modality, scanner and normalisation) and the CT families
(`tcia_nsclc_radiomics_ct_i16`). `novelty.py` finds only the same host and
substring hits for "spect" in spectral datasets.

## Scripts

- `download.sh` fetches the pinned files with resumable curl, checks every
  sha256 and size, checks the ODbL text, then runs `mps_spect.py
  check-downloads`. That step re-checks the exact file set and parses every
  header.
- `build.sh` runs the self-test, then writes the samples, the index
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-decodes every pinned file and recomputes the deduplicated
  sample set. It byte-compares every sample and checks the index fields and
  min/max/distinct counts. It rejects volumes with fewer than 100 distinct
  values, a zero fraction above 0.9, or negative values.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/physionet_mps_czt_spect_volume_i16/`.
