# OpenMC FENDL-3.2 neutron elastic and capture cross sections float64 development

## Outcome

Accepted `openmc_fendl32_neutron_reaction_xs_f64` from the official OpenMC FENDL-3.2 HDF5 data library.

This is the corpus's first evaluated nuclear reaction data family. Each sample is one nuclide's pointwise continuous-energy cross section σ(E), in barns, at 294 K. The values are NJOY-processed: resonances reconstructed, linearized, and Doppler-broadened to 293.6 K. There are two separate primary series:

- elastic scattering (MT2)
- radiative capture (MT102)

No nuclear-data family exists locally, in the registry, in the ledger or downstream. Nearby material does exist: 1-D spectral curves (`spectrum_1d`) and evaluated physics tables (ExoMol `molecular_levels`, f64). The novelty kind is therefore `new_source`, not `new_modality`.

## Source and rights

- Source: <https://openmc.org/data/>, "FENDL 3.2" entry. The archive is `https://anl.box.com/shared/static/3cb7jetw7tmxaw6nvn77x6c578jnm2ey.xz` (`fendl32.tar.xz`):
  - 335,955,104 B
  - sha256 `374d60526ff740ee2f6720524ad8dc3c76edb818bb257d1c72d8ed51c0739a2c`, pinned after the first full download
  - contents: 192 neutron and 61 photon `.h5` files plus `cross_sections.xml`
- Processing chain: FENDL-3.2 evaluation (IAEA NDS) → IAEA NJOY2016 ACE files → `openmc.data` HDF5 (OpenMC development team).
- License: CC-BY-4.0.
  - The page source `data.md` is pinned at openmc.org commit `5639fc5b5d18fd045d398886a7b2ba84c2b1cb4e`, sha256 `3f6b8b99…c099`. Its frontmatter says `license: CC-BY-4.0`.
  - The page says "The data libraries listed here have been produced by the OpenMC development team" and links this exact archive.
  - The license is set on this page only: `index.md` and `myst.yml` carry no license.
  - The rendered page shows "Content License: Creative Commons Attribution 4.0 International (CC-BY-4.0) Credit must be given to the creator".
- Upstream terms:
  - The IAEA-NDS `FENDL-ENDF` and `FENDL-Processed` GitHub repositories have a `TERMS_OF_USE.md` that defers to the IAEA website terms.
  - The live IAEA terms page is behind a bot challenge. The archive.org snapshot of 2026-01-01 says content "may be adapted, translated, copied, printed and downloaded for private study, research and teaching purposes, and for use in commercial and non-commercial products or services, provided that appropriate acknowledgement of the IAEA as the source is given".
  - A separate clause says database data are "provided free of charge for educational and informational use".
- Residual risk: the CC-BY-4.0 is the content license of the page that distributes the libraries. No per-file notice ships inside the archive. Attribute both the OpenMC development team and FENDL-3.2 / IAEA NDS.

## Shape and conversion

- Format: OpenMC incident-neutron HDF5:
  - superblock v0
  - old-style symbol-table groups
  - v1 object headers with continuation messages
  - contiguous, unfiltered IEEE binary64 little-endian datasets
- Decode: a pure-stdlib reader (`scripts/openmc_h5.py`). It rejects compact, chunked and filtered layouts, shared messages and new-style links. A synthetic self-test runs in both build and verify.
- Fields:
  - `/<Nuc>/reactions/reaction_002/294K/xs`
  - `/<Nuc>/reactions/reaction_102/294K/xs`
  - `/<Nuc>/energy/294K`, auxiliary only
- `threshold_idx` is 0 for every kept vector, and `len(xs) == len(energy)` holds throughout.
- Representation: native stored float64, bytes copied verbatim, one sample per nuclide and reaction. Values carry about 7 significant decimal digits, because they come from ACE text. They are not float32 codes: only 999 of 4,058,729 elastic values are float32-exact, and 895 nonzero capture values are.
- Selection:
  - all 192 neutron nuclides are considered
  - vectors under 1000 values are dropped: H1, H2, H3, He3, Li6, Li7, Be9 and Ca46 for elastic; the same minus H3 for capture
  - H3 and He4 have no MT102
  - no exact duplicates were found

## Accepted output

| series | samples | values | bytes |
|---|---|---|---|
| `elastic_mt002_294k_xs_barn_f64` (b) | 184 | 4,058,729 | 32,469,832 |
| `capture_mt102_294k_xs_barn_f64` (b) | 183 | 4,057,378 | 32,459,024 |
| primary total | 367 | 8,116,107 | 64,928,856 |
| `energy_grid_294k_ev_f64` (aux, eV) | 184 | 4,058,729 | 32,469,832 |

- Values per sample: 1,192 (B10) to 254,961 (U238), median 16,441.
- Value ranges:
  - elastic: 1e-8 to 123,524.7 b; the small values are Fe/Ni interference minima
  - capture: 0 to 9,715,053 b
  - no NaN or negative values
- Capture has 18,319 zeros, all at energies above 20 MeV, where the evaluations set capture to 0.
- One sample is dominated by a single value: O16 capture, 81% at 1e-4 b over 1.01–20 MeV (2,554 of 3,156 values). This is a genuine evaluation plateau.
- zlsim breadth: OK.
  - elastic: nearest `gas_sensor_array_drift_uci:gas_feat_010`, distance 0.0999, loss 0.1596
  - capture: nearest `nrel_resstock2021_state_enduse_load_profiles_f64:resstock_sfd_state_enduse_energy_kwh_15min_f64`, distance 0.1067, loss 0.4748

## Judge checks

- **Gate:** re-run by me: PASS, no warnings.
- **verify.sh:** re-run by me: exit 0, `verify=ok`.
  - The self-test rejects compact, chunked, filtered and truncated files.
  - The archive was re-streamed and the selection re-derived independently.
  - Each sample is byte-equal to its decoded dataset and is found as a contiguous run in its HDF5 member.
- **Archive:** the on-disk sha256 matches the pin. The driver's download log shows the license page passing its checks, `xz_integrity=ok`, and 192/61 neutron/photon members.
- **Local-only build:** build.sh, verify.sh and `scripts/` contain no URLs, curl, urllib or credentials. The build reads only the size-checked local archive.
- **Bytes:** checked with stdlib `struct` on all primary samples.
  - Thermal (0.0253 eV) values match the known values: U235 capture 98.66 b, Au197 capture 98.67 b, Gd157 capture 253,221 b, Co59 capture 37.17 b, Fe56 capture 2.58 b, O16 elastic 3.91 b.
  - Low-byte entropy is 8.0 bits (elastic) and 7.997 bits (capture).
  - No two samples in any series share a length, so near-duplicates are impossible.
- **Rights:**
  - I read the pinned `data.md` and the rendered openmc.org/data page.
  - I checked that the license line is page-specific.
  - I read the IAEA-NDS FENDL `TERMS_OF_USE.md` and the archived IAEA website terms.
  - The openmc-dev/data MIT license covers the scripts only, so I did not rely on it.
- **Novelty:** `novelty.py` URL, terms and type/instrument/archive queries, plus the vocabulary, found no nuclear-data family locally, in the registry, the ledger or downstream.
