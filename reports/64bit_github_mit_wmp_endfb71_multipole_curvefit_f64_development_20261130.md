# MIT CRPG windowed-multipole curve-fit float64 development

## Outcome

Accepted `github_mit_wmp_endfb71_multipole_curvefit_f64` from the pinned MIT CRPG
WMP Library v1.1 release.

This family is distinct from the accepted `openmc_fendl32_neutron_reaction_xs_f64`
recipe:

- **That recipe:** pointwise FENDL-3.2 cross-section tables σ(E).
- **This recipe:** the fitted background coefficients of the windowed-multipole
  (WMP) representation of ENDF/B-VII.1.
  - In each equal-in-sqrt(E) window, the 0 K cross section is a local pole sum
    plus `sum_n c_n E^(n/2-1)`.
  - This recipe collects the `c_n` arrays.
  - OpenMC uses this representation for on-the-fly Doppler broadening.

It is a different source, a different evaluation and a different quantity.

## Source and rights

- **Source:** release asset `WMP_Library_v1.1.tar.gz` of
  `github.com/mit-crpg/WMP_Library`.
  - Tag v1.1 = commit `7dc9b714`, published 2018-10-19.
  - Release note: "WMP library for 423 nuclides from ENDF/B VII.1."
- **Compressed bytes:** 12,235,448
- **SHA-256:** `496cf9bffe47f5f99f3dc4d5e385ea7e8dc00c847dcc29d086f5eebf38493573`
- **Pinned docs:** `nuclides.md` and `wmp_format.md` at the tag commit.
- **License:** MIT, "Copyright (c) 2018-2021 Massachusetts Institute of Technology".
  - Source: repository `LICENSE`, pinned at master commit `2a7813d6`, SHA-256 `44c5d636…`.

The repository README describes the repository as "neutron cross section data". The
HDF5 library files are the repository's own Git LFS content.

The `LICENSE` file post-dates the v1.1 tag. To check that it covers these exact
objects, the judge fetched all 423 LFS pointer files at the license-bearing commit
`2a7813d6`. Every tarball member matches its LFS `oid sha256` and size (423/423).

The MIT grant therefore covers these exact data objects. This is not a code license
being stretched over separately hosted data, as in the Kubric case.

## Shape and conversion

Each natural record is one nuclide's WMP HDF5 file. Each sample is that file's
`/<nuclide>/curvefit` dataset:

- HDF5 shape is `[n_windows, CF order + 1, n_reactions]`, in C order.
- `n_reactions` is 2 (scattering, absorption) for 338 nuclides and 3 (with fission)
  for 85.
- CF order ranges from 2 to 10.
- Values are written byte-for-byte as stored: contiguous layout, IEEE-754
  little-endian float64.

Decoding uses a self-tested pure-stdlib HDF5 reader:

- It supports superblock v0, symbol-table groups, v1 object headers and
  contiguous/compact layout v3.
- It refuses chunked, filtered, external or big-endian data.
- Every dataset in every member must decode.

Shapes are checked against `nuclides.md` for all 423 nuclides.

Left out:

- `data`: complex poles and residues, a different quantity with a median of only 352
  values.
- `windows`, `broaden_poly` and the scalar datasets: bookkeeping.
- The ENDF/B-VIII.0 WMP set: a different evaluation.
- The separate v1.1 asset `092238.h5`: its `curvefit` is identical to the tarball
  member.

The source has no missing-value sentinel. Exact zeros are 0.51% of values, in 9
samples, and are kept as stored:

| Nuclide(s) | Zeros |
| --- | --- |
| H3, He4 | absorption column all zero |
| Th232, Pa233 | fission column all zero (threshold fission lies outside the resolved range) |
| Ar40, Sm149, Nb93, Cr52, Sm147 | a few whole windows all zero |

## Accepted output

- Source nuclides validated: 423
- Primary samples: 423
- Primary values: 1,233,804
- Primary bytes: 9,870,432
- Minimum sample: 18 values
- Median sample: 1,164 values
- Maximum sample: 38,781 values (U238)
- Samples below 1,000 values: 190 (natural per-nuclide records; nothing concatenated)
- Zero values: 6,294 (0.51%)
- Aggregate SHA-256 over samples in index order:
  `c3660eafd1218ac640eb3abed57fc8f7a189ae410d980f8bdcee45b15283521b`
- Measured breadth (zlsim): OK
  - Nearest family: `bkg_igs_galileo_broadcast_ephemeris_f64` at distance 0.0796.
  - Compression loss: 0.0457.

The local build and the independent byte-for-byte verification both completed
successfully against the pinned archive.

## Judge checks

- **Gate:** `gate.py staging/github_mit_wmp_endfb71_multipole_curvefit_f64` passed with
  no warnings.
- **Verify:** `verify.sh` re-run: `verify ok: samples=423 values=1233804
  bytes=9870432 median=1164 zero_share=0.005101`.
- **Local-only build:** `build.sh` and `verify.py` contain no network calls.
- **No credentials:** grep found no credential patterns.
- **Rights:**
  - LICENSE SHA matches at master and at `2a7813d6`.
  - All 423 tarball members match the LFS pointers at `2a7813d6` by SHA-256 and size.
- **Bytes:**
  - Full-precision doubles: 15 of 1.23M values are float32-exact.
  - 99.49% of words are distinct and 43.7% of values are negative.
  - Decades run from 1e-31 to 1e17.
  - No nonzero 8-byte word is shared between samples.
  - Every sample SHA is unique.
- **Semantics:** the curve fit was evaluated straight from the sample bytes, at
  `[window][coef][reaction]`:

  | Nuclide | Result | ENDF/B-VII.1 value |
  | --- | --- | --- |
  | H2 (no poles) | σs 3.39 b, σa 0.505 mb at 0.0253 eV | matches |
  | Li7 (no poles) | σa 45.4 mb at thermal | matches |
  | U235 | thermal window σf 585 b, σa 684 b | matches |

  This confirms both the decoding and the axis order.
- **Zeros:** the placement of every zero was checked per reaction and per
  coefficient. All are whole stored columns or windows.
- **Separate U238 asset:** the extra `092238.h5` release asset (617,437 bytes,
  2021) was decoded. Its `curvefit` equals the tarball's (0 of 38,781 values differ).
- **Novelty:**
  - `novelty.py` URL and term search: only self-matches.
  - Type, instrument and archive keys: 0 matches each.
  - Downstream: none.
- **Size precedent:** comparable to accepted `nasa_pds_gravity_harmonics_f64`
  (11.5 MB). This recipe is the whole natural population at an 81% extraction ratio.
