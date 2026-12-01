# ConStellaration VMEC++ vacuum stellarator equilibria: flux-surface Fourier spectra (float64)

Source: Proxima Fusion, [ConStellaration](https://huggingface.co/datasets/proxima-fusion/constellaration)
(Hugging Face). The pinned commit is `3346beff09e2e57f2b568d49e08e899c82900367`. License: **MIT**. The dataset
card front matter says `license: mit` and the body says "**Curated by:** Proxima Fusion
**License:** MIT". The repository is not gated. Paper: arXiv:2506.19583.

## What is collected

The `vmecpp_wout` config holds 148,292 vacuum ideal-MHD equilibria, stored in 2,000 parquet parts that total 767 GB.
Each equilibrium was computed by the VMEC++ fixed-boundary solver for one quasi-isodynamic
stellarator boundary. Each parquet row's `json` column is one VMEC "WOut" document. This recipe
takes six pinned parts (`parts.tsv`: 153 equilibria, 788,350,568 bytes). Per accepted
equilibrium it emits seven native-float64 coefficient matrices, one sample per series:

| series | WOut field | shape | meaning |
|---|---|---|---|
| `vmecpp_wout_rmnc_f64` | `rmnc` | 99 x 200 | R cos-coefficients per flux surface |
| `vmecpp_wout_zmns_f64` | `zmns` | 99 x 200 | Z sin-coefficients |
| `vmecpp_wout_lmns_full_f64` | `lmns_full` | 99 x 200 | lambda stream function, full mesh |
| `vmecpp_wout_bmnc_f64` | `bmnc` | 98 x 338 | \|B\| on half mesh, Nyquist modes |
| `vmecpp_wout_gmnc_f64` | `gmnc` | 98 x 338 | Jacobian sqrt(g) |
| `vmecpp_wout_bsupumnc_f64` | `bsupumnc` | 98 x 338 | contravariant B^u |
| `vmecpp_wout_bsupvmnc_f64` | `bsupvmnc` | 98 x 338 | contravariant B^v |

Each sample is row-major: rows are radial surfaces from the axis to the boundary, and columns are VMEC modes
(`xm`,`xn`) or (`xm_nyq`,`xn_nyq`). The toroidal mode numbers are multiples of nfp, which ranges from 2 to 5 and is recorded in the
index. The JSON stores shortest round-trip decimals of the solver doubles, so parsing them recovers
the exact IEEE-754 values.

Realized output (build of 2026-11-30): all 153 rows passed the gate (0 dropped). That gives 153 samples per
series, 1,071 files and 234,880,704 bytes in total. The nfp histogram is 1:8, 2:27, 3:63, 4:28, 5:27. Exact zeros
make up about 1.5–2.3% of the geometry fields (inactive axis modes) and none of the Nyquist fields.

Excluded fields:
- 1-D profiles and scalars. In vacuum the pressure and current are near zero: betatot is about 1e-6 and ctor is about 1e-10.
- The half-mesh `lmns`, because it duplicates `lmns_full`.
- `bsubumnc`, `bsubvmnc` and `bsubsmns`. In a current-free vacuum field these covariant spectra are
  dominated by round-off residuals of 1e-17 to 1e-23.
- All finite-beta configs. They are a different physical regime and are never mixed in.

## Homogeneity gate (build and verify)

A row is accepted only when all of these hold:
- json and id are non-null
- the id is unique
- version is `8.52`, with ns=99, mpol=10, ntor=10, mnmax=200, mnmax_nyq=338, `lasym=false` and `ier_flag=0`
- every selected field has the exact shape
- all values are finite
- no matrix is constant, and no matrix has more than 10% exact zeros
- the (rmnc,bmnc) content is not a duplicate

A row that fails is dropped whole, and the reason is counted in
`filtered/<id>/ingest_stats.json`. A prefix probe of part.1475 showed 1.7–2.3% exact zeros in the
geometry fields (the m>0 modes at the axis) and none in the Nyquist fields.

## Decoder

`scripts/minipq.py` is a pure-stdlib reader built only for these files. It contains a Thrift compact protocol decoder,
a parquet footer/page-header model, a raw Snappy decompressor, PLAIN dictionary pages,
RLE_DICTIONARY and PLAIN data pages (v1 and v2), and RLE/bit-packed definition levels. Anything
outside that scope raises an error. `scripts/selftest_minipq.py` runs before every build and verify:
- It checks the Snappy decoder against a byte-by-byte reference on more than 300 synthetic streams that mix literal (1–4 byte
  lengths), copy-1, copy-2 and copy-4 ops, including overlapping copies, and it confirms that corrupt streams are rejected.
- It round-trips synthetic parquet files containing a dictionary page, an RLE_DICTIONARY page with nulls, and a PLAIN
  fallback page (v1 and v2).

The decoder was also run on real data. It decoded the footers of 12 small parts and the id columns of part.1475, and it Snappy-decoded the first 16 MB of part.1475's
dictionary page at about 14 MB/s, giving three complete WOut documents. The full build and verify ran on a synthetic part
assembled from those real documents, with injected null, wrong-resolution and duplicate rows. On the real
parts, the full pure-Python decode plus JSON parsing took 15–18 s per part: about 100 s for the build and about
100 s for the verify, with a peak RSS of about 430 MB.

## Scripts

- `download.sh` validates the pinned revision (sha, not gated, cardData license `mit`, every part listed)
  and the dataset card's license text. It then curls each part resumably (`-C -`, stall-based abort) and
  checks its size, LFS SHA-256, PAR1 magic, footer schema and row count.
- `build.sh` decodes the local parts only and writes `samples/<id>/<series>/part_N_rRRR_<woutid>.bin`
  plus `index/<id>/samples.jsonl`. The index also records shape, axes, wout id, plasma_config_id,
  nfp, min/max and sha256.
- `verify.sh` re-decodes every part and re-derives every sample. It compares the doubles exactly and checks the index
  fields, the hash and min/max, stray files, non-degeneracy, the manifest counts and bytes, and the uniqueness of equilibria.

## Caveats

- The download costs about 5.15 MB per equilibrium (the full WOut JSON), while about 1.54 MB per equilibrium is kept. No
  leaner source exists: every part stores the whole document in one column.
- The samples are simulated solver output, not measurements. The "vacuum" equilibria carry a tiny regularizing
  pressure (betatot about 1e-6).
