# NIST mds2-4306 atom-probe ATO ion-field float32 development

## Outcome

I accepted `nist_mds2_4306_apt_oxide_ato_ion_records_f32`. It is the first atom-probe tomography material in the corpus, at any width, locally or downstream. Each sample is one per-ion field of one CAMECA ATO reconstruction, in detection order. A field-evaporated ion yields a reconstructed 3-D position, a corrected mass-to-charge ratio, a raw time of flight, a detector hit position, and the standing voltage at detection.

## Source and rights

- Source: NIST Public Data Repository record `ark:/88434/mds2-4306`, "Atom probe tomography data for FeO, alpha-Fe2O3, Fe3O4, NiO, and NiFe2O4". Version 1.0.0 is the only version (ReadMe item 18); the record was modified 2026-09-25. DOI: 10.18434/mds2-4306.
- Files: `https://data.nist.gov/od/ds/mds2-4306/...`. All 36 files (30 ATO, ReadMe, 5 HR CSVs) are pinned by size and SHA-256 from the NERDm record. The download is 814,834,630 bytes.
- License: the NERDm `license` field is `https://www.nist.gov/open/license` and `accessLevel` is `public`. ReadMe item 7 says the data are public under the NIST copyright/fair-use/licensing statements, and item 8 lists no use restrictions. The NIST license page permits copying, modification, derivative works and distribution, with acknowledgement of NIST.
- Authorship is mixed: Schreiber and Kruska (PNNL, DOE BES funding, EMSL), Lozano-Perez (Oxford), Chiaramonti (NIST, contact). The record-level license governs this NIST distribution, and the recipe keeps the full citation.

## Shape and conversion

- ATO v3 layout: an 8-byte header `(0, 3)` (two little-endian int32), then 14 little-endian float32 values per ion.
- Natural record: one ATO file is the reconstruction of one acquisition segment, i.e. one experimental condition of a raw RHIT run. Several selected versions share a specimen tip. Their standing-voltage ranges do not overlap, so they are disjoint ion sets.
- Population: 214 HR ATO files (5.87 GB). The 52 straight-flight-path Si ATO files are excluded because their ToF and mass scale differ.
- Selection rule: per oxide, keep HR files of at most 60,000,000 bytes that are listed in `<oxide>-HR.csv`. This excludes only R31_03406-v02 (469 MB) and R31_03419-v05 (113 MB), leaving 212 eligible files (8, 38, 45, 84 and 37 per oxide). Sort them by (laser PE, detection rate, temperature, name) and take 6 evenly spaced ranks. `discover.sh` reproduces `sources.tsv` byte for byte.
- Series: columns 1-4 and 7-10 are de-interleaved bit-for-bit:

| Series | Field | Unit |
|---|---|---|
| `apt_px_angstrom_f32` | Px | Å |
| `apt_py_angstrom_f32` | Py | Å |
| `apt_pz_angstrom_f32` | Pz | Å |
| `apt_mass_to_charge_da_f32` | Mass | Da |
| `apt_vdc_kv_f32` | Vdc | kV |
| `apt_tof_us_f32` | ToF | µs |
| `apt_detector_x_cm_f32` | Xdtc | cm |
| `apt_detector_y_cm_f32` | Ydtc | cm |

- Dropped columns: the ReadMe "Not used" columns (5, 11-14) are asserted all-zero in all 30 files and dropped. Column 6, PulseNb, is dropped as a proxy counter. It wraps at 2^24: min 0 and max ~16,777,0xx in every file.

## Accepted output

- ATO files: 30 (6 per oxide), laser PE 0.03-258 pJ, base temperature 40/80/120 K
- Ions: 14,549,326
- Primary series: 8 × 30 samples = 240 samples
- Primary values: 116,394,608
- Primary bytes: 465,578,432 (58,197,304 per series)
- Minimum sample: 202,606 values (Fe2O3 R31_04419-v05)
- Median sample: 400,865.5 values
- Maximum sample: 900,035 values (FeO R31_03418-v06)
- Measured breadth (zlsim): OK.
  - Px/Py/Pz are close to downstream jet_eta, photon_phi and sharad (distance 0.023-0.031).
  - Mass is 0.059 and ToF 0.062 from the nearest family (susy_feat_015).
  - Detector X/Y are 0.083/0.092 from the nearest family (CDIP heave).
  - Vdc is 0.040 from h1_nrun but with 0.54 compression loss, so it is not equivalent.

## Caveats kept

- Vdc is a stepwise-ramped standing voltage on a 0.25 V lattice; about 99% of values repeat the previous one. It is a genuine per-ion instrument reading in kV, so it stays primary, but it is highly compressible.
- Mass has a near-zero tail of noise or unranged hits (0.7% of values below 0.5 Da), and so does ToF (2.7% below 0.5 µs). They are kept as native.
- Px/Py/Pz are individually close to existing families; the family's novelty rests on mass, ToF, detector and Vdc.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings (values 116,394,608; bytes 465,578,432; 240 samples; median 400,865.5).
- `bash staging/<id>/verify.sh`: run myself, exit 0 in 50 s, `verify ok samples=240 primary_bytes=465578432`.
- `build.sh` reads only `.data/downloads` and makes no network calls. No credential patterns in any script.
- Discovery output `.data/discovery/<id>/sources.tsv` is `cmp`-identical to the committed `sources.tsv`. The RMM record shows 214 HR ATO files (5,867,126,136 bytes), 212 of them at most 60 MB, and 52 Si files.
- Byte inspection (array/struct) on 5 files × 8 series:
  - Mass quantiles sit on O+ 16, Fe2+ / O2+ 28, O2+ 32 and FeO+ 72 Da.
  - The detector lattice (0.0027489 / 0.0026968 cm), ToF lattice (7.5e-6 µs) and Vdc lattice (2.5e-4 kV) are identical across files.
  - Px/Py are symmetric about 0; Pz runs from 0 to 124-417 Å.
  - Pz and Vdc increase with ion index, which confirms detection order.
  - The float32 width is native per the ReadMe, not widened.
- Disjointness: same-RHIT versions have non-overlapping Vdc ranges (e.g. R31_03418 v02/v03/v05/v06), so no ions are shared.
- Rights: I opened https://www.nist.gov/open/license and read the RMM `license` and `accessLevel` fields and ReadMe items 7-8 myself.
- Novelty:
  - `novelty.py --url` hits only other NIST records (mds2-2767, mds2-2309).
  - The terms (atom probe, field evaporation, LEAP 4000, CAMECA, mds2-4306) match nothing outside this candidate. 'mass-to-charge' matches only LC-MS m/z families, a different modality.
  - `--type/--instrument/--archive` return 0 matches each, and the vocabulary has no atom-probe type.
