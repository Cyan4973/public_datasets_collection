# TCIA Vestibular-Schwannoma-SEG GammaPlan RTSTRUCT contour coordinates (float64)

All 484 DICOM RT Structure Sets (RTSTRUCT) in TCIA's *Vestibular-Schwannoma-SEG*
collection (DOI 10.7937/TCIA.9YTJ-5Q73, CC BY 4.0). Each sample is one complete
structure set: every ContourData (3006,0050) vertex of every contour of every
ROI, in file order, as interleaved `x, y, z` float64 little-endian values in
millimetres in the DICOM patient coordinate system.

## What the numbers are

The structures were delineated in Elekta GammaPlan (10.2.1 for 483 series,
11.1.1 for one) on the T1-contrast and T2 MRI of 242 Gamma Knife vestibular
schwannoma studies. There are two structure sets per study, one per scan; they
use different slice lattices and share no coordinate values.

ROIs seen in probes: `TV` (tumour target volume), `Cochlea`, GammaPlan's
`*Skull` outline structure, and in some studies extra follow-up volumes
(`Vol 2y`, `Vol2017`). The skull outline carries most points (65-95% of the
values in the four probed objects). Every contour is `CLOSED_PLANAR`: z is
constant within a contour and steps on the scan's slice lattice (for example
1.5 mm planes at `...-30.3591232` or at `...-29.25`). In-plane x and y are
free-form polygon vertices written with mostly 7 decimals (6-8 typical, e.g.
`17.9728564`). That is more precision than float32 holds, so float64 is the
honest width. Values lie within about +-125 mm.

Probe results (4 objects, from the smallest to the largest file):

| DICOM bytes | ROIs | contours | values | distinct |
|---:|---:|---:|---:|---:|
| 152,098 | 3 | 33 | 11,946 | 7,656 |
| 536,066 | 3 | 129 | 50,340 | 32,435 |
| 540,982 (GammaPlan 11.1.1) | 2 | 117 | 43,692 | 28,128 |
| 1,202,502 | 5 | 230 | 97,527 | 61,191 |

Realized build (all 484 objects): 21,516,927 values (7,172,309 points) in
54,490 contours, 172,135,416 bytes. Per sample: min 11,946, median 48,042,
max 97,527 values. verify.sh checks the manifest `total_size_bytes` against
`ingest_stats.json`.

## Conversion

1. Unpack the getImage ZIP (`LICENSE` + `00000001.dcm`).
2. Read the Part 10 meta header. Accept Implicit VR LE (what all probed objects
   use) or Explicit VR LE.
3. Walk the dataset, including defined- and undefined-length sequences and
   items with their delimiters, down to ROIContourSequence (3006,0039) > item >
   ContourSequence (3006,0040) > item > ContourData (3006,0050).
4. Split each DS value on `\`, strip space/NUL padding, apply `float()`, then
   `struct.pack('<d')`.
5. Concatenate all contours in file order, one sample per RTSTRUCT.

Nothing else is converted. No resampling, rescaling, reordering, or
deduplication of the closing vertex is done.

## Selection and homogeneity

The selection is the whole RTSTRUCT population of this one collection: one
TPS (GammaPlan), one modality context (MRI) and one coordinate convention.
Other TCIA RTSTRUCT collections are excluded on purpose. They come from
different TPS software with different number lattices (for example Varian ARIA
2-decimal strings in Pediatric-CT-SEG, and pixel-lattice MIM contours in
Pancreatic-CT-CBCT-SEG).

`pinned_series.tsv` lists ordinal, StudyInstanceUID, SeriesInstanceUID, DICOM
FileSize and GammaPlan version, sorted by SeriesInstanceUID. PatientID is not
copied. `discover.sh` / `discover.py` regenerate it from the live listing.

## Run

1. `bash staging/tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64/download.sh`
   (1 listing call plus 484 getImage calls, about 88 MB of ZIPs holding
   263,867,730 DICOM bytes)
2. `bash staging/tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64/build.sh`
3. `bash staging/tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64/verify.sh`

Outputs:

- `samples/tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64/gammaplan_rtstruct_contour_xyz_f64/rtstruct_NNN.bin`
- `index/tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64/samples.jsonl`: the
  standard fields plus point, contour, ROI and z-plane counts, min/max,
  sha256, source SeriesInstanceUID and GammaPlan version
- `filtered/tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64/ingest_stats.json`

## Validation

- **download.sh**:
  - checks the pin-file sha256
  - runs the parser self-test
  - re-validates every pin against the live listing: collection, modality,
    vendor/model, version, study UID, one image, FileSize, and the CC BY 4.0
    LicenseURI/LicenseName
  - checks each ZIP before renaming it into place: exactly LICENSE + one .dcm,
    zip CRC, the CC BY 4.0 sentence in the embedded LICENSE, the pinned DICOM
    size, the RTSTRUCT SOP class and modality, Elekta GammaPlan, the pinned
    SeriesInstanceUID, and a full contour parse with point-count and planarity
    checks
- **build.sh**: repeats the object checks and fails on any malformed contour.
- **verify.sh** re-derives every sample without the build's sequence walker.
  A raw tag scan finds ContourData and NumberOfContourPoints, and verify.sh
  byte-compares the result with each sample. It then checks:
  - xyz divisibility and per-contour point counts
  - constant z per contour and non-constant x, y and z per sample
  - |coordinate| <= 1000 mm
  - distinct-value ratio >= 0.05
  - no duplicate samples
  - the floors
  - index, stats and manifest totals

## License and safety

CC BY 4.0, from the live NBIA series metadata and the LICENSE file inside every
ZIP. Cite the DOI above. TCIA's data usage policy forbids re-identification.
The data is de-identified human imaging-derived geometry. Samples carry only
coordinates; no names, IDs or dates are emitted.
