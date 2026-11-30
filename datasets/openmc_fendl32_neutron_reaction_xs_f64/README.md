# FENDL-3.2 neutron elastic and capture cross sections at 294 K (OpenMC HDF5), float64

This recipe collects pointwise continuous-energy neutron reaction cross sections
from the official OpenMC FENDL-3.2 HDF5 library. For each nuclide it takes the
stored float64 vectors for two reactions at one temperature (294 K):

- `elastic_mt002_294k_xs_barn_f64` (primary): `/<Nuc>/reactions/reaction_002/294K/xs`,
  the elastic-scattering cross section in barns
- `capture_mt102_294k_xs_barn_f64` (primary): `/<Nuc>/reactions/reaction_102/294K/xs`,
  the radiative-capture (n,gamma) cross section in barns
- `energy_grid_294k_ev_f64` (auxiliary, does not count toward floors):
  `/<Nuc>/energy/294K`, the incident-energy grid in eV. `xs[i]` belongs to
  `energy[threshold_idx + i]`.

One sample holds one nuclide's table for one reaction, which is the natural
record in the source file. The two reactions stay in separate series. Other
MT numbers and the photon sub-library are not used. FENDL-3.2 provides only one
temperature, so there is nothing else to leave out on that axis.

## Source and processing chain

FENDL-3.2 is the IAEA evaluated library. IAEA NDS processed it into ACE files
with NJOY (resonance reconstruction, linearization, Doppler broadening to
293.6 K). The OpenMC team converted those files to HDF5 with `openmc.data`.
The archive is a single tar.xz on Argonne's box.com share, linked from
<https://openmc.org/data/>:

- `https://anl.box.com/shared/static/3cb7jetw7tmxaw6nvn77x6c578jnm2ey.xz`
  (`fendl32.tar.xz`, 335,955,104 bytes, from the probe's Content-Range). It
  contains `fendl-3.2-hdf5/cross_sections.xml`, 61 `photon/*.h5` files and
  192 `neutron/*.h5` files.
- Upstream publishes no checksum. The sha256 was pinned from the first full
  download (2026-11-30):
  `374d60526ff740ee2f6720524ad8dc3c76edb818bb257d1c72d8ed51c0739a2c`.
  download.sh also checks the exact size, xz integrity, the HDF5 signature of
  every neutron member, and that both the archive and cross_sections.xml hold
  192 neutron libraries.

## Rights

- The source of <https://openmc.org/data/> is `data.md` in
  `openmc-dev/openmc.org`, pinned at commit
  `5639fc5b5d18fd045d398886a7b2ba84c2b1cb4e` (sha256 `3f6b8b99…c099`).
  Its frontmatter says `license: CC-BY-4.0`. The text says "The data
  libraries listed here have been produced by the OpenMC development team",
  and the page links this exact archive. download.sh downloads that pinned
  file and checks all three statements.
- Caveat: this is the content license of the page that lists the libraries.
  No per-file license is embedded in the archive.
- Attribution: the OpenMC development team (HDF5 library), and FENDL-3.2,
  IAEA Nuclear Data Section (evaluation and ACE processing).
- The IAEA FENDL terms page (<https://www-nds.iaea.org/fendl/>) could not
  be read. It returned HTTP 403 behind a bot challenge on 2026-11-30.

## Decoding

`scripts/openmc_h5.py` is a pure-standard-library HDF5 reader limited to what
these files use:

- superblock v0
- old-style symbol-table groups (B-tree type 0, SNOD nodes, local heap)
- v1 object headers with continuation messages
- simple dataspaces
- IEEE float and fixed-point datatypes
- v1 attributes, which carry `threshold_idx`
- contiguous layout

Anything else raises an error and the build stops: compact or chunked
layouts, filter pipelines, new-style links, shared messages, and soft links.
The reader never guesses. `scripts/selftest.py` builds synthetic HDF5 files
by hand and checks two things:

- Decoding is bit-exact, including continuation blocks and a two-level group
  B-tree.
- Compact layouts, chunked layouts, filtered datasets and truncated files are
  all rejected.

During authoring the reader also decoded 5 real neutron files taken from a
24 MB range probe: Cr50, Nb93, Ni62, O16 and Sb121. In every case
`len(xs) == len(energy) - threshold_idx`.

Build (`scripts/build.py`):

1. Stream the tar sequentially, decode each neutron file, and check the
   following:
   - the root group is exactly `<Nuc>`
   - `filetype == data_neutron`
   - `294K` exists
   - the energy grid is float64, positive and non-decreasing
   - the `mt` attribute is correct
   - `threshold_idx` is valid and the length matches
   - all values are finite
2. Write the xs bytes unchanged.
3. Filter:
   - skip a nuclide in a series if it lacks that reaction
   - drop vectors under 1000 values
   - drop exact-duplicate vectors within a series, keeping the first in
     (Z, A, metastable) order
4. Record the counts in `filtered/<id>/ingest_stats.json`. They include
   negative values, zero values, and per-sample mode fractions.

`scripts/verify.py` re-streams the archive and re-derives the selection
independently, then checks:

- each sample matches the decoded dataset byte-for-byte
- each sample also appears as a contiguous byte run inside the HDF5 member,
  a check that does not depend on the parser
- index fields and sha256 values
- manifest totals
- no sample is non-finite or constant
- index min/max are taken from the stored values
- the acceptance floors are met

## Known properties

- The values come from ACE decimal text with about 7 significant digits.
  The float64 mantissas are full-width decimal conversions, not
  zero-padded: low-byte entropy is about 8 bits per value on probed samples.
- Some capture tables sit at a constant floor value for most of the grid.
  On O16 MT102, 81% of the 3,156 points equal `1e-4` b. These are genuine
  evaluation values and are kept. Build stats list every sample whose
  dominant value exceeds 50%.
- Low-byte check on the full output: the least-significant byte of each
  value has 8.0 bits (elastic) and 7.997 bits (capture) of Shannon entropy.
- Zero values: elastic has none. Capture has 18,319 zeros across 168 of
  183 samples, at most about 10% of any one sample (O17, Pt190: 131 of
  ~1,330 points). There are no negative values. No exact duplicate vectors
  were found in either series.
- `threshold_idx` is 0 for every kept MT2 and MT102 vector, so each primary
  sample has the same length as its nuclide's energy grid.

## Realized scope (build 2026-11-30)

- 192 neutron nuclides in the archive; the 61 photon files are skipped.
- elastic MT2: 184 samples, 4,058,729 values, 32,469,832 bytes. 8 nuclides
  were dropped as short (<1000 points): H1, H2, H3, He3, Li6, Li7, Be9 and
  Ca46.
- capture MT102: 183 samples, 4,057,378 values, 32,459,024 bytes. 2
  nuclides lack MT102 (H3, He4) and 7 were dropped as short: H1, H2, He3,
  Li6, Li7, Be9 and Ca46.
- Primary total: 367 samples, 8,116,107 values, 64,928,856 bytes. Values
  per sample range from 1,192 to 254,961, with a median of 16,441.
- Auxiliary energy grids: 184 samples, 32,469,832 bytes (not counted).

## Run

```bash
bash staging/openmc_fendl32_neutron_reaction_xs_f64/download.sh
bash staging/openmc_fendl32_neutron_reaction_xs_f64/build.sh
bash staging/openmc_fendl32_neutron_reaction_xs_f64/verify.sh
```
