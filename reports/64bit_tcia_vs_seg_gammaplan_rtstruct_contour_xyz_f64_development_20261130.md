# TCIA Vestibular-Schwannoma-SEG GammaPlan RTSTRUCT contour float64 development

## Outcome

Accepted `tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64`, which takes the complete RTSTRUCT population of TCIA's Vestibular-Schwannoma-SEG collection. That is 484 Elekta GammaPlan DICOM RT Structure Sets from 242 Gamma Knife studies, one on the T1-contrast MRI and one on the T2 MRI per study.

This family is distinct from the accepted `tcia_gamma_plan_rtdose_u16`. That recipe takes RTDOSE dose grids from the same collection, which are different DICOM objects holding a different quantity at a different width. This recipe keeps the planar polygon vertex coordinates of the delineated structures. No RTSTRUCT or contour geometry exists elsewhere in the local or downstream corpus.

## Source and rights

- Source: TCIA NBIA REST API v1, `getSeries?Collection=Vestibular-Schwannoma-SEG&Modality=RTSTRUCT` plus one `getImage` ZIP per series (LICENSE + `00000001.dcm`)
- Collection DOI: 10.7937/TCIA.9YTJ-5Q73, released 2021-02-26
- Pinned: 484 SeriesInstanceUIDs with StudyInstanceUID, DICOM FileSize and GammaPlan version (`pinned_series.tsv`, sha256 `23842981446f030d771e09f68065b65ae6cb0586894ba4bd8fde92ae3505ca49`)
- DICOM bytes: 263,867,730; ZIP transfer 89,388,417 bytes
- License: CC BY 4.0

Every live listing row has LicenseURI `https://creativecommons.org/licenses/by/4.0/`. The LICENSE file inside every ZIP states "The Vestibular-Schwannoma-SEG collection is distributed under the CC BY 4.0". download.sh enforces both. TCIA's data usage policy additionally forbids re-identification. The data are de-identified, and samples carry only coordinates.

## Shape and conversion

Each natural record is one RTSTRUCT object (one structure set). The build:

1. Walks the Implicit VR LE dataset down to ROIContourSequence (3006,0039) > ContourSequence (3006,0040) > ContourData (3006,0050).
2. Splits each DS value on backslash and strips padding.
3. Applies `float()` and writes interleaved x, y, z as float64 little-endian in file order.

There is no resampling, reordering or closing-vertex removal.

GammaPlan writes the coordinates with 9 significant digits, mostly 7 decimals. About 92% of x/y tokens do not survive a float32 round-trip, so float64 is the faithful width. z is constant within each contour and steps on the scan's slice lattice: 1.5 mm in 446 objects, 1.0 mm in 38, with 384 distinct lattice offsets.

ROIs are TV/AN (tumour), cochlea, follow-up volumes and GammaPlan's `*Skull` outline structure. The skull outline is about 89% of values (about 131 vertices per plane at about 5 mm spacing). It is part of the same TPS-written ContourData field with the same unit, format and lattice, so it is kept as part of the natural record.

## Accepted output

- Primary samples: 484 (`rtstruct_001.bin` .. `rtstruct_484.bin`)
- Contours: 54,490; points: 7,172,309
- Primary values: 21,516,927
- Primary bytes: 172,135,416
- Minimum sample: 11,946 values
- Median sample: 48,042 values
- Maximum sample: 97,527 values
- Coordinate range: x -93.2..93.1, y -139.2..98.0, z -142.5..113.5 mm
- GammaPlan versions: 10.2.1 (483), 11.1.1 (1)
- Aggregate decoded SHA-256 (samples concatenated in pin order): `b4f5d53f191e161c8b8651205cf0dc4c863218db743357e6ef4fe898ec92390a`
- Measured breadth: OK (nearest downstream:glove_50d at 0.0988)

## Judge checks

- `gate.py` passed with no warnings.
- I ran `verify.sh`: verify=ok. It re-derives every sample by a raw tag scan, not the build's walker, and byte-compares it; min distinct ratio 0.5353.
- `build.sh` reads only local ZIPs. No credentials appear in any script.
- **Rights:** I read the cached listing (484/484 rows CC BY 4.0 with the collection DOI) and an embedded LICENSE file myself.
- **Raw tokens:** I parsed raw DS tokens from 12 objects (541k tokens): 85% have 9 significant digits, and 332,993 of 361,004 x/y tokens fail a float32 round-trip. All 484 samples show the same digit profile, including the 11.1.1 object.
- **Fill:** in a full pass over all samples, per-sample mode share is at most 3.06%.
- **Mantissa:** low 16 mantissa bits are never all zero in the sampled values.
- **Duplicate vertices:** consecutive duplicate vertices are 0.85–1.7% per sample.
- **Near-duplicates:** a 1/97 hash sketch of 141k distinct x/y values found at most 2 shared values between any two samples. T1 and T2 sets of one study use different z lattices and extents.
- **Novelty:** `novelty.py` URL/terms show only TCIA pixel/dose recipes. `--type/--instrument/--archive` matched 0/0/0. Nearest vocabulary relatives (natural_earth f64 geometry, mesh and SfM point families) are farther than the measured nearest family.
