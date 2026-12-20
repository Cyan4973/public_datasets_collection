# AbacusSummit small-box CompaSO L1 halo particle counts uint32 development

## Outcome

Accepted `desi_abacussummit_small_compaso_halo_npart_u32`. It is the first halo-catalog family in the corpus: the per-halo particle count `N` (halo mass in particle units) of the CompaSO L1 halos of AbacusSummit N-body simulation boxes. The only other N-body family is `mdpl2_nbody_dm_particle_xyz_f64`, which holds particle positions from a different simulation. Strict v2 rates it STRONG: the nearest family is `tr_ood:wikimedia_clickstream_count_u32` at fdist 0.3696, and the production model's gap is -11.91%.

## Source and rights

- Source: the DESI public data portal, `https://data.desi.lbl.gov/public/cosmosim/AbacusSummit/small/`. The listing has 1,883 `AbacusSummit_small_c000_phNNNN` boxes, ph3000..ph4999.
- Objects: `halos/z0.500/halo_info/halo_info_000.asdf`, about 1.21 GB per box. Only three byte ranges are fetched per box: the YAML tree, the `#ASDF BLOCK INDEX` tail, and the complete `data.N` block (about 7.0 MB). Each object's size, Last-Modified, tree and index SHA-256, block span and ASDF block MD5 are pinned in `sources.tsv`.
- Range bytes downloaded: 210,932,198.
- License: CC BY 4.0, from the DESI portal's site-wide data license (https://data.desi.lbl.gov/doc/acknowledgments/), which covers "the DESI data available through this website". The portal keeps third-party material in `public/external/`. `cosmosim/` is a DESI tree described as data sets "related to cosmological simulations (e.g. Abacus)", although that landing-page entry is currently inside an HTML comment. AbacusSummit was designed to meet DESI's simulation requirements. Its documentation asks only for citations (Maksimova et al. 2021; Garrison et al. 2021; Hadzhiyska et al. 2022 for CompaSO) and states no contrary terms. Precedent: the IRRMC site-wide CC0 recipes.

## Shape and conversion

- Natural record: one whole simulation box at one redshift. Every selected small box has exactly one `halo_info_000.asdf` at z0.500, so a sample is the complete `N` column in file order (CompaSO slab/cell order).
- Selection: 30 boxes evenly spaced over the sorted listing. ph4515, ph4583 and ph4722 have no z0.500 halos and were replaced by the next box.
- Decode: a pure-stdlib parser reads the ASDF block header, the `[u32 BE len][blosc1 chunk]` frames (flags 0x91: zstd, byte shuffle, typesize 4), the per-block zstd streams (`compression.zstd`), and inverse-shuffles them. The decoded array is written unchanged as raw little-endian uint32.
- Integrity: MD5 of every sample equals the ASDF block-header checksum of the decoded array, and equals the pin.
- Not emitted: `L0_N`, `L2_N`, `npoutA/B`, `ntaggedA/B`, `npstartA/B`, ids and float halo properties.

## Accepted output

- Samples: 30 (one series, `compaso_l1_halo_npart_u32`)
- Values: 186,948,271
- Bytes: 747,793,084
- Values per sample: 6,216,293 to 6,243,760 (gate median 6,232,191.5)
- Per box: min 35 (= MinL1HaloNP), max 299,055–652,095, distinct values 20,160–20,458, most common value 35 at 2.345–2.362%, and 457–518 values above 65,535 (about 0.008%)
- Percentiles (ph3000, ph3963 and ph4999 agree): p10 39, p25 48, median 73, p75 151, p90 about 383, p99 about 3,260, p99.9 about 17.7k
- Byte planes: b0 nonzero in 99.9% of values, b1 in 14.9%, b2 in about 0.008%, b3 never

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it passed in 18 s. It checks every blosc stream (12 per box) against a forward shuffle of the stored sample, independently of the build decoder.
- **Bytes:** I read three samples in full with `struct`. The value distribution is a smooth mass function falling from 35. Log-N lag-1 correlation is about 0.13 (weak spatial order). The sum of N is about 1.64e9 of NP = 5,159,780,352, which is plausible. All 30 MD5s are unique, and there is no fill and no interleave.
- **Provenance:** for ph3684 and ph4238 I compared MD5(sample) with bytes 38:54 of the downloaded upstream block header and they match. The tree declares `N` as source 7, uint32, little-endian, shape [n_halos], as a separate array from `L0_N`/`L2_N`. Header facts: SODensityL1 258.25, ParticleMassHMsun 2.109e9, BoxSizeHMpc 500, ppd 1728.
- **Width:** native uint32, with the tail crossing 2^16 in every box. Only about 0.008% of values use byte 2 and byte 3 is never used, so the width is thinly used. That comes from the halo mass function, not from widening. It is accepted on the precedent of `ncbi_geo_grch38_rnaseq_raw_counts_u32` (0.0785%) and Hi-C counts u32. A u16 representation would lose data.
- **Rights:** I read the license page text, the `/public/` index HTML (cosmosim is not under `external/`, and its entry is commented out), and the AbacusSummit data-access and citation pages (citations only, no license). abacusnbody.org failed TLS from this environment.
- **Novelty:** `novelty.py --url` crashes (Invalid IPv6 URL in an existing recipe), so I ran the `--terms` check and grepped by hand. Neither found the source or the quantity in any layer. `--type/--instrument/--archive` returned 0/0/0.
- **Non-blocking documentation gaps:** the README's probe statistics describe ph3001, which is not in the sample set. The builder's summary gave max as "330k–581k"; the realized range is 299,055–652,095. The exact figures are recorded above.
