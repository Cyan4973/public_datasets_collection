# CORT liver IMRT beamlet dose-influence matrices (float64)

This recipe collects the dose-influence matrices of the liver case in the CORT
dataset (Common Optimization for Radiation Therapy; Craft, Bangert, Long, Papp
and Unkelbach 2014, GigaScience Database, DOI 10.5524/100110, CC0 1.0).

In intensity-modulated radiation therapy (IMRT), a beam direction is split
into 1 x 1 cm pencil beams called beamlets. The dose-influence matrix `D` of a
direction has one row per CT dose-grid voxel (217 x 217 x 168 = 7,910,952) and
one column per beamlet. `D[v, b]` is the dose that voxel `v` receives from unit
intensity of beamlet `b`. The CORT data note says the matrices were computed
with CERR 4.4 using its QIB pencil-beam algorithm, in Gy per monitor unit.

Each `Gantry<G>_Couch<C>_D.mat` member of `LIVER.zip` stores one direction's
`D` as a native MATLAB sparse double matrix. A sample is that matrix's `pr`
array, meaning every stored nonzero in native CSC order (beamlet-major, then
voxel index), written bit-for-bit as little-endian IEEE float64. There is one
sample per beam direction, and beams are never concatenated.

## Scope

- All 56 beam directions of the liver case, coplanar and non-coplanar. The
  member set is cross-checked against `GantryCouchAngles.mat`. The paper also
  gives "56 beams ... 3678 beamlets".
- Expected output, from the 56 BEAMINFO `numberNonZerosDij` values: 104,164,216
  values (833,313,728 bytes). Per beam: 1,523,876 to 2,511,062 values, median
  1,808,212.
- Values are strictly positive. The probed beam ranges from about 8e-7 to
  1.3e-2, with about 19% distinct values and no float32-exact values.

What is excluded, and why:

- The `ir`/`jc` index arrays are not emitted. They are integer bookkeeping, not
  the measured quantity.
- BEAMINFO, beamletSol, VOILIST, `liver3mmvoxels.mat` and the CTVOXEL_INFO text
  files are not emitted.
- The other CORT cases (TG119 phantom, prostate, head and neck) are not
  included. They use different dose grids and beamlet geometry, so they are
  different regimes.
- `Liver_dicom.zip` (CT images and structures) is never downloaded.

## Running

```bash
bash staging/gigadb_cort_liver_imrt_beamlet_dose_influence_f64/download.sh
bash staging/gigadb_cort_liver_imrt_beamlet_dose_influence_f64/build.sh
bash staging/gigadb_cort_liver_imrt_beamlet_dose_influence_f64/verify.sh
```

`download.sh` fetches `readme_100110.txt` (DOI and CC0 statement, both checked)
and the case `README`. It then fetches `LIVER.zip` (559,229,273 bytes) with a
resumable, stall-bounded curl. It checks the MD5 published in the object
metadata, the ZIP layout (140 entries, 56 `*_D.mat` totalling 601,219,875
stored bytes) and every member's CRC-32.

`build.sh` runs a synthetic MAT v5 self-test and then decodes each member with
the pure-stdlib reader `scripts/cort_mat.py`:

- MAT v5 header
- the miCOMPRESSED element, inflated with `zlib.decompressobj` until the
  stream ends
- the miMATRIX sub-elements, with small-data-element packing and 8-byte
  padding

The reader requires:

- exactly one variable, the real mxSPARSE matrix `D`
- miINT32 `ir`/`jc` and miDOUBLE `pr`
- nnz = `jc[-1]` = len(`pr`)
- strictly increasing, in-range row indices in every column
- finite, strictly positive values

`verify.sh` re-decodes every member and byte-compares each sample against two
extraction paths: the structured parse, and the final `8*nnz` bytes of the
inflated miMATRIX after a matching miDOUBLE tag. It also checks:

- each BEAMINFO's angles, `numBeamlets` and `numberNonZerosDij`
- the index metadata (min/max/sha256 recomputed from the stored float64)
- that no sample duplicates another
- that the manifest's claimed scope matches the output

Logs go to `.data/logs/gigadb_cort_liver_imrt_beamlet_dose_influence_f64/`.

## Caveats

- All samples come from one patient case, under one dose engine. That is
  deliberate: it keeps the material to a single regime. Each beam is a large
  natural record of about 1.8M values.
- The output totals about 833 MB, below the 1 GB cap. That is the whole natural
  population of the liver case; no subset was taken.
