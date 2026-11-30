# ExoMolOP Molecular Absorption Cross Sections for Exoplanet Atmospheres (TauREx format, R=15000, 0.3-50 µm, 22 Pressures x 27 Temperatures), Native Float64

- Candidate id: `exomolop_taurex_r15000_molecular_xsec_f64`
- Width: float64
- Quantity: Molecular absorption cross section sigma (cm^2/molecule) on the fixed ExoMolOP R=15000 wavenumber grid (~76,870 bins, 0.3-50 µm). Computed with ExoCross from ExoMol line lists at a given pressure (1e-5 to 100 bar, 22 log levels) and temperature (100-3400 K, 27 levels). Values span ~1e-75 to 1e-17 with some exact zeros. HDF5 dataset 'xsecarr', little-endian float64, stored contiguously.
- Source: https://www.exomol.com/data/data-types/opacity/
- Resources: https://www.exomol.com/db/H2O/1H2-16O/POKAZATEL/1H2-16O__POKAZATEL__R15000_0.3-50mu.xsec.TauREx.h5, https://www.exomol.com/db/CH4/12C-1H4/YT34to10/12C-1H4__YT34to10.R15000_0.3-50mu.xsec.TauREx.h5, https://www.exomol.com/db/CO2/12C-16O2/UCL-4000/12C-16O2__UCL-4000.R15000_0.3-50mu.xsec.TauREx.h5, https://www.exomol.com/db/NH3/14N-1H3/CoYuTe/14N-1H3__CoYuTe.R15000_0.3-50mu.xsec.TauREx.h5, https://www.exomol.com/db/OH/16O-1H/MoLLIST-OH/16O-1H__MoLLIST-OH.R15000_0.3-50mu.xsec.TauREx.h5
- License: CC BY-SA 4.0
- License evidence: https://www.exomol.com/data/licence/
- License quote: All data in ExoMol is released under the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0) licence. (This quote and evidence URL are the ones the accepted exomol_state_energy_levels_f64 recipe uses for the same /db/ tree.)
- Natural record: One cross-section spectrum at one (molecule, P, T) grid point = one row xsecarr[p][t][:] of ~76,870 float64 (~615 KB). Each molecule file holds 22x27 = 594 such spectra.
- Estimated samples: 1,232
- Estimated primary values: 94,700,000
- Estimated download bytes: 760,000,000
- Estimated primary bytes: 758,000,000
- Decode path: Each .h5 is HDF5 superblock v0 with old-style symbol-table groups (TREE/HEAP/SNOD seen) holding the datasets p(22), t(27), bin_edges, xsecarr and mol_mass. File size (365,310,264 B) equals 594 x ~76,870 x 8 plus a small header, so xsecarr is a contiguous uncompressed '<f8' block. A minimal stdlib HDF5 walk (symbol table -> object header -> dataspace/datatype/layout messages) gives its address and shape. Spectra can then be fetched as HTTP byte ranges (the server honours Range) or sliced from whole files. Probe: header parse found p = 1e-5..100 (22 values) and t = 100..3400 K (27 values). Raw '<d' reads at three offsets gave valid cross sections.
- Novelty kind: new_quantity
- Measurement type: molecular_absorption_cross_section
- Instrument line: ExoMol line lists -> ExoCross cross sections (ExoMolOP, TauREx R15000 format)
- Archive collection: exomol.com/db ExoMolOP opacity products
- Novelty evidence: novelty.py --url: same host only, via exomol_state_energy_levels_f64 (the .states energy-term text columns, a different file and quantity: level energies in cm^-1, not P/T-dependent absorption spectra). Terms 'cross section' also match openmc_fendl32_neutron_reaction_xs_f64 (neutron-nucleus pointwise sigma(E) on irregular resonance grids, different physics and grid). No opacity, k-table or TauREx files are in datasets/, staging/, the registry, the ledger or the downstream lists. The vocabulary has molecular_levels and nuclear_cross_section but no molecular absorption spectra.
- Homogeneity: One generator (ExoCross on ExoMol line lists, Chubb et al. 2021 ExoMolOP), one unit (cm^2/molecule), one wavenumber grid and one P-T grid for every molecule. Suggested pinned scope: 4 molecules (H2O POKAZATEL, CH4 YT34to10, CO2 UCL-4000, NH3 CoYuTe) x all 22 pressures x the 14 even-index temperatures. Alternatively, whole files for 2 molecules, 1,188 spectra, ~730 MB. Keep it to the TauREx R15000 xsec product only, with no k-tables or other resolutions.
- Risks: Some low-T spectra have many exact zeros or near-underflow values (a probe window at 100 MB offset had 18% zeros), so the builder must check fill dominance per spectrum and may drop the coldest T. Full-mantissa computed floats have tended toward zlsim WEAK at 64 bits, but the 60-decade dynamic range and spiky line-forest structure differ strongly from the smooth fields that failed. Each file is 365 MB, so use range fetches to stay within the cap. CC BY-SA share-alike attribution must be carried, as for the accepted ExoMol recipe.
- Probe evidence: HEAD: the H2O, CH4, CO2, NH3 and OH TauREx xsec files all return 200 with Content-Length 365,310,072-365,310,264 (Last-Modified 2020-09-03). A 64 KB range of the OH file showed the HDF5 v0 signature and dataset names xsecarr, bin_edges, t, p, mol_mass, plus units 'cm^2/molecule' and 'kelvin'. P grid 1e-05..100 (22), T grid 100..3400 K (27). Three 80 KB windows of xsecarr held 10,000 doubles each: min positive 5.7e-35 / 1.5e-75 / 4.2e-30, max 2.0e-17 / 6.1e-21 / 6.5e-18, zeros 0 / 1776 / 0, nearly all distinct.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_075035_118961.jsonl`).
