# EMPIAR-12646 K3 motion-corrected micrographs, native binary16: development report

## Outcome

Accepted `empiar_12646_k3_cryosparc_doseweighted_micrograph_f16`: 20 whole Gatan K3 motion-corrected cryo-EM micrographs from EMPIAR-12646, written by RELION's own MotionCor2 implementation as MRC mode 12, so stored natively as IEEE binary16. The files are almost certainly the dose-weighted outputs. The deposition does not say so, but the files lack RELION's `_noDW` suffix and show the expected neighbour correlation.

This is new content in a known modality, not a new modality:
- 32-bit cryo-EM micrographs already exist (`empiar_10017_falcon_integrated_micrograph_f32`: Falcon II, integrating detector, unaligned averages).
- A 16-bit TEM tilt series already exists (`zenodo_tem_tilt_series_i16`).
- What is new: the entry, the K3 counting detector, the motion-corrected (very probably dose-weighted) processing level, and the native half-float archive width.

The dataset id says "cryosparc", but RELION wrote the files (header label `Relion 15-Mar-24 ...`). The README and manifest record the real provenance.

## Source and rights

- **Entry:** EMPIAR-12646, "Micrographs of phosphorylated Cyclin D1 bound DDB1-AMBRA1 WD40 complex". DOI 10.6019/EMPIAR-12646; released 2026-07-01; 268.7 GB; related EMD-60925, EMD-63847 and PDB 9ivd.
- **Files:** `https://ftp.ebi.ac.uk/empiar/world_availability/12646/data/micrographs/`. 6,120 files named `20240314LM_00001.mrc` to `20240314LM_06120.mrc`, each 47,140,864 bytes.
- **Imageset metadata:** "micrographs - single frame", MRC, voxel type "16 BIT FLOAT", 5760x4092, 0.85 Å. Movies of 50 frames, 59.9 e/Å² in 2.5 s; "motion corrected using MotionCor2 (Relion own implementation)".
- **Licence:** CC0 1.0, from the EMPIAR FAQ: "All data in EMPIAR is freely and publicly available to the global community under the CC0 license". `download.sh` fails if the sentence disappears.
- **Personal data:** none emitted. The entry JSON (depositor contacts) is used only for validation.

## Shape and conversion

- **Natural record:** one micrograph file, a 1024-byte MRC2014 header (NSYMBT = 0) followed by one 5760x4092 mode-12 section stored x-fastest.
- **Conversion:** bytes 1024 to 47,140,863 (47,139,840 bytes, 23,569,920 values) are copied verbatim, with no byte swap, rounding, crop or tile. Index min/max/mean are computed from the stored binary16 values.
- **Selection:** files at the centres of 20 equal bins over the 6,120 name-sorted files, i.e. listing index `floor((2s+1)*6120/40)` for s = 0..19, giving file numbers 154 to 5968. Two date from 2024-03-15 and eighteen from 2024-03-16.
- **Sample count:** 20 whole files is the most that fits comfortably under the 1 GB cap. Nothing is tiled.
- **Pins:** each file is pinned by exact size, header SHA-256, a 64 KiB centre-row probe SHA-256, and whole-file SHA-256.
- **Header gate:** before each transfer, a range request for bytes 0-1023 must match the pinned mode-12 header. EMPIAR's voxel_type field alone is not trusted.
- **Data checks:** identical in download, build and verify.

## Accepted output

- One primary series, `k3_doseweighted_micrograph_f16`: 20 samples, 471,398,400 values, 942,796,800 bytes. Every sample holds 23,569,920 values, shape [4092, 5760], little-endian, `float_format = "ieee754"`.
- Downloaded: 942,817,280 micrograph bytes plus 1,400,893 bytes of metadata (entry JSON, FAQ, listing), 944,218,173 bytes in total.
- Per-sample statistics:

| Statistic | Range over the 20 samples |
|---|---|
| mean | 4.587 to 4.799 |
| sd | 0.6485 to 0.6692 |
| min | −0.169 to 0.806 |
| max | 24.61 to 32.34 |
| distinct values | 2,785 to 2,967 |
| modal share | 0.245% to 0.253% |
| share equal to left neighbour | 0.174% to 0.189% |

  There are no NaN/Inf, no constant rows and no duplicate rows.
- Strict v2 verdict OK. Best ratio 1.6724 (`zl.range_pack`), production gap −1.86%. Nearest family is `tr_ood:bbswir_dn_u16` at fdist 0.307 (d_bf 0.2636, c_top3 0.3092), not a clone. No redundant series, sibling clones, fill warnings or interleave warnings.
- **Known feature, kept verbatim:** row 0 of every file is a RELION edge artifact. Its mean is about 9 and its sd about 7.5; about 1,900 of its 5,760 pixels are above 8, reaching about 32. These pixels hold the header DMAX and most of the values above 8. Rows 1 and 4091 are slightly low (mean about 3.9).

## Judge checks

- **Gate:** `gate.py` passes with no warnings: 471,398,400 values, 942,796,800 bytes, 20 samples, median 23,569,920.
- **Verify:**
  - Judge-run `verify.sh` exited 0 in 54.8 s.
  - All 20 samples are byte-identical to MRC[1024:].
  - Index rows were re-derived and the row-by-row min/max/mean pass agreed.
  - The manifest counts match.
  - The TSV `file_sha256` pins equal the download-log inventory and are enforced.
- **Local-only build:** `build.sh` and `verify.sh` call only the local Python script, which has no network modules. No credential patterns appear in any script.
- **Byte inspection** (scratch scripts using standard-library struct, 5 to 8 samples):
  - High bytes 0x43-0x46 decode to binary16 values of 4 to 8. As bfloat16 the same patterns would read in the thousands, so `ieee754` is correct.
  - About half the mantissas are odd and the low four bits are uniform: full precision, no widened code.
  - Neighbour correlation is about 0.12 to 0.15 in x and y, falling to about 0.02 at lag 2 or more.
  - The variance of 64-pixel block means is 2.1 to 3.9 times the pure-noise level: real low-frequency image content.
  - Pixel correlation between different micrographs is at most 0.005: distinct exposures, no dominant fixed pattern.
  - Header DMIN/DMAX equal the data extremes to within binary16 rounding (gap at most 0.008).
- **Rights:** I read the CC0 passage in the downloaded FAQ myself.
- **Novelty:**
  - `novelty.py --url` crashes in this checkout on another recipe's malformed URL ("Invalid IPv6 URL"); I re-ran it from a scratch copy that skips unparseable URLs.
  - Nothing matches EMPIAR-12646 except this staging recipe.
  - The tem_image measurement type holds only the i16 tilt series and the f32 Falcon micrographs.
  - Downstream `le-u16` has no EM family.
- **Documentation nits (non-blocking):**
  - `semantic_meaning` says "Values are positive"; slots 03 and 18 each contain one negative pixel.
  - Its header DMIN/DMAX ranges come from probes, not from the 20 samples.
  - The row-0 artifact is not described.
  - README typo: "column is was filled in".
  - The builder's summary understated the maximum (it says 24.7 to 27.2; the real range is 24.6 to 32.3).
