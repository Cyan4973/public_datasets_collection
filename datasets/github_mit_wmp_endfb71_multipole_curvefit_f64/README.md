# MIT CRPG Windowed Multipole Library v1.1: curve-fit coefficients (float64)

The windowed-multipole (WMP) representation stores a nuclide's resolved-resonance
neutron cross sections as complex poles/residues plus, for each equal-in-sqrt(E)
energy window, a low-order polynomial background
`sum_{n=0..N} c_n E^(n/2-1)` per reaction. Both parts can be Doppler broadened
analytically, which is why OpenMC uses WMP for on-the-fly temperature treatment.
This recipe collects the background coefficient arrays (`/<nuclide>/curvefit`)
for all 423 nuclides of the MIT CRPG WMP Library v1.1, which was processed from
ENDF/B-VII.1 by vector fitting plus OpenW with a 0.1% target relative error.

- Source: release asset `WMP_Library_v1.1.tar.gz` of
  <https://github.com/mit-crpg/WMP_Library> (tag v1.1 = commit `7dc9b714`,
  published 2018-10-19, 12,235,448 bytes, SHA-256 `496cf9bf…93573`).
- License: MIT, from the repository `LICENSE` (Copyright (c) 2018-2021
  Massachusetts Institute of Technology), pinned at master commit `2a7813d6`.
  The HDF5 files are the repository's own content (Git LFS) and the tarball is
  a release asset of the same repository. Caveats: this is a software-style
  license applied to data in the same repository, and `LICENSE` was added after
  the v1.1 tag, so it is not part of the tagged tree.

## Output

One sample per nuclide: `samples/<id>/wmp_curvefit_f64/<ZZZAAA[mN]>_<nuclide>.bin`,
holding the HDF5 dataset bytes unchanged (IEEE-754 float64 LE, C order).

| quantity | value |
| --- | --- |
| samples | 423 (every nuclide in the library) |
| values / bytes | 1,233,804 / 9,870,432 |
| median / min / max values per sample | 1,164 / 18 / 38,781 |
| samples below 1,000 values | 190 |
| 2-reaction arrays (scattering, absorption) | 338 |
| 3-reaction arrays (+ fission) | 85 |

The HDF5 shape is `[n_windows, CF order + 1, n_reactions]`, so the reaction
axis varies fastest. `wmp_format.md` lists the axes in the reverse order
(reaction, coefficient, window), the Fortran-style view of the same array. The
recipe checks every shape against `nuclides.md`: windows and CF order must
match, and `n_reactions` must be 2 or 3. CF orders range from 2 to 10. The
index rows carry `shape`, `nuclide`, `n_reactions`, `zero_count`, `min`/`max`
(from the stored f64) and `sha256`.

Coefficient magnitudes span roughly 1e-32 to 1e17 (barn·eV^(1-n/2) units). Most
nonzero values lie between 1e-4 and 1e8.

### Zero share

There is no zero-filled padding. Non-fissile nuclides simply have a
2-reaction array, with no fission column at all. Exact zeros make up 0.51%
of all values (6,294 of 1,233,804) and occur in 9 of the 423 samples:

| nuclide | zero share | cause |
| --- | --- | --- |
| H3 | 50% (45/90) | absorption column all zero |
| He4 | 50% (60/120) | absorption column all zero |
| Th232 | 33.3% (5,571/16,713) | fission column all zero (3-reaction array) |
| Pa233 | 33.3% (428/1,284) | fission column all zero (3-reaction array) |
| Sm149 | 1.65% | scattered zero coefficients |
| Ar40 | 1.13% | scattered zero coefficients |
| 3 others | < 0.25% | scattered zero coefficients |

These are the library's stored values, and the recipe keeps them unchanged.
Dropping the two all-zero fission columns would change the source array's
shape for only 2 of 85 fissile-format nuclides, so no drop rule is applied.

## Not collected

- `/<nuclide>/data`: complex poles and residues (compound `{r,i}` f64). These
  are arguably the more distinctive physics, but the median is only 352
  values per nuclide and 40 nuclides have no poles. They are not emitted, not
  even as an auxiliary series, and they are never concatenated into curvefit.
- `windows`, `broaden_poly`, `E_min`, `E_max`, `spacing`, `sqrtAWR`: these are
  bookkeeping and scalar values. They are decoded only to validate the files.
- The ENDF/B-VIII.0 WMP set, distributed separately, is a different evaluation
  and is not mixed in. The extra v1.1 release asset `092238.h5` is not used.

## Decoding

`scripts/wmp_h5.py` is a minimal pure-stdlib HDF5 reader. It supports
superblock v0, symbol-table groups (TREE/SNOD/HEAP), v1 object headers with
continuations, dataspace v1/v2, IEEE float and integer datatypes, and layout
v3 contiguous or compact. Chunked, filtered, external or big-endian data
raises an error, and every dataset in every group must decode.
`scripts/selftest_wmp_h5.py` builds synthetic files to test it: 4 positive
cases (multi-SNOD two-level B-tree, continuation block, compact dataset,
dataspace v2), each byte-compared, plus 5 rejection cases. `build.sh` runs the
self-test first. The reader was also run against all 423 real members while
the recipe was written: all are contiguous and unfiltered, and all match
`nuclides.md`.

## Scripts

- `download.sh` fetches the tarball resumably and checks its size and SHA-256.
  It fetches `nuclides.md`, `wmp_format.md` (tag commit) and `LICENSE`
  (master commit), each pinned by SHA-256, and greps the MIT grant. It then
  checks that the tar holds exactly the 423 HDF5 members listed in
  `nuclides.md`.
- `build.sh` runs the self-test and `scripts/build.py`. Members are read in
  memory and never extracted. The build writes the samples, `samples.jsonl`
  and `filtered/<id>/ingest_stats.json`, which holds the zero statistics.
- `verify.sh` runs `scripts/verify.py`. It re-hashes the tarball, re-reads
  every member and byte-compares each sample with its source. It checks that
  the payload sits at the dataset's contiguous address, and that the window
  count agrees with the `windows` and `broaden_poly` shapes. It also checks
  finiteness, non-constancy, no all-zero sample, an overall zero share below
  2%, a median of at least 1,000, the index fields, and the manifest totals.

## Novelty and risks

- The nearest local recipe is `openmc_fendl32_neutron_reaction_xs_f64`, which
  holds pointwise σ(E) tables from FENDL-3.2. This recipe uses a different
  evaluation (ENDF/B-VII.1), a different source, and a different quantity:
  fitted polynomial coefficients, not tabulated cross sections. `novelty.py`
  found no URL or term match for WMP or multipole.
- Byte-level breadth is unmeasured until the gate runs. Short per-window
  polynomial coefficient blocks may sit close to the DE440 Chebyshev
  coefficient family in zlsim.
- The family is small (9.9 MB), but it is the complete natural population.
  The median of 1,164 values clears the 1,000 floor only modestly, and
  190 of 423 nuclides are below 1,000 values.
