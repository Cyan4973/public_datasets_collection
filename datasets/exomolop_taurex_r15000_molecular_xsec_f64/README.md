# ExoMolOP TauREx R15000 molecular absorption cross sections (H2O, CH4), float64

Temperature- and pressure-dependent molecular absorption cross sections
(cm^2/molecule) from the ExoMolOP database (Chubb et al. 2021), in the
TauREx HDF5 format at resolving power R = 15000 over 0.3-50 um. Each file
holds `xsecarr[22 pressures][27 temperatures][76,744 wavenumber bins]` as
contiguous IEEE-754 binary64. This recipe takes two whole files:

| molecule | line list | file bytes | spectra |
|---|---|---|---|
| H2O | 1H2-16O POKAZATEL | 365,310,072 | 594 |
| CH4 | 12C-1H4 YT34to10 | 365,310,264 | 594 |

One sample = one spectrum `xsecarr[p][t][:]` at one (molecule, P, T) grid
point, written unchanged: 76,744 float64 values, 613,952 bytes. Expected
output: 1,188 primary samples, 91,171,872 values, 729,374,976 bytes. Pressures
are 22 log levels from 1e-5 to 100 bar. Temperatures are 27 levels from 100 to
3400 K. The wavenumber grid, pressure grid and temperature grid of each file
are emitted as auxiliary series.

## License and attribution (CC BY-SA 4.0)

<https://www.exomol.com/data/licence/>: "All data in ExoMol is released under
the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)
licence." Derived samples stay under CC BY-SA 4.0 (share-alike). Credit
ExoMol/ExoMolOP and cite:

- K. L. Chubb et al., *The ExoMolOP database: Cross sections and k-tables for
  molecules of interest in high-temperature exoplanet atmospheres*, A&A 646,
  A21 (2021), doi:10.1051/0004-6361/202038350
- H2O POKAZATEL: O. L. Polyansky et al., MNRAS 480, 2597 (2018),
  doi:10.1093/mnras/sty1877
- CH4 YT34to10: S. N. Yurchenko et al., A&A 605, A95 (2017),
  doi:10.1051/0004-6361/201731026

Changes made: the HDF5 container is decoded, and each spectrum row is
written as a raw little-endian float64 file. No values are altered.
`download.sh` re-checks that the licence page still states CC BY-SA 4.0.

## Scripts

- `download.sh`: for each file in `sources.tsv`:
  - send a HEAD request and check Content-Length and Last-Modified against
    the pins (set `EXOMOLOP_ALLOW_METADATA_DRIFT=1` to tolerate drift; the
    structural pins still apply)
  - fetch the whole file with resumable curl (`-C -`, stall-based abort)
  - run `scripts/exomolop_xsec.py validate-source` before renaming `.part`.
    This walks the HDF5 structure and checks the identity strings, the P/T
    grids, the wavenumber grid, `xsecarr` (shape, H5T_IEEE_F64LE, contiguous
    layout, no filter, pinned offset) and three spot-check spectra, then
    records the SHA-256. Both SHA-256 values were pinned in `sources.tsv`
    from the first download (2026-11-30); a mismatch is fatal in download,
    build and verify.
- `build.sh`: runs the HDF5 walker self-test (`scripts/selftest_h5walk.py`,
  synthetic files), then `scripts/exomolop_xsec.py build`.
- `verify.sh`: `scripts/verify_xsec.py`. It re-walks each file, re-reads all
  1,188 source spectra and re-applies the fill rule with its own struct-based
  statistics. It then checks byte-for-byte equality of every sample, every
  index field, the sample file set, that the two wavenumber grids are
  identical, the manifest totals and the volume policy.

## Fill rule (identical in build and verify)

- A spectrum with more than 50% exact zeros, or fewer than 1,000 distinct
  values, is dropped and listed in `filtered/<id>/ingest_stats.json`.
- NaN, Inf or negative values anywhere are fatal.

Pre-download probes of 12 spectra (coldest and hottest T, lowest and highest
P) found:

- H2O: no zeros
- CH4: exactly 15,326 zeros (20.0%), in one contiguous block above
  12,000 cm^-1 where the YT34to10 line list ends

So all 594 spectra per file are expected to be kept. The build fails if the
kept count differs from `EXPECTED_KEPT_SPECTRA`. Smallest positive values seen
were about 5e-49, with no subnormals. None of the values round-trip through
float32: they are native float64 with full mantissas.

Realized build (2026-11-30, all 1,188 spectra):

- 0 spectra dropped; 594 kept per molecule.
- H2O: 0 zeros in any spectrum.
- CH4: exactly 15,326 zeros (19.97%) in every spectrum, 9,103,644 in total.
- Distinct values per spectrum: at least 61,419 (CH4 p00_t00); the median
  spectrum has all 76,744 values distinct.
- Smallest positive value per spectrum ranges from 4.9e-49 to 1.3e-24; the
  largest value overall is 1.7e-17 cm^2/molecule (CH4).
- In a 1-in-50 subsample of every spectrum, the only values that survive a
  float32 round-trip are the exact zeros.
- Primary bytes 729,374,976; aggregate primary SHA-256
  b46ad64de7585dae795512c81150b6c92794bd112b2f090d649af69e460ea708.

## HDF5 decoding

`scripts/h5walk.py` is a pure standard-library reader for exactly the subset
these files use:

- superblock v0
- symbol-table root group (v1 B-tree, SNOD nodes, local heap)
- v1 object headers with continuation messages
- dataspace, datatype and layout messages
- vlen strings via the global heap

It rejects anything else. `scripts/selftest_h5walk.py` assembles synthetic
HDF5 files and checks that the reader:

- reads back exactly what was written
- reports chunked layouts and filter pipelines
- rejects big-endian floats, truncated buffers and a wrong EOF address

The real file headers, fetched by 128 KB range requests, parse to these
pinned offsets: `xsecarr` at 622,568 (H2O) and 622,736 (CH4), 364,687,488
bytes = 22 × 27 × 76,744 × 8 each.

## Scope choices and caveats

- One product only: TauREx R15000 xsec. No k-tables, no other resolutions,
  and one line list per molecule.
- Two molecules as whole files (~731 MB download) rather than range-fetching
  a subset of more molecules. This follows the screener's preference for
  pinned whole files. Downstream sub-samples ~100 MB per family anyway.
- Neighbouring grid points of the same molecule are strongly correlated (the
  same line forest at slightly different P or T). This is real structure of
  the material (each spectrum is a distinct ExoCross calculation), not
  copied records.
- Novelty: the only same-host recipe is `exomol_state_energy_levels_f64`
  (energy-level text columns from `.states` files, a different file and
  quantity). `openmc_fendl32_neutron_reaction_xs_f64` is a neutron-nucleus
  pointwise sigma(E) on irregular resonance grids, which is different physics.
