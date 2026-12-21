# PRIDE PXD075740 LTQ Orbitrap XL MS1 profile intensity float32 development

## Outcome

Accepted `pride_pxd075740_ltq_orbitrap_ms1_profile_intensity_f32`. Each sample is the stored intensity array (MS:1000515) of one Thermo Orbitrap MS1 full-scan profile spectrum, in stored m/z order. The spectra come from 24 runs of the CC0 PRIDE project PXD075740 (Trypanosoma cruzi histone PTMs under nutritional stress), all acquired on a single LTQ Orbitrap XL.

The family is distinct from the other local mass-spectrometry recipes:

- `pride_pxd077146_exploris_ms1_profile_mz_f64` holds m/z grids from another project and instrument. It deliberately dropped its float32-exact intensities.
- `zenodo_marine_dom_positive_ms1_f32` holds centroid peak lists (12 MB, 2 runs).
- The timsTOF u16/u32 recipes hold TIMS frames.

Profile-mode Orbitrap intensity has its own structure: shaped peaks of 4-8 points separated by native zero flanks of up to 10 points, about 50% exact zeros, and heavy-tailed apex intensities. This is new content within the known mass-spectrometry modality.

## Source and rights

- Source: EMBL-EBI PRIDE Archive PXD075740, files at `http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/08/PXD075740/`. The host is plain HTTP because HTTPS through the proxy returned 503, so integrity rests on the pins.
- License: the PRIDE v3 project record says `"license" : "Creative Commons Public Domain (CC0)"` (published 2026-08-26). This is the dataset-level license and covers the project's mzML files. The judge re-fetched the live record and it is unchanged. `download.sh` fails unless that exact string is present.
- Samples are parasite histone extracts: no human material and no personal data.
- Pins in `scripts/runs.tsv`, per run:
  - PRIDE file size
  - `indexListOffset`
  - embedded whole-file SHA-1
  - spectrum count
  - SHA-256 of the 32 KiB header, of the index tail and of the data range
  - spectrum window and its byte offsets

## Shape and conversion

- Runs: `mzML[0::2]` of the 48-file listing sorted by name. Replicates are adjacent `_N`/`_N+1` pairs, so this keeps one replicate for each of the 24 conditions (3D/5D/ST × 1-3 and ST 1-3 at 6h, in gel and solution digests).
- Window: spectrum indices `[floor(0.40N), floor(0.50N))` of each run, fetched as one byte range cut at indexedmzML offsets. No spectrum is split. Scan start times are 47.6-71.5 min.
- Decoding:
  - MS1 must be positive profile with filter exactly `FTMS + p NSI Full ms [300.00-2000.00]`; anything else is fatal.
  - MS2 (ion-trap CID and HCD centroid) is skipped.
  - Intensity arrays are base64-decoded and zlib-decompressed, their length is checked against `defaultArrayLength`, and they are read as binary64.
  - Every value must round-trip exactly through binary32. The values are written as little-endian float32.
- m/z arrays are validated (finite, strictly increasing, within [250, 2100]) and not emitted.
- No rescaling, filtering, padding or concatenation is applied. Exact zeros are native stored values.

## Accepted output

- Runs: 24
- Window spectra: 32,283 (3,223 MS1 profile, the rest MS2 centroid)
- Primary samples: 3,223 (109-237 per run; gel 1,724, solution 1,499)
- Primary values: 107,725,229
- Primary bytes: 430,900,916
- Minimum sample: 7,955 values
- Median sample: 32,272 values
- Maximum sample: 81,304 values
- Exact-zero fraction: 0.506
- Value range: 0 to 8.4187e8
- Per-spectrum maximum: median 1.06e7 (gel 5.2e6, solution 3.2e7)
- Byte-duplicate samples: 0
- Download: 1,468,174,394 bytes, consisting of 786,432 B of headers, 28,102,000 B of index tails and 1,439,285,962 B of ranges. The full project is 52.9 GB.
- Aggregate SHA-256 of the samples concatenated in index order: `7aba558cfaf047bef3b71fba7e7baa2927fb2eabe01a55a73dab44f97e064d92`
- Strict v2: verdict OK. The nearest family is `nd:h1_Mimpbk_r`: fdist 0.1466, d_bf 9.5% and c_top3 11.9%, so not a clone. Gap -0.11%, best operation `zl.sparse_num`. No redundant, sibling, fill or interleave warnings.

## Judge checks

- `gate.py` PASS with no warnings. I ran `verify.sh` myself: exit 0. The independent line/regex re-decode matched every index row and every sample SHA-256.
- `build.sh`, `verify.sh` and `ltq_ms1.py` contain no network calls. No credentials appear anywhere in the recipe.
- I decoded all 581 MS1 spectra of 4 runs (3D1sol, ST2sol, 5D3gel, ST16hgel) with my own regex + base64 + zlib + struct code. Each `.bin` equals the float32 packing of the source binary64, and every value is float32-exact.
- I inspected 18 samples with struct:
  - No negatives, -0, denormals or NaN.
  - Binary exponents run from -4 to 29, and all 256 low-byte values appear, so the 32-bit width is honest.
  - Zero runs are mostly exactly 8 points and never more than 10 (Thermo segmented-profile flanks). Empty m/z stretches are gaps in the m/z array, not padding.
- The manifest's R=60,000 is not in the source metadata. A FWHM analysis of isolated peaks gives R ≈ 67k at m/z 400, which is consistent with it.
- Homogeneity:
  - All 24 headers show the same instrument serial (SN 01814 B), Xcalibur 2.5.5 SP1 and pwiz 3.0.23233.
  - Gel and solution maximum-intensity distributions overlap heavily: gel p95 5.4e7 is above solution p50 3.2e7.
  - Both groups have the same zero fraction (0.504 vs 0.507) and the same zero-run histogram.
- Novelty:
  - `novelty.py --terms`: no registry or downstream match, and no other recipe uses PXD075740.
  - `--type/--instrument/--archive`: 0/0/0 matches.
  - `--url` crashed on a malformed URL elsewhere in the corpus (a tool issue), so I checked with grep instead.
  - The downstream 32-bit corpus has no Orbitrap profile-intensity family.
- I confirmed the replicate pairing and all sizes against the local `files.json`. Byte totals agree with the per-resource `size_bytes` in the manifest. The builder's summary figure of 1,468,319,134 B was slightly off, but the recipe's own numbers are exact.
