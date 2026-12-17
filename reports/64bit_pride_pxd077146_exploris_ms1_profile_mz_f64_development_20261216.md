# PRIDE PXD077146 Orbitrap Exploris 240 MS1 profile m/z float64 development

## Outcome

Accepted `pride_pxd077146_exploris_ms1_profile_mz_f64`. It contains the native float64 m/z arrays of every MS1 profile spectrum in two whole ProteoWizard mzML runs of CC0 PRIDE project PXD077146, acquired on a Thermo Orbitrap Exploris 240.

This family is distinct from the accepted `metabolights_mtbls12824_maxis_centroid_mz_f64` recipe:
- That recipe keeps Bruker QTOF centroid peak lists: one m/z per detected peak, irregular gaps.
- This recipe keeps Orbitrap profile-mode arrays: runs of FT-grid sampling points around each signal region, with per-scan calibration.

Strict v2 measures the two as compression-distinct (best_bf 2.64 vs 1.45, d_bf 0.60). It is new content in the known mass-spectrometry m/z modality, not a new modality.

It also differs from `pride_pxd087434_timstof_ms1_tof_index_u32`: different project, instrument and quantity (uint32 TOF digitizer indices).

## Source and rights

- Source: EMBL-EBI PRIDE Archive, PXD077146 ("Cryptococcus Wcp1-mCherry Wcp1-FLAG AP–MS", published 2026-05-16).
- License: the PRIDE v3 project record states `"license" : "Creative Commons Public Domain (CC0)"`. I re-checked it live. `download.sh` fails unless that exact string is present.
- Runs: author-submitted "PEAK" category files listed under the project.
  - `CJT_FLAG_PH5_1.mzML`: 753,822,517 B, embedded SHA-1 `025b27dddd6fbde22312378ae2b9901c14cae4b2`, 31,749 spectra.
  - `CJT_FLAG_PH7_1.mzML`: 653,129,113 B, embedded SHA-1 `359600b186bd439f1a38d7505bcc0c412c98bb6c`, 29,279 spectra.
- Pins: PRIDE publishes no checksums. Each run is pinned by its PRIDE byte size and by the ProteoWizard indexedmzML `<fileChecksum>` SHA-1, which is recomputed over the file. Index offsets and spectrum counts are also checked.
- Selection: replicate 1 of the FLAG bait at pH 5 and pH 7. Adding a third of the 12 runs would exceed the 1 GB cap.
- Samples come from a fungus (Cryptococcus); no personal data is emitted.

## Shape and conversion

- **Natural record.** One MS1 profile spectrum: ms level 1, positive, MS:1000128, filter `FTMS + p NSI Full ms [350.0000-1800.0000]`, R = 60,000. Any MS1 spectrum outside this regime is fatal.
- **Conversion.** The m/z binaryDataArray (MS:1000514) must be declared exactly 64-bit float plus zlib. It is base64-decoded and zlib-inflated, its length is checked against defaultArrayLength, and it is required to be finite, inside [100, 2500] Th and strictly increasing. It is then written byte-for-byte as little-endian float64.
- **Excluded.**
  - All 37,547 MS2 HCD centroid spectra.
  - The MS1 intensity arrays: declared 64-bit but holding float32-exact values. They are decoded only for validation.
- **What the array encodes.** The values lie on a uniform FT frequency grid mapped through per-scan calibration: spacing 1.936e-3 Th at m/z 346, growing as m^1.5. Thermo keeps only the points supporting signal plus flanking zeros, so each array encodes that scan's peak support and calibration. It is not a fixed axis.

## Accepted output

| Measure | Value |
|---|---|
| Series | `exploris_ms1_profile_mz_f64` (primary, native_numeric, float64 LE) |
| Spectra parsed | 61,028 (37,547 MS2 skipped) |
| Primary samples | 23,481 (pH 5: 11,005; pH 7: 12,476) |
| Primary values | 99,043,974 (pH 5: 52,935,603; pH 7: 46,108,371) |
| Primary bytes | 792,351,792 |
| Values per sample | min 138, p10 387, p25 925, median 1,818, p75 6,222, p90 11,025, max 34,769 |
| m/z range | 346.51625629754454 to 1818.233049126437 |
| Empty MS1 spectra | 0 |
| Float32-exact values | 0 |
| Duplicate samples | 0 |
| Strict v2 | verdict OK; best_bf 2.6381 (top op `zl.delta_int`); gap -4.0%; nearest local `metabolights_mtbls12824…centroid_mz_f64` (fdist 0.1506, d_bf 0.60, c_top3 0.60, not a clone) |

## Judge checks

- **Gate.** `gate.py staging/pride_pxd077146_exploris_ms1_profile_mz_f64`: PASS with no warnings.
- **Verify.** I re-ran `verify.sh`: exit 0. The regex line decoder independently reproduces every index row, sample SHA-256 and the manifest totals that the ElementTree build wrote.
- **Build.** `build.sh` reads only `.data/downloads`. The download log shows recomputed SHA-1 values and index checks for both runs.
- **Bytes.** Inspected with stdlib `struct` across both runs from 2 to 85 min:
  - Full binary64 mantissa: low byte takes all 256 values with max share 0.6%; no decimal rounding.
  - 1/sqrt(m) gaps are integer multiples of the bin step, plus about 2.4% off-grid steps.
  - Mid-gradient scans hold about 1,370 peak windows of 13–17 points.
  - Positional overlap between consecutive scans is 0.1–0.5, and all 23,481 sample hashes are unique.
  - 40 random index min/max/count rows match the bytes.
  - Length follows the LC gradient; short scans come from loading/wash and late segments and are kept as natural records.
- **Dropped intensities.** Three genuine MS1 intensity arrays decoded from the source are 100% float32-exact. The precursor `userParam name="ms level" value="1"` that appears inside MS2 spectra does not affect the recipe, which reads MS level from the top-level cvParam MS:1000511.
- **Rights.** The live PRIDE v3 record shows CC0, and both files are listed under PXD077146. No credentials appear in any script.
- **Novelty.** `novelty.py` was run through a /tmp wrapper because the tool crashes on a bracketed URL in another recipe. The only URL match is the PRIDE host shared with PXD087434 (a different project). No downstream term hits; 0 members for each breadth key. Downstream 64-bit has only the metabolights centroid m/z mirror.
- **Residual risks (accepted).**
  - Instrument diversity is limited: one project, one instrument, one session. This is deliberate for homogeneity.
  - The arrays are highly regular inside each peak window, which is the compression-relevant structure. This stream is the main target of real-world mzML m/z compressors such as MS-Numpress linear prediction.
