# TCIA Pediatric-CT-SEG Varian ARIA RTSTRUCT contour x float64 development

## Outcome

Accepted `tcia_pediatric_ct_seg_aria_rtstruct_contour_x_f64`. It takes 40 of the 359 DICOM RT Structure Sets in TCIA's Pediatric-CT-SEG collection, one per patient, chosen every 9th by SeriesInstanceUID. They are expert segmentations of 29 organs on pediatric chest/abdomen/pelvis CT, all written by Varian ARIA RTM 4.2.7.0. Each sample is the x coordinate of every ContourData vertex of one structure set, as float64 little-endian in file order.

The nearest family is the accepted `tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64`, which uses the same DICOM modality. This recipe differs in four ways:
- **Writer:** Varian ARIA, not Elekta GammaPlan.
- **Imaging:** whole-body pediatric CT organs, not small brain-MRI targets.
- **Precision:** a 0.01 mm decimal lattice with mask-traced pixel-grid steps, not 9 significant digits.
- **Layout:** x only, not interleaved xyz.

Strict v2 measured it as STRONG: production gap -13.35%, nearest fdist 0.1548 against `zenodo_gia_stress_fields_f64`, no clone flags.

## Source and rights

- Source: TCIA NBIA REST API v1, `getSeries?Collection=Pediatric-CT-SEG&Modality=RTSTRUCT` plus one `getImage` ZIP per series (`LICENSE` + `00000001.dcm`).
- Collection DOI: 10.7937/TCIA.X0H0-1706. 359 subjects; released 2021-11-30 (256 series) and 2022-03-31 (103 series).
- Pinned: 40 SeriesInstanceUIDs with StudyInstanceUID, DICOM FileSize and DICOM sha256 (`pinned_series.tsv`, sha256 `8a5968fbe00210307e13743862ae430c6cdcd006a6a36331baee5cfacdefc0ad`). The ZIP container changes on every request; the DICOM member does not.
- DICOM bytes: 798,089,266; ZIP transfer: 185,697,534 bytes.
- License: CC BY 4.0. All 359 listing rows carry the CC BY 4.0 LicenseURI and LicenseName. The embedded LICENSE says "The Pediatric-CT-SEG collection is distributed under the CC BY 4.0". The TCIA collection page lists the images and RTSTRUCT under CC BY 4.0 with a required DOI citation. TCIA's data usage policy forbids re-identification. The data are de-identified, samples hold only coordinates, and PatientID is not stored.

## Shape and conversion

Each natural record is one RTSTRUCT object (one structure set). The build:

1. Checks the pinned DICOM size and sha256, the RTSTRUCT SOP class and modality, Varian / ARIA RTM / 4.2.7.0, and the SeriesInstanceUID.
2. Walks the Implicit VR LE dataset to ROIContourSequence (3006,0039) > ContourSequence (3006,0040) > ContourData (3006,0050).
3. Splits each DS value on backslash, strips padding and applies `float()`. It requires the value count to be divisible by 3 and equal to 3×NumberOfContourPoints, and z to be constant within each planar contour.
4. Keeps x (indices 0 mod 3) as float64 LE.

There is no rescaling, reordering, resampling or closing-vertex removal.

z is left out because it is constant within each contour; y is left out as the sibling in-plane axis. ARIA writes x with 0–2 decimals (90.6% 2-place, 8.5% 1-place, 0.9% integer), so every value lies on a 0.01 mm decimal lattice. Only 1.9–5.2% of values are float32-exact. Float64 is the standard decoding of DS, and an integer rescale would be a local remap. Accepted precedents for coarse-lattice decimal text decoded to f64 include NOAA NGS GRAV-D (0.01 mGal), Medicaid NADAC (DECIMAL(10,5)) and HamSCI Grape (1 mHz).

The contours are traced on each CT's pixel grid. Steps between vertices are capped at one pixel. The modal step ranges from 0.70 to 1.72 mm per patient, depending on field of view, and intermediate vertices fall between grid lines.

## Accepted output

- Primary samples: 40 (`rtstruct_001.bin` .. `rtstruct_040.bin`)
- Contours: 211,001; ROIs: 29 per structure set, except one with 30 (an extra ARIA `BODY` outline)
- Primary values: 37,016,002
- Primary bytes: 296,128,016
- Minimum sample: 401,980 values
- Median sample: 645,817 values
- Maximum sample: 3,279,246 values
- Distinct x per sample: 16,307–32,489
- Coordinate range: x -217.58..222.19 mm
- x decimals: 2-place 33,544,944; 1-place 3,142,309; 0-place 328,749
- Aggregate decoded SHA-256 (samples concatenated in pin order): `84d4b2fa6e7adc8d91f048ca10a8814e3c42e9f9402f25d9abf4646dd7f6ef2a`
- Measured breadth: STRONG (gap -13.35%; nearest local `zenodo_gia_stress_fields_f64` at fdist 0.1548)

## Judge checks

- `gate.py` passed with no warnings.
- I ran `verify.sh`: verify=ok. It re-derives every sample by a raw tag scan, not the build's walker, and byte-compares it; min distinct is 16,307.
- `build.sh` reads only local files. curl appears only in `download.sh` and `discover.sh`, and no script contains credentials.
- **Pin selection:** I re-ran `discover.py` offline on the cached listing. It reproduces pin columns 1–5 exactly. The pick is size-neutral: pinned median 14.85 MB vs 14.06 MB for the population.
- **Rights:** I read all 359 listing rows (CC BY 4.0, a single writer and version), an embedded LICENSE file, and the TCIA collection page.
- **Lattice:** in a struct pass over all 40 samples, 0 values fall off the 2-decimal lattice, and no index row records exponent tokens.
- **Duplicates:** in 3 parsed DICOMs, no contour is duplicated and at most 2 of 15,895 are xy-duplicates. No two samples share a prefix.
- **Extremes:** the whole-number extremes in samples 017 and 039 come from skin/BODY outlines clipped at the image edge, 0.05–0.16% of values.
- **Novelty:** `novelty.py --url` crashes in `urlparse` ("Invalid IPv6 URL") because of a bracketed URL in another recipe, which is a tool bug. I grepped `datasets/` and `attempts/` instead and found no Pediatric-CT-SEG recipe. `--terms` and `--type` matched only the GammaPlan RTSTRUCT family and the unjudged MIM pancreatic staging candidate. The instrument and archive queries matched 0 and 0.
- **Follow-up:** when the MIM pancreatic candidate is judged, it should be compared against this family.
