# ConStellaration VMEC++ stellarator equilibrium Fourier spectra float64 development

## Outcome

Accepted `hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64`. It contains 153 vacuum ideal-MHD quasi-isodynamic stellarator equilibria, each computed by the VMEC++ fixed-boundary solver. They come from six pinned parts of the `vmecpp_wout` config of Proxima Fusion's ConStellaration dataset.

The corpus has no other plasma-equilibrium or MHD-solver material. The nearest fusion families are measured FAIR-MAST tokamak signals: cameras, soft X-ray, and EFIT passive-structure currents. zlsim measured breadth OK, with nearest distances of 0.0675–0.0912 per series. The neighbours are robomimic sim states, AddBiomechanics, OzFlux and glove_300d; gravity harmonics is not among them.

## Source and rights

- Source: Hugging Face `proxima-fusion/constellaration`, pinned at commit `3346beff09e2e57f2b568d49e08e899c82900367`. The paper is arXiv:2506.19583.
- Config: `vmecpp_wout` (vacuum), with 148,292 equilibria in 2,001 parquet parts. The finite-beta configs are never used.
- Pinned parts (size, LFS SHA-256, footer rows):
  - `part.1475`: 118,361,191 bytes, 23 rows
  - `part.187`: 129,003,712 bytes, 25 rows
  - `part.989`: 133,885,091 bytes, 26 rows
  - `part.903`: 133,967,264 bytes, 26 rows
  - `part.1325`: 134,236,182 bytes, 26 rows
  - `part.1919`: 138,897,128 bytes, 27 rows
  - Total: 788,350,568 bytes.
- License: MIT.
  - The dataset card front matter says `license: mit`, and the card body says "**Curated by:** Proxima Fusion **License:** MIT".
  - The card describes the vmecpp_wout configs as part of the dataset.
  - At the pinned revision, the revision API reports `gated=False`, `private=False` and `cardData.license=mit`.
  - `download.sh` re-checks all of this.

## Shape and conversion

Each parquet row's `json` column holds one VMEC++ WOut document, which is one natural record.

- **Decoding.** `scripts/minipq.py` is a pure-stdlib reader for thrift compact, raw Snappy, PLAIN dictionary pages, PLAIN v1/v2 data pages, RLE_DICTIONARY and definition levels. It decodes the column, then `json.loads` parses each document.
- **Homogeneity gate.** A row is accepted only when version is 8.52, ns=99, mpol=10, ntor=10, mnmax=200, mnmax_nyq=338, lasym=false and ier_flag=0. It also needs exact shapes, finite values, no constant matrix, at most 10% exact zeros, a unique id and unique content. All 153 rows passed.
- **Output.** For each equilibrium, seven WOut fields are written unchanged, row-major [radial surface][mode], as LE IEEE-754 float64:

| series | field | shape |
|---|---|---|
| `vmecpp_wout_rmnc_f64` | R cos-coefficients | 99 x 200 |
| `vmecpp_wout_zmns_f64` | Z sin-coefficients | 99 x 200 |
| `vmecpp_wout_lmns_full_f64` | lambda, full mesh | 99 x 200 |
| `vmecpp_wout_bmnc_f64` | \|B\| Nyquist | 98 x 338 |
| `vmecpp_wout_gmnc_f64` | Jacobian sqrt(g) Nyquist | 98 x 338 |
| `vmecpp_wout_bsupumnc_f64` | B^u Nyquist | 98 x 338 |
| `vmecpp_wout_bsupvmnc_f64` | B^v Nyquist | 98 x 338 |

- **Excluded fields:**
  - 1-D profiles and scalars, because pressure and current are near zero in vacuum.
  - `lmns`, because it duplicates `lmns_full`.
  - `bsubumnc`, `bsubvmnc` and `bsubsmns`, because they are dominated by 1e-17 to 1e-23 round-off residuals in vacuum.

## Accepted output

- Equilibria: 153, with 0 dropped. Each part decodes in 15–18 s.
- Samples: 1,071, i.e. 7 series x 153.
- Primary values: 29,360,088.
  - rmnc, zmns, lmns_full: 3,029,400 each.
  - bmnc, gmnc, bsupumnc, bsupvmnc: 5,067,972 each.
- Primary bytes: 234,880,704.
  - rmnc, zmns, lmns_full: 24,235,200 each.
  - bmnc, gmnc, bsupumnc, bsupvmnc: 40,543,776 each.
- Sample sizes: minimum 19,800 values, median 33,124 values, maximum 33,124 values.
- nfp histogram: 1:8, 2:27, 3:63, 4:28, 5:27.
- Kept/download ratio: about 30%.

## Judge checks

**Mechanics and reproducibility**
- `gate.py` passes with no warnings: 29,360,088 values, 234,880,704 bytes, median 33,124.
- I re-ran `verify.sh` myself and it exited 0.
  - The snappy self-test passed 307 cases, and the parquet v1/v2 round-trips passed.
  - All 6 parts were re-decoded, and all 1,071 samples matched bit-exactly against the index, sha256, min/max and manifest counts.
  - Wall time was 1:44 and peak RSS was 397 MB.
- `build.sh` and `verify.sh` read only local downloads. `download.sh` is curl-only, resumable and stall-aborted, with no credentials.

**Decoder trust.** `verify` re-runs the same `minipq`/`extract` code, so it is not a second decoder. No pyarrow or snappy library is available to cross-check. I accepted it on four grounds:
- The snappy self-test compares against an independent byte-by-byte reference, including overlapping copies.
- I checked the decoder's tag, length and offset handling against the Snappy format spec.
- All 153 documents of about 7 MB each parse to the exact expected structure.
- My all-sample radial-smoothness scan is clean. For dominant modes (>1e-2), the worst second difference is at most 0.6% of the column maximum, always at near-axis row 4 (sqrt(s) behaviour), with no isolated corruption spikes.

**Bytes**, inspected with `struct` on 6 random samples per series plus all-sample scans:
- Ranges are physical:
  - boundary R00 is 0.94–1.00 m;
  - \|B\| is about 1 on axis;
  - the Jacobian is about 1e-3 to 1e-2;
  - lambda is O(0.1–1) rad.
- These are genuine doubles.
  - repr shows mostly 16–17 significant digits.
  - The geometry fields have a median mantissa trailing-zero count of 1.
  - In the Nyquist fields, trailing zeros grow as magnitude falls (bmnc: 1 at 1e-3, 25 at 1e-10). That is the cancellation signature of a real-space-to-Fourier transform, not truncation or widening.
- Exact zeros all match the mode structure:
  - rmnc 1.76–1.94%, zmns 2.26–2.37%, lmns_full 1.45%;
  - their sources are the axis-row m>0 modes, the (0,0) sine column, and boundary-row modes beyond the boundary's Fourier resolution;
  - the Nyquist fields have 0%.
- More than 97.5% of values in each sample are distinct.
- The 153 wout ids and 153 plasma_config_ids are all unique. The closest same-nfp boundary pair is at L2 0.0053, against a median pair distance of 0.127, so there are no duplicates.

**Rights.** I read the downloaded pinned card and revision JSON myself. The MIT license covers the dataset files, the repository is not gated, and there is no personal data.

**Novelty.**
- `novelty.py --url` matches only the candidate itself, plus unrelated recipes on the same host.
- The terms constellaration, stellarator, vmec, vmecpp, wout and proxima match nothing else, locally or downstream.
- `--type`, `--instrument` and `--archive` find no same-type members.
- Comparable modalities exist (spherical-harmonic gravity coefficients, simulated fluid fields), so the label is `new_quantity`.

**Accepted caveats**
- The seven series are coupled fields of the same 153 equilibria; the Nyquist fields are solver-derived from the geometry state. They are standard, independently consumed WOut outputs, not local remaps. The duplicate `lmns` is excluded, and zlsim measures each series as novel with distinct nearest neighbours.
- The data are simulated solver output. The "vacuum" runs carry a tiny regularizing pressure, with betatot around 1e-6.
- Documentation slips, not blocking:
  - The manifest's `semantic_meaning` (all seven series) and README line 27 say nfp is "2-5". The realized range is 1-5, with 8 equilibria at nfp=1. The README histogram, the index and `ingest_stats.json` are correct.
  - The README says 2,000 parts, while the pinned revision lists 2,001.
