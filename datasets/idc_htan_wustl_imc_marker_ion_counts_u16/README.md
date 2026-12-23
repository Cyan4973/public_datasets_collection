# HTAN-WUSTL Imaging Mass Cytometry: Histone H3 ion-count images (uint16)

Native uint16 per-pixel ion counts of the anti-Histone H3 channel of every
Imaging Mass Cytometry (IMC) region of interest (ROI) in the HTAN-WUSTL
collection (human pancreatic ductal adenocarcinoma) of NCI Imaging Data
Commons (IDC). One sample = one complete ROI channel image, copied byte for
byte from the uncompressed single-frame DICOM PixelData.

- Source: IDC collection `htan_wustl`, SM series with SeriesDescription `IMC`
  (HTAN-WUSTL `IMC_Final` OME-TIFF files converted by PixelMed TIFFToDicom),
  hosted at `https://idc-open-data.s3.amazonaws.com/<crdc_series_uuid>/<crdc_instance_uuid>.dcm`.
- License: CC BY 4.0. IDC API `GET /v3/collections/htan_wustl` reports
  `licenses: [{license_short_name: "CC BY 4.0", series: 228}]`, and the IDC
  `/sql` table `index` reports `CC BY 4.0` for each of the 78 series.
  `download.sh` re-fetches both and fails otherwise. Cite Zenodo
  10.5281/zenodo.12689993 (DICOM conversion), IDC (Fedorov et al. 2023) and
  HTAN-WUSTL.
- Scope: all 78 IMC ROIs (9 patients). There are 37 ROIs from the 27-channel
  panel and 41 from the 28-channel panel; both panels contain Histone H3 at
  OpticalPathIdentifier 45. ROI sizes run from 54x84 to 1551x1165 px.
  Totals: 78 samples, 44,821,530 values, 89,643,060 bytes; median 395,676
  values per sample (4,536 to 1,806,915). Realized per-ROI maxima are
  75 to 27,222; 3,041,557 values (6.79%) are above 255; three ROIs have a
  maximum of 255 or less; no value is 65535. Zero share per ROI is
  0.07% to 53.9% (7.5% overall).
- Download: 78 whole objects, 90,265,594 bytes, plus a few KB of license JSON.

## Files

- `instances.tsv`: the pinned list. One row per ROI with ROI number, IDC
  UUIDs, SOP/Series UIDs, optical path, Rows/Columns, object size, S3 ETag
  (single-part MD5) and PixelData offset. The `patient_id` column holds the
  de-identified HTAN participant ID; it is used only to check headers.
- `discover.sh`, `scripts/discover.py`: authoring-time discovery that produced
  `instances.tsv` (IDC `/sql` + 12 KiB header range GETs + HEAD). Not part
  of download/build/verify.
- `scripts/dicom_imc.py`: pure-stdlib explicit-VR-LE DICOM walker and the
  instance checks, with a synthetic self-test that covers sequences of
  defined and undefined length, the trailer, multi-frame, matrix mismatch,
  BitsStored, wrong OW length and truncation.
- `scripts/recipe.py`: object validation (size, MD5, header, degeneracy) and
  the build.
- `scripts/verify_samples.py`: independent check. It does not import the
  build code; it finds PixelData by byte search, compares the bytes,
  recomputes statistics and index fields, and checks manifest counts, the
  license evidence and that no patient ID appears in the index.

## Conversion

PixelData is native little-endian uint16 (OW, BitsAllocated 16,
BitsStored 16, PixelRepresentation 0, MONOCHROME2, one frame equal to the
total pixel matrix). The bytes `[pixel_offset, pixel_offset + 2*Rows*Columns)`
are written unchanged as `samples/<id>/imc_histone_h3_ion_counts_u16/roiNN_<crdc_instance_uuid>.bin`,
row-major. There is no rescale, remap or narrowing. Each index row records
the per-sample min, max, mean, distinct-value count, zero share, mode value
and share, the count and share of values above 255, and the count of 65535
values.

## Why Histone H3 and not the 8 coded markers of the candidate card

The card proposed the 8 antibody markers that `sm_instance_index` codes as
staining substances (CD3, CD4, CD20, CD45, CD45RO, Ki-67, Vimentin, SMA).
Probes on 2026-12-22 took 128 KiB mid-image windows from 100 random marker
instances (6.5 M values). 81% of the values were 0, only 17 values were
above 255 (max 734), and none were 65535. Most markers peak below 30 counts.
That is 8-bit-range data in a 16-bit container, and most samples would
trigger fill warnings (one value >= 80%).

Header probes of all 1,482 uncoded instances showed that every ROI has
exactly one `Histone H3` channel. This channel is dense and uses the 16-bit
range genuinely. In 16 whole-ROI probes: zero share 0.3-43%, maxima 212 to
11,218, 9.4% of values above 255, 128 to 2,627 distinct values per ROI.
Across the 78 mid-image windows, 6.3% of values were above 255. It is a
single stain and a single counting process, so it forms one homogeneous
series. It is acquired in the same IMC runs as the coded markers.

## Homogeneity and quality notes

- The material is one quantity from one site and one pipeline: one channel,
  one metal tag position (optical path 45), one storage format.
- The two panel versions differ in ROI size (27-channel panel ROIs are about
  0.4-1.8 Mpx; 28-channel panel ROIs about 0.09-0.8 Mpx, plus three tiny
  27-channel ROIs of 4.5k-15k px). Value distributions overlap: per-ROI mean
  counts are 5-270 in both panels.
- Staining intensity varies naturally across ROIs. A few weakly stained ROIs
  have up to about 55% zeros and maxima below 255. They are kept: they are
  natural records, and they stay under the degeneracy rule (< 16 distinct
  values or one value >= 80% is fatal).
- Strict v2 gate on the built output (`tools/autocollect/strict_v2.py gate`):
  verdict OK, with no sibling clones, fill warnings or interleave warnings.
  The series has mode share 0.20, best_bf 2.40 (top op `zl.delta_int`) and
  a production gap of -0.65%. Nearest neighbours: MESSENGER FIPS
  time-of-flight (fdist 0.176, d_bf 0.167), bbbc039 microscopy
  (fdist 0.187, but d_bf 0.048 and c_top3 0.054, so it compresses
  similarly), azure_llm2024 generated tokens (fdist 0.190) and Fermi GBM
  CSPEC counts (fdist 0.199). None are clones: fdist is above 0.15 for
  every neighbour.

## Running

```
bash staging/idc_htan_wustl_imc_marker_ion_counts_u16/download.sh
bash staging/idc_htan_wustl_imc_marker_ion_counts_u16/build.sh
bash staging/idc_htan_wustl_imc_marker_ion_counts_u16/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/idc_htan_wustl_imc_marker_ion_counts_u16/`.
