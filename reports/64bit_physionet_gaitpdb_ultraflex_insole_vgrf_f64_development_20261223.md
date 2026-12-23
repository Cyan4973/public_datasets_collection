# PhysioNet gaitpdb Ultraflex in-shoe VGRF float64 development

## Outcome

Accepted `physionet_gaitpdb_ultraflex_insole_vgrf_f64` from the versioned
PhysioNet release *Gait in Parkinson's Disease* 1.0.0 (gaitpdb).

The family holds calibrated vertical ground reaction force (VGRF, newtons,
100 Hz) from Infotronic Ultraflex Computer Dyno Graphy insoles, 8 force
sensors per foot. Parkinson's disease patients and controls walk for about
2 minutes per recording. Ga and Ju are overground walks (usual, dual-task and
RAS); Si is treadmill walking. Two single-component series are emitted:

- `gaitpdb_left_heel_l1_vgrf_f64`: column 2, heel sensor L1. A sparse
  calibrated level lattice with swing-phase zeros.
- `gaitpdb_left_foot_total_vgrf_f64`: column 18, the left-foot total
  published by the acquisition system. A wide alphabet and a smooth
  double-hump stance curve.

The family differs from the accepted `physionet_gaitndd_fsr_foot_force_i16`.
That recipe holds uncalibrated 12-bit footswitch FSR codes at 300 Hz from a
different PhysioNet database. This recipe holds calibrated newton readings
from a different instrument at 64-bit.

## Source and rights

- Source: `https://physionet.org/files/gaitpdb/1.0.0/` (anonymous, versioned path)
- Release checksum file `SHA256SUMS.txt`: 24,573 B, SHA-256 `44903ce52d5428ba218a9cdfd60d5646ab6674df4926233c756ae7c3c7cd50ec`
- `format.txt`: 2,339 B, SHA-256 `8a91a8c4181e790474f247b59c8189d6af915fd5af45178a8b355c69a884bff6`
- Walk files: 306, each pinned by size and SHA-256 and cross-checked against `SHA256SUMS.txt`; 302,193,612 pinned bytes in total
- License: Open Data Commons Attribution License v1.0 (ODC-By 1.0). The project page reads "Access Policy: Anyone can access the files, as long as they conform to the terms of the specified license. License: Open Data Commons Attribution License v1.0". `download.sh` saves the page and requires these phrases.
- Attribution: Yogev et al. 2005, Hausdorff et al. 2007, Frenkel-Toledo et al. 2005, plus the standard PhysioNet citation.
- Safety: the recordings are de-identified. `demographics.*` and `gaitpd.png` are never fetched.

## Shape and conversion

- Natural record: one walk file `<Ga|Ju|Si><Co|Pt><NN>_<WW>.txt`, which is
  one continuous recording.
  - Time starts at 0 in all 306 files.
  - Every step is 0.0100 s or 0.0099 s; the 0.0099 s steps come from the
    4-decimal time printout.
- One sample per walk and series: the full column in time order.
- Rows must have exactly 19 finite plain-decimal tokens.
- Columns 2 and 18 are parsed with `float()` to the nearest IEEE-754 double
  and written little-endian. There is no rounding, scaling or resampling.
- f64 is the honest container for this 2-decimal text: only 30–48% of the
  values are float32-exact, and integer centinewtons would be a local remap.
- Column 18 is published by the source, not computed by the recipe. Verify
  checks on every row, in exact integer arithmetic, that it equals the sum of
  columns 2–9 (worst deviation 0.0 N).
- Release duplicates: three walk files are byte-identical copies of other
  walk files. They share the same SHA-256 in `SHA256SUMS.txt`:
  - `GaPt18_01` = `GaPt17_02`
  - `JuPt01_01` = `JuCo26_01` (crosses the patient and control groups)
  - `JuPt29_03` = `JuPt29_02`
- The later name of each pair is not emitted. The map is pinned, re-detected
  independently by build and verify, and recorded in `ingest_stats.json`.
- Not emitted: left sensors L2–L8, right sensors R1–R8 and the right total.
  They are symmetric siblings.
- Keep rule: only constant samples would be excluded, and there are none. No
  sample reaches 80% exact zeros.

## Accepted output

| series | samples | values | bytes | median values | zero share median (range) | distinct/walk median (range) | max |
|---|---|---|---|---|---|---|---|
| `gaitpdb_left_heel_l1_vgrf_f64` | 303 | 3,289,027 | 26,312,216 | 12,119 | 0.42 (0.03–0.66) | 157 (20–339) | 754.27 N |
| `gaitpdb_left_foot_total_vgrf_f64` | 303 | 3,289,027 | 26,312,216 | 12,119 | 0.25 (0.00–0.37) | 4,092 (2,063–6,247) | 1,816.54 N |

- Walks emitted: 303 of 306 listed (Ga 112, Ju 127, Si 64)
- Rows: 3,289,027. Walk lengths run from 4,034 to 26,366 values, median 12,119; 174 of the files have the fixed recorder length of 12,119 rows.
- Total primary: 606 samples, 6,578,054 values, 52,624,432 bytes
- Strict v2: STRONG.

| series | best_bf | gap | nearest family | fdist | d_bf |
|---|---|---|---|---|---|
| L1 | 26.4 | +1.44% | GEO RRBS methylation percent | 0.425 | 1.10 |
| left total | 6.84 | +12.9% | HMDA origination charges | 0.374 | 0.59 |

  There were no redundant, sibling-clone, fill or interleave flags.

## Judge checks

- `gate.py staging/physionet_gaitpdb_ultraflex_insole_vgrf_f64`: PASS, no warnings.
- `bash verify.sh` (my run, 77 s):
  - verify ok
  - 303+303 samples byte-identical to an independent re-derivation
  - duplicate map matches the pin
  - worst column-18 vs sum deviation 0.0 N
- Build is local-only: `build.sh` and its script make no network calls and read only `.data/downloads/<id>/`. No credentials appear in any script.
- Bytes, decoded with `struct` from five walks across Ga, Ju and Si for both series:
  - All values are non-negative and lie exactly on the 2-decimal grid.
  - The traces look physiological: heel-strike ramps, a stance plateau near body weight in the total, and zeros during swing.
  - The weakest L1 walks (e.g. `JuPt24_02`, max 24 N) are real low-heel-loading gait, not dead channels.
- Near-duplicates: I hashed 150-value windows after every 0→nonzero transition of column 18, at any offset (38,122 anchors). The only cross-file matches are the 3 pinned duplicate pairs. All payload hashes are unique within each series.
- Rights: I read the saved landing page and confirmed ODC-By v1.0, the open access policy, the instrument and the per-foot sum sentence.
- Novelty:
  - Term and archive/instrument searches with `novelty.py` find no gaitpdb or Ultraflex anywhere.
  - The only same-type family is gaitndd (16-bit raw FSR).
  - The 64-bit downstream force families are molecular-dynamics forces.
  - `novelty.py --url` crashes on an unrelated malformed manifest URL, so I checked the URL by grepping `datasets/`, `staging/`, the registry and the ledger instead.
  - Labeled `new_content_same_modality`: gait foot force exists at other widths.
- Homogeneity:
  - One instrument, one unit, one rate and one print format across all three studies.
  - Per-insole calibration level spacing varies only within about 1.2–2.3 N.
  - The per-study union of distinct values is similar (L1 1,416–1,633; total 13,207–13,237).
