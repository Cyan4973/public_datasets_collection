# ExoMolOP TauREx R15000 molecular absorption cross-section float64 development

## Outcome

Accepted `exomolop_taurex_r15000_molecular_xsec_f64`. The source is two whole ExoMolOP TauREx-format cross-section files from the official ExoMol database:

- H2O, POKAZATEL line list
- CH4, YT34to10 line list

Each primary sample is one complete absorption cross-section spectrum σ(ν; P, T) at one (molecule, pressure, temperature) grid point, written unchanged as native IEEE-754 binary64.

This family is distinct from `exomol_state_energy_levels_f64`, the only other recipe on the same host:

- That recipe decodes `.states` text columns: rovibronic level energies in cm⁻¹, one value per quantum state.
- This recipe keeps computed, P/T-dependent opacity spectra on a fixed R=15000 wavenumber grid, from different files.

It is also unrelated to `openmc_fendl32_neutron_reaction_xs_f64`, which holds neutron-nucleus σ(E) on irregular resonance grids.

## Source and rights

| molecule | file | bytes | SHA-256 |
|---|---|---|---|
| H2O | `1H2-16O__POKAZATEL__R15000_0.3-50mu.xsec.TauREx.h5` | 365,310,072 | `ba9d455db93809661aee79e7d322fde19da0236af1c1a9bb68f5b24735efb7fb` |
| CH4 | `12C-1H4__YT34to10.R15000_0.3-50mu.xsec.TauREx.h5` | 365,310,264 | `87fe3971038a3b1975a341cf2ef8632d76ec612b093f812479833072c738d11d` |

- Host: `https://www.exomol.com/db/<molecule>/<isotopologue>/<line list>/`.
- Pinned per file: Last-Modified (2020-02-26 for H2O, 2020-09-03 for CH4), ETag, size and SHA-256. A mismatch is fatal in download, build and verify.
- License: CC BY-SA 4.0. `https://www.exomol.com/data/licence/` states: "All data in ExoMol is released under the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0) licence."
  - ExoMolOP is listed among the site's databases.
  - The opacity product page carries no separate terms.
  - `download.sh` re-checks the licence text on every run.
- Attribution and share-alike are carried in the manifest and README:
  - Chubb et al. 2021, A&A 646, A21 (ExoMolOP)
  - Polyansky et al. 2018 (POKAZATEL)
  - Yurchenko et al. 2017 (YT34to10)

## Shape and conversion

Each file is HDF5 superblock v0 with a symbol-table root group. `xsecarr` has these properties:

- shape (22 pressures, 27 temperatures, 76,744 bins)
- type H5T_IEEE_F64LE
- contiguous layout v3, no filter pipeline
- 364,687,488 bytes, at offset 622,568 (H2O) and 622,736 (CH4)

`scripts/h5walk.py` is a pure-stdlib reader for exactly this subset. It rejects chunked or filtered layouts, big-endian floats, truncation and EOF mismatches. The build first runs an 18-check self-test on synthetic HDF5 files.

Each row `xsecarr[p][t][:]` (613,952 B) is copied byte for byte into `<line_list_key>__pPP_tTT.bin`. The grids are as follows:

- Pressure: 22 log levels from 1e-5 to 100 bar.
- Temperature: 100-2000 K in 100 K steps, then 2200-3400 K in 200 K steps.
- Wavenumber: 199.993-33,333.33 cm⁻¹, constant ratio 1+1/15000, byte-identical in both files.

The three grids are emitted as auxiliary series only (6 samples, 1,228,688 B).

Fill rule, identical in build and verify:

- A spectrum with more than 50% exact zeros, or fewer than 1,000 distinct values, is dropped.
- NaN, Inf or negative values anywhere are fatal.

None were dropped.

## Accepted output

- Primary samples: 1,188 (594 H2O + 594 CH4); 0 dropped
- Primary values: 91,171,872 (76,744 per sample; median 76,744)
- Primary bytes: 729,374,976 (99.8% of the 730,620,336 B download)
- H2O value range: 6.51e-39 .. 2.876e-15 cm²/molecule, no zeros, all 76,744 values distinct in every spectrum
- CH4 value range: 4.88e-49 .. 1.714e-17 cm²/molecule
- CH4 zeros: exactly 15,326 per spectrum (19.97%, 9,103,644 total), in one contiguous block from 12,000.2 cm⁻¹ to the grid end, where the YT34to10 line list stops. All non-zero values are distinct (61,419 distinct per spectrum).
- Aggregate primary SHA-256: `b46ad64de7585dae795512c81150b6c92794bd112b2f090d649af69e460ea708`
- Breadth (zlsim, driver): STRONG. Nearest family is `geoschem_gc1470_fullchem_restart_species_f64` at distance 0.1418; mode share 0.1997 (the CH4 zero block).

## Judge checks

- **Gate.** `gate.py` PASS, no warnings.
- **Verify.** I re-ran `verify.sh`: OK in 22.8 s, byte-for-byte against both source files, aggregate SHA as above.
- **Provenance.** Script mtimes predate the driver download; only the pins and README changed afterwards. `validate-source` re-run on both local files passes with `pinned=true`.
- **Build locality.** `build.sh` and its scripts make no network calls and read only `.data/downloads`.
- **Bit patterns.** I inspected 10 spectra across the P/T corners with `struct`:
  - Mean mantissa trailing zeros are about 1.0.
  - 0 subsampled positive values round-trip through float32.
  - `repr` lengths are 14-17 significant digits.
  - So this is genuine binary64, not widened, and `ieee754` is correct.
- **Duplicates.** All 1,188 sample SHA-256 values are distinct.
- **Pressure behaviour.** Neighbouring-pressure behaviour is physical. At 100 K, about 66% of bins scale by ~2.20 per pressure step, which is Lorentz-wing scaling.
- **Near-duplicates.** Only 12 of 567 H2O and 3 of 567 CH4 adjacent-pressure pairs agree to p90 relative difference below 1e-3, all at the lowest pressures and high T (Doppler regime). None share identical non-zero words.
- **Rights.** I read the licence page snapshot myself, and confirmed the opacity product page has no separate terms.
- **Novelty.** `novelty.py` (URL, terms, type/instrument/archive, vocabulary) found no molecular opacity or cross-section family locally, in staging, in the registry, in the ledger or downstream.

## Caveats

- Only two molecules: two whole files are the most that fit under the 1 GB cap. A future sibling could range-fetch further molecules (CO2, NH3, …) as a separate bounded selection.
- Documentation erratum: the README's realized-output section says "the largest value overall is 1.7e-17 cm^2/molecule (CH4)". That is CH4's maximum. The overall maximum is 2.876e-15, from H2O. The manifest's semantic range (about 1e-49 to 1e-15) is correct, and the data are unaffected.
- CH4 spectra above 2000 K are ExoMolOP's own extrapolation beyond the line list's stated temperature range. They are kept as distributed.
