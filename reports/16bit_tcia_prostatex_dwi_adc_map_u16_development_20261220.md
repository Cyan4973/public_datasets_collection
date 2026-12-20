# TCIA PROSTATEx prostate DWI ADC map uint16 development

## Outcome

Accepted `tcia_prostatex_dwi_adc_map_u16`: scanner-computed apparent diffusion
coefficient (ADC) maps of the prostate from TCIA's SPIE-AAPM PROSTATEx
collection. The recipe emits one complete ADC series volume per distinct
patient, from a single Siemens MAGNETOM Skyra 3T `ep2d_diff_tra` protocol. The
values are the native 12-bit DICOM pixels stored in little-endian uint16.

This is the corpus's first quantitative diffusion-MRI parameter map at any
width. The local corpus already holds MRI as BOLD i16, T1w f32, FreeSurfer
T1 u8, DTI tensor f32 and k-space f32, and downstream holds BOLD i16. An ADC
map is a different quantity: a scanner-fitted physical diffusivity
(10^-6 mm^2/s) with a hard zero background mask. Novelty kind: `new_quantity`.
Strict v2 verdict: STRONG. The nearest family is the SPECT i16 volume, at
fdist 0.40 and d_bf 0.09; the top op is `zl.sparse_num` and gap_pct is -3.52%.

## Source and rights

- Source: TCIA PROSTATEx, Version 2 (2022/07/05), DOI 10.7937/K9TCIA.2017.MURS5CL
- Access: public anonymous NBIA REST API v1 (`getSeries?Collection=PROSTATEx`,
  `getImage?SeriesInstanceUID=...`)
- License: CC BY 3.0. The collection page lists the MR DICOM images under
  CC BY 3.0. All 18,485 listing rows carry LicenseURI
  `http://creativecommons.org/licenses/by/3.0/`, and the LICENSE member of
  every zip states "The PROSTATEx collection is distributed under the CC BY 3.0".
- Citation: Litjens et al. (2017), PROSTATEx Challenge Data. Publication:
  Litjens et al. (2014), IEEE TMI 33(5). The TCIA Data Usage Policy applies.
- Safety: de-identified public clinical MRI. Only Pixel Data is emitted; the
  pseudonymous PatientID and UIDs appear in the index for attribution only.

## Shape and conversion

Selection is done by `discover.py`, applied to the getSeries listing. It keeps
SIEMENS Skyra, syngo MR D11, ProtocolName `ep2d_diff_tra`, SeriesDescription
exactly `ep2d_diff_tra_DYNDIST_ADC` or `ep2d_diff_tra_DYNDIST_MIX_ADC`, and the
CC BY 3.0 license. That gives 292 series from 288 patients. One series is kept
per patient: the lowest SeriesNumber, tie-broken by the smallest UID. Four
same-patient duplicates are dropped (ProstateX-0025, -0031, -0190, -0318). 64
ADC-named series are excluded for homogeneity: TrioTim protocols, Noise0
variants and ADC_S3_*.

Each slice is parsed by a pure-stdlib explicit-VR walker, which asserts:

- transfer syntax 1.2.840.10008.1.2.1
- ImageType `DERIVED\PRIMARY\DIFFUSION\ADC\DIS2D`
- SequenceName `*ep_b50_800`
- BitsAllocated 16, BitsStored 12, HighBit 11, PixelRepresentation 0
- MONOCHROME2
- no rescale
- native OW Pixel Data as the final element
- max <= 4095

Slices are sorted by InstanceNumber. The ImagePositionPatient projection must
advance by the series' SpacingBetweenSlices: 3 mm in 272 series and 3.3-5.0 mm
in 16. The Pixel Data is concatenated unchanged as one `[slices, rows, cols]`
sample. Matrices are 128x84 (273 volumes) or 128x120 (15 volumes), with 18-25
slices. ProstateX-0038 lacks instance 17; its volume is kept as archived and
the gap is recorded in the index. The zero background mask and the 4095
saturation are kept as stored.

## Accepted output

- Pinned series / patients: 288 / 288 (230 DYNDIST_ADC, 58 DYNDIST_MIX_ADC)
- Slices: 5,581
- Primary samples: 288
- Primary values: 61,320,192
- Primary bytes: 122,640,384
- Minimum / median / maximum sample: 193,536 / 204,288 / 291,840 values
- Value range: 0-4095 (volume max 3,155-4,095; 102 volumes saturate, 996 voxels)
- Zero fraction per volume: 0.418 min, 0.577 median, 0.817 max (58.2% overall)
- Download: 61,029,082 bytes of zips + 17,010,721-byte listing
- Aggregate decoded SHA-256 (samples concatenated in index order):
  `38c360da31427d1597096f5fdd4f758c12224ed3f0f62d2da4eb1dc01aa89ded`

## Judge checks

- `gate.py` PASS with no warnings. I re-ran `verify.sh` myself: it re-derives
  every volume byte-for-byte with an independent tag scan, and its totals match
  the manifest.
- `discover.py` re-run on the local listing reproduces `pinned_series.tsv`
  byte-exactly. `build.sh` performs no network I/O.
- Bytes, from 8 samples spread across the index:
  - Nonzero medians are 1,100-1,265 and q99 is about 2,800-3,300. The
    histogram has a tissue mode at 1,000-1,500 and a fluid mode at 2,500-3,500,
    which is physical ADC.
  - The odd-value fraction is 0.50, so the codes are not widened. A mid-slice
    render shows pelvic anatomy.
  - All 5,581 slice payloads are unique. Consecutive volumes share at most
    0.05% equal nonzero voxels.
- Homogeneity, from a header scan of all 288 series:
  - Fixed across all series: NAvg 8, BW 1500, TE 63 ms, flip 90, ScanOptions
    PFP\FS, SequenceVariant SK\SP\OSP, and no Rescale tags.
  - TR varies with the operator within 2700-3300 ms. The slice thickness
    breakdown matches the index.
  - The ADC/MIX, 84/120-column and 3 mm/>3 mm subgroups have overlapping
    value distributions.
- Rights: I fetched the collection page and read the LICENSE member of a zip;
  the listing license fields are uniform.
- Novelty: `novelty.py` type/instrument/archive returns 0/0/0. A grep of the
  committed manifests, the registry and the ledger finds no PROSTATEx. The
  downstream 16-bit list has no MRI ADC. `novelty.py --url` crashes on an
  unrelated manifest URL ("Invalid IPv6 URL"), a tool bug, so URL matching was
  done by grep.
- The repair-cycle-1 documentation fixes for slice geometry are all present,
  and no stale "3 mm" claim remains.
