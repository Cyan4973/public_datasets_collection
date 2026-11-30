# nmrXiv P156 Bruker 400 MHz processed 2-D NMR spectra (2rr, int32)

Processed two-dimensional NMR spectra from the nmrXiv project
[P156](https://nmrxiv.org/project/P156) (DOI 10.57992/nmrxiv.p156, CC BY 4.0):
*Chemistry of Herbarumin I, Stagonolide A and Structurally Related Phytotoxic
Ten-Membered Lactones*. It covers 35 compounds, measured mostly in CDCl3 on a
Bruker 400 MHz spectrometer (BBO probe).

Each sample is one TopSpin `pdata/1/2rr` file, the real-real part of the
processed (Fourier-transformed, windowed, phased or magnitude-calculated)
2-D spectrum. TopSpin writes it as native 32-bit signed integers (`DTYPP=0`,
`BYTORDP=0`), scaled by `2^NC_proc`. The values are copied unchanged. NC_proc
is recorded per sample in the index, not applied.

## Series

| series | pulse programs | matrix (F1 x F2) | samples | bytes |
|---|---|---|---|---|
| `cosy_magnitude_2rr_i32` | cosygpppqf (QF, magnitude) | 1024 x 1024 | 34 | 142,606,336 |
| `hmbc_magnitude_2rr_i32` | hmbcgpl2ndqf (30), hmbcgplpndqf (4) | 1024 x 2048 | 34 | 285,212,672 |
| `hsqc_edited_phase_2rr_i32` | hsqcetgpsi2 (edited, echo-antiecho) | 1024 x 1024 | 32 | 134,217,728 |
| `noesy_phase_2rr_i32` | noesygpphpp (18), noesygpph (2) | 1024 x 1024 | 20 | 83,886,080 |

Totals: 120 samples, 161,480,704 int32 values, 645,922,816 bytes.

The series are split by experiment type. Magnitude-mode spectra (COSY,
HMBC) and phase-sensitive spectra (edited HSQC with signed CH/CH2 peaks,
NOESY with an opposite-sign diagonal) have different peak shapes and sign
statistics, and HMBC has twice the F2 size.

The archive has 129 `2rr` files. The rule excludes 9 of them: 3 DIPSI
TOCSY, 1 DQF-COSY (cosydfph), 1 non-edited HSQC (hsqcgpph), 1 HMQC, 1 ROESY,
and 2 experiments (one HMBC, one HSQC) recorded on a separate Avance NEO 500.
Selection is by `PULPROG` from `acqus`, not by folder name. Compound 38's
`HMBC` and `HMQC` folders are swapped.

## Layout

Bruker stores 2rr as XDIM(F1) x XDIM(F2) submatrices. In all 129 files
XDIM(F2) equals SI(F2), so the submatrix stream is already row-major: rows are
F1 and columns are F2, with F2 varying fastest. The recipe enforces this
condition. It keeps a general de-tiling routine, self-tested on synthetic
tiled matrices, which reduces to the identity here. verify re-derives the
mapping with an independent implementation. Probe check: a COSY matrix in
this order correlates with its transpose at r = 0.993 (diagonal symmetry), and
with its anti-transpose at r = 0.000.

## How it works

- `download.sh` checks the P156 record in the public nmrXiv API listing:
  license `CC-BY-4.0`, public/published, DOI, and archive `download_url`. It
  never fetches the 1.32 GB ZIP. It range-reads the EOCD and the 699,777-byte
  central directory (SHA-256 pinned), then the 516 parameter files (`acqus`,
  `acqu2s`, `pdata/1/procs`, `pdata/1/proc2s`) of all 129 2-D experiments. It
  selects from the parsed parameters and pins the resulting list's SHA-256,
  then range-fetches the 120 selected `2rr` members. Every member is inflated
  with raw DEFLATE and checked against the central-directory CRC32 and size
  and its data descriptor. Every range response must carry the pinned
  ETag. About 490 MB are transferred and about 648 MB are stored.
- `build.sh` runs the parser self-test: synthetic stdlib ZIPs (seekable and
  streamed), JCAMP parsing, the classifier, geometry checks and de-tiling. It
  then re-derives the selection from the local parameter files and requires
  BYTORDP=0 and DTYPP=0, the row-major geometry, and each series' F1
  processing mode (MC2, PH_mod). It writes
  `samples/<id>/<series>/<Compound>__<experiment>.i32` plus
  `index/<id>/samples.jsonl`, with shape, NC_proc, pulse program, solvent,
  TD, window functions and value statistics.
- `verify.sh` uses its own JCAMP reader and selection rule. It re-decodes
  every source 2rr with `struct`, byte-compares it with the sample, and checks
  CRC32, SHA-256, min/max, distinct count, dominant value, index fields and
  the per-series manifest totals.

## Notes

- Native width: TopSpin's integer 2rr is the stored representation, and peak
  maxima reach about 2^28 to 2^29. The noise floor is small, though. In the
  probed COSY and NOESY the median |v| is about 650 to 800 and only 0.7 to
  1.5% of values exceed 2^16. In the probed HSQC (NC_proc -10) 91.7% exceed
  2^16. Upper bytes are therefore mostly 0x00/0xFF sign extension, which is
  typical of processed spectra.
- Realized output across all 120 samples: COSY and NOESY have small noise
  floors (median |v| about 7.9k and 3.8k; only 5.7% and 3.6% of values reach
  2^16). HMBC and HSQC have large floors (median |v| about 235k and 383k;
  81% and 87% of values reach 2^16). In every series about 0.05 to 0.08% of
  values reach 2^24 (the peaks).
- NOESY phase convention is not uniform. 15 of 20 spectra are phased with
  the diagonal negative (min near -2e8, max near 5e6). In 5 spectra
  (Compounds 16, 17, 21, 22 and 45 in CDCl3) the diagonal is positive.
  These spectra are kept as the authors processed them; nothing is flipped.
- Magnitude-mode COSY/HMBC files still contain negative values (about half of
  the noise floor in the probed COSY), as written by TopSpin.
- Compound 45 was measured in both CDCl3 and acetone-d6. Both experiment
  sets are kept as separate measurements. Four other spectra are in MeOD or
  acetone.
- All 120 selected members have distinct CRC32 values and distinct sample
  SHA-256 values. No pdata copy is duplicated across folders.
