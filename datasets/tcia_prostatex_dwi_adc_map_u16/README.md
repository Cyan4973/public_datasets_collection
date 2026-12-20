# tcia_prostatex_dwi_adc_map_u16

Scanner-computed **apparent diffusion coefficient (ADC) maps** of the prostate
from TCIA's SPIE-AAPM PROSTATEx collection (CC BY 3.0). The recipe emits one
complete ADC series volume per distinct patient (288 volumes), as native 12-bit
values stored in little-endian uint16, in units of 10^-6 mm^2/s.

- Source: <https://www.cancerimagingarchive.net/collection/prostatex/>,
  DOI [10.7937/K9TCIA.2017.MURS5CL](https://doi.org/10.7937/K9TCIA.2017.MURS5CL)
- Access: public anonymous NBIA REST API v1 (`getSeries`, `getImage`)
- License: CC BY 3.0. The collection page, every NBIA series row and the
  LICENSE member of every zip state it. TCIA's data usage policy applies.
- Citation (required by TCIA): Litjens G, Debats O, Barentsz J, Karssemeijer
  N, Huisman H (2017). *SPIE-AAPM PROSTATEx Challenge Data (Version 2)*. The
  Cancer Imaging Archive. doi:10.7937/K9TCIA.2017.MURS5CL. Publication:
  Litjens et al. (2014), *Computer-Aided Detection of Prostate Cancer in MRI*,
  IEEE TMI 33(5):1083-1092, doi:10.1109/TMI.2014.2303821.

## Material

All volumes come from one regime. The scanner is a Siemens MAGNETOM Skyra 3T
running syngo MR D11, with protocol `ep2d_diff_tra`: single-shot EPI DWI at
b = 50/400/800 s/mm^2 with dynamic distortion correction. The ADC map is
computed by the scanner, with ImageType `DERIVED\PRIMARY\DIFFUSION\ADC\DIS2D`
and SequenceName `*ep_b50_800`. Voxels are 2 x 2 mm in-plane and transverse.
Slices are contiguous (SliceThickness = SpacingBetweenSlices): 3 mm in 272
volumes and 3.3-5.0 mm in 16 (3.3 mm x1, 3.5 mm x10, 4.0 mm x2, 4.5 mm x2,
5.0 mm x1). The index records `slice_spacing_mm` for each sample. The matrix
is 128 x 84 (or 128 x 120 for 15 series), with 18-25 slices. The protocol
varies a little from patient to patient. TE is 63 ms in every volume, the
operator adjusted TR within 2700-3300 ms, and slice thickness is 3-5 mm. The
scanner computes every ADC map from b-images that share one TR, so the
quantity and its unit are the same throughout. A value of 0 is the scanner's background mask. Tissue values
mostly lie between 300 and 3000, with clipping at 4095 in 102 of 288 volumes (996 voxels in all).

The description is either `ep2d_diff_tra_DYNDIST_ADC` (230 pinned) or
`ep2d_diff_tra_DYNDIST_MIX_ADC` (58 pinned). Headers of both are
identical in sequence, ImageType, geometry and pixel schema.

## Selection (`discover.py`, reproducible with `discover.sh`)

The rule is applied to `getSeries?Collection=PROSTATEx`, which listed 18,485
series and 346 patients on 2026-12-20:

| step | count |
|---|---|
| series whose description contains "ADC" | 356 (346 patients) |
| Skyra, syngo MR D11, ep2d_diff_tra, description exactly DYNDIST_ADC / DYNDIST_MIX_ADC, CC BY 3.0 | 292 (288 patients) |
| one per patient (lowest SeriesNumber, tie-break smallest UID) | **288** |

Dropped same-patient duplicates: ProstateX-0025, -0031, -0190 and -0318.

The 64 excluded ADC-named series are:
- 32 `diff tra b 50 500 800 WIP511b alle spoelen_ADC` (TrioTim)
- 23 `diffusie-3Scan-4bval_fs_ADC` (TrioTim, 4 b-values)
- 4 other TrioTim one-offs: `ADC_high bvalue`, `3Scan-4bval spair`, `MDDW-12dir` and `b1400`
- 5 Skyra one-offs: 3 `Noise0` DYNDIST variants, `ADC_S3_1` and `ADC_S3_2`

DWI b-images, calculated-b images, T2, PD and Ktrans are never fetched.

`pinned_series.tsv` (SHA-256 `e24490876f9f...c467d`) fixes, per series:
PatientID, Study and Series UIDs, SeriesNumber, description, ImageCount and
FileSize. FileSize is the total of the DICOM member bytes: 146,553,020 bytes
over 5,581 slices.

## Pipeline

- `download.sh` first fetches the collection listing and re-checks every
  pinned row: license, DOI, scanner, protocol, SeriesNumber, ImageCount and
  FileSize. It then fetches each `getImage` zip whole. The server ignores
  Range, and member timestamps change on every request, so zip bytes are not
  stable. Each zip goes into a `.part` file and is fully validated before it
  is renamed:
  - zip CRCs
  - the LICENSE text states CC BY 3.0
  - the DICOM count equals ImageCount and the DICOM bytes equal FileSize
  - every slice's header and pixel schema
  - the series geometry

  It ends by writing `download_inventory.json`, a per-member SHA-256
  inventory. A re-run fails if the members change. The realized download
  was 78.8 MB: 61.0 MB of zips plus the 17 MB listing.
- `build.sh` runs `scripts/adc_dicom.py`, a pure-stdlib explicit-VR walker
  that handles undefined-length sequences and is self-tested on synthetic
  DICOM. For each series it:
  - asserts transfer syntax `1.2.840.10008.1.2.1`, BitsAllocated 16,
    BitsStored 12, HighBit 11, PixelRepresentation 0, MONOCHROME2, no
    non-identity rescale, identical Rows/Columns, and max <= 4095
  - sorts the slices by InstanceNumber
  - checks that the ImagePositionPatient projection onto the slice normal
    advances by one uniform step equal to the series' SpacingBetweenSlices
    (3 mm in 272 series, 3.3-5.0 mm in 16) per InstanceNumber step
  - writes the concatenated native Pixel Data as one sample:
    `samples/<id>/prostatex_skyra_adc_map_u16/<ordinal>_<PatientID>_s<SeriesNumber>.bin`

  The index records shape, min/max, distinct count, zero fraction, 4095
  saturation count, SHA-256, PatientID/UIDs and any missing instance numbers.
  ProstateX-0038's archived series lacks instance 17: positions show an exact
  6 mm step there, and the volume is kept as archived.
- `verify.sh` runs `scripts/verify_adc.py`, which does not import the build
  module. It re-derives every volume with an independent fixed-pattern tag
  scan and compares it byte-for-byte with the samples. It also checks the
  index statistics, the inventory hashes and the manifest totals. It rejects
  constant, <64-distinct, >=95%-zero, >12-bit and duplicate volumes.

Background is kept: no cropping or masking. Realized volumes are 41.8-81.7% zero
(median 57.7%, 58.2% overall). Two volumes (ProstateX-0091 at 80.1%,
ProstateX-0306 at 81.7%) are above 80% zero (more below-threshold
background in the same field of view). They are kept, and the gate raised no fill warning.
