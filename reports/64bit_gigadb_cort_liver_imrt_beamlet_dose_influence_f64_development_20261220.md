# CORT liver IMRT beamlet dose-influence float64: development

## Outcome

Accepted `gigadb_cort_liver_imrt_beamlet_dose_influence_f64`. It holds the complete set of 56 IMRT pencil-beam dose-influence matrices for the liver case of the CORT dataset (Common Optimization for Radiation Therapy). Each sample is one beam direction's sparse matrix nonzeros, emitted bit-for-bit as native little-endian float64.

This is the first dose-influence (beamlet kernel) material in the corpus at any width. The existing radiotherapy families are different quantities and representations:
- `tcia_eclipse_rtdose_u32` and `tcia_gamma_plan_rtdose_u16` are dense, integer-coded planned-dose grids.
- `tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64` holds contour coordinates.

Novelty kind: `new_quantity` (new source and new quantity within an existing radiotherapy domain). The card's `new_modality` label is an overclaim.

## Source and rights

- Source: GigaScience Database, DOI 10.5524/100110 (Craft, Bangert, Long, Papp, Unkelbach 2014), with the data note in GigaScience 3:37. It is served from the public GigaDB Wasabi bucket.
- Downloaded objects:
  - `LIVER.zip`: 559,229,273 bytes. MD5 `6b711d35a0e785a0018d562b3b11d990`, matching the object's `x-amz-meta-md5chksum`. SHA-256 `67a5d05d7cd3f9bc96b9755f822f3e15c394cf198c0eb81bba37159fc5572d48`.
  - `readme_100110.txt` and the case `README`.
- `Liver_dicom.zip` is never downloaded.
- License: CC0 1.0.
  - `readme_100110.txt` says "All files and data are distributed under the CC0 1.0 Universal (CC0 1.0) Public Domain Dedication ... unless specifically stated otherwise". No exception is stated for LIVER.zip.
  - The DataCite record for the DOI lists `rightsList` = CC0-1.0 (SPDX).
  - The data note applies the public-domain waiver to the data and describes the patient cases as anonymized.
- `download.sh` fails if the CC0 statement or the DOI disappear from the readme.

## Shape and conversion

- Natural record: one `Gantry<G>_Couch<C>_D.mat` member. That is one beam direction's MATLAB sparse double matrix `D`, with 7,910,952 voxel rows (217×217×168 dose grid) and 59–72 beamlet columns.
- Decode path, pure standard library:
  1. Read the ZIP member; zipfile checks the CRC-32.
  2. Check the MAT v5 header.
  3. Inflate the miCOMPRESSED element; the zlib stream must reach EOF.
  4. Walk the miMATRIX sub-elements, handling small-element packing and 8-byte padding.
  5. Require exactly one real mxSPARSE `D` with miINT32 ir/jc and miDOUBLE pr, nnz = jc[-1] = len(pr), and strictly increasing in-range row indices.
  6. Write the pr bytes unchanged, in native CSC order (beamlet-major, then voxel index).
- Not emitted: the ir/jc indices, BEAMINFO, beamletSol, VOILIST, `liver3mmvoxels.mat` and the CTVOXEL_INFO text.
- Also excluded: the other CORT cases (TG119, prostate, head and neck), which use different grids and would push the output past the 1 GB cap.
- Dose engine, per the data note: CERR 4.4 quadrant-infinite-beam (QIB) pencil-beam model, in Gy/MU. The data note also states "56 beams ... 3678 beamlets", which matches the output exactly.

## Accepted output

- Samples: 56. One per gantry/couch direction, 13 couch angles from −90 to 90, coplanar and non-coplanar.
- Primary values: 104,164,216.
- Primary bytes: 833,313,728.
- Values per sample: 1,523,876 minimum, 1,808,212 median, 2,511,062 maximum.
- Beamlet columns: 3,678 in total.
- Value range: per-beam minimums 5.25e-7 to 1.53e-6 Gy/MU, per-beam maximums 0.0121 to 0.0184 Gy/MU. Every value is finite and strictly positive.
- Aggregate decoded SHA-256: `3b5ae17cb7b320ff5404e710b4c907614e460696c7f76ff0fe4eac53b20d8944`.
- Strict v2: OK.
  - Best depth-3 ratio 3.45, top operation `zl.range_pack`.
  - Production gap −4.57%.
  - Nearest family `pubchem_cid_monoisotopic_mass_f64`: fdist 0.168, d_bf 0.24%, c_top3 15.05%, gap +4.41 (not compatible), so not a clone.
  - No redundant-series, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it and it passed in 21 s.
  - It byte-compares every sample against the structured parse and against an independent tail-located pr extraction.
  - It cross-checks BEAMINFO angles, `numBeamlets` and `numberNonZerosDij`.
  - It recomputes index min/max/sha256 from the stored float64.
  - It checks for duplicates, the floor, the 1 GB cap and the manifest scope.
- **Local build:** `build.sh` reads only the local archive.
- **Download log:** the size, MD5 and all-CRC checks are recorded.
- **Bytes, 5 samples with struct/array:**
  - Exponents run 2^-21 to 2^-6.
  - Median value is about 1.6–2.1e-5.
  - Distinct share is 16–19% per sample.
  - f32-exact share is 0, and mantissas use full precision.
  - The `ieee754`/64/little declaration is consistent in manifest and index.
- **Hidden lattice (the judge's own finding):**
  - Per-column analysis using jc shows that 35–52% of values are exact integer multiples of q = colmax/130050, where 130050 = 255×510. Codes 1–255 step by q, codes 256–510 step by 2q, and higher values sit at multiples of 510q = colmax/255.
  - The remaining values repeat on other scaled lattices (e.g. an 8:9 ratio).
  - This fits CERR's uint8-quantized per-beamlet influence storage.
  - The CORT deposit publishes only the dequantized MATLAB doubles, with no codes or scales. Float64 is therefore the genuine native published representation, and recovering codes would be a local remap. This is unlike the Kubric precedent, where uint16 codes were the published object.
  - The card's claim of "no integer lattice" was wrong: it tested only a global quantum. The manifest's width claim (f32-exact 0, native float64) still holds.
- **Near-duplicates:** none. Across all 56 samples there are 17,805,295 globally distinct values, equal to the sum of per-sample distinct counts, so no two beams share a single exact value.
- **Rights:** I confirmed CC0 in the readme, in DataCite and in the data note. No credentials appear in the scripts. Only dose values are emitted, with no anatomy or voxel indices.
- **Novelty:**
  - `novelty.py --terms` matched only the candidate itself plus unrelated "cortical" and RTDOSE families.
  - `--type`/`--instrument`/`--archive` returned 0 hits each.
  - Grepping `datasets/*/manifest.toml` and `attempts/dataset_status.tsv` for `gigadb|10.5524|wasabisys` found nothing.
  - `novelty.py --url` crashes with "Invalid IPv6 URL" on an unrelated corpus URL. That is a tool bug, and the grep covers the same check.
