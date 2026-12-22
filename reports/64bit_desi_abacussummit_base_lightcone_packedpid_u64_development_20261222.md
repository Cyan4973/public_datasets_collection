# AbacusSummit base light cone 0 'packedpid' Lagrangian-index/density word uint64 development

## Outcome

Accepted `desi_abacussummit_base_lightcone_packedpid_u64`.

**What each value is:** the AbacusSummit per-particle 64-bit PID/aux word, `data.packedpid`. Layout, from abacusutils `bitpacked.py`:

```
bit 63..59 | 58 ........ 49 | 48     | 47 | 46 ... 32 | 31 | 30 ... 16 | 15 | 14 ... 0
  zero     | density code   | tagged | 0  |  k index  | 0  |  j index  | 0  |  i index
```

- `i`, `j`, `k` (0..6911) are the particle's integer coordinates on the 6912^3 initial (Lagrangian) lattice. The Lagrangian position is `index * 2000/6912 - 1000` Mpc/h. In Abacus the "particle ID" is defined as this lattice position.
- The density code is the kernel-density estimate measured at output time. Density in units of the cosmic mean is `code**2`.
- `tagged` is the CompaSO L2 sticky bit.

**What it covers:** every particle of the 10% A+B subsample that crosses light cone 0 during Abacus time step 460 (z 1.646–1.700, depending on the phase), in the 25 independent-phase AbacusSummit base boxes.

**Relation to existing families:**
- It is the fourth AbacusSummit recipe and the first at 64 bits.
- `desi_abacussummit_base_lightcone_heal_pixel_u32` uses `lightcones/heal/` at Step0440 and holds HEALPix pixel ids of all particles.
- `desi_abacussummit_base_lightcone_rvint_x_word_i32` uses `lightcones/rv/` at Step1090 and holds the packed position-velocity x word.
- `desi_abacussummit_small_compaso_halo_npart_u32` holds halo particle counts.
- No local or downstream family carries a Lagrangian-index/density word at any width. It is labelled new_quantity, not new_source, because the portal and simulation suite are already in the corpus.

**Strict v2: STRONG.**
- best_bf 3.95, top operation `zl.field_lz`.
- gap_pct -19.71: the production model is well below parity.
- Nearest family is `local:mdpl2_nbody_dm_particle_xyz_f64` at fdist 0.1667, which is not a clone.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- **Source:** DESI public data portal, `https://data.desi.lbl.gov/public/cosmosim/AbacusSummit/AbacusSummit_base_c000_phNNN/lightcones/pid/LightCone0_pid_Step0460.asdf`, for NNN = 000..024.
- **Box parameters:** 2 Gpc/h, 6912^3 particles, Planck2018 c000 cosmology. The observer is at (-990, -990, -990) Mpc/h. At step 460 the LightCone0 shell (radius 3198–3261 Mpc/h) is a thin cap at the far box corner.
- **Pins:** 25 whole files, 7,052,856 to 12,394,487 bytes each, 239,325,368 bytes in total. For each file `sources.tsv` pins:
  - size and Last-Modified;
  - the publisher's POSIX `cksum` CRC from `lightcones/pid/checksums.crc32`;
  - tree length, N and block allocated/used size;
  - ASDF block MD5;
  - redshift, scale factor and light-cone coordinate distance.
- **License:** CC BY 4.0, under the DESI portal's site-wide data license (https://data.desi.lbl.gov/doc/acknowledgments/): "The Dark Energy Spectroscopic Instrument (DESI) data are licensed under the Creative Commons Attribution 4.0 International License ... free to share, copy, redistribute, adapt, transform, and build upon the DESI data available through this website for any purpose, including commercially". The three accepted AbacusSummit recipes rely on the same grant for the same `cosmosim/AbacusSummit` tree. `download.sh` re-checks the sentence on every run.
- **Citations:** Maksimova et al. 2021 (MNRAS 508, 4017) and Garrison et al. 2021 (MNRAS 508, 575), plus the DESI acknowledgment text.

## Shape and conversion

- **Natural record:** one published light-cone pid file, i.e. all subsample particles of one box crossing LightCone0 in one step. Each file gives one sample and is never split.
- **Decode:** a pure-stdlib parser, `scripts/abacus_pid.py`, generalized from the heal/rvint decoders.
  1. The ASDF tree must declare exactly one ndarray, `data.packedpid`: uint64, little-endian, shape [N], source 0.
  2. The single `blsc` block must have data_size = 8N, and the block index must list only that block.
  3. The block payload is a series of `[u32 BE len][blosc1 chunk]` frames with flags 0x94 (zstd, don't split, bit shuffle), typesize 8, 12 MiB chunks and 3 MiB blocks.
  4. Each block is zstd-decompressed with `compression.zstd`. It is inverse bit-shuffled only when its word count is a multiple of 8 and copied as-is otherwise (the c-blosc 1.x rule). Across the 25 files there are 0 or 1 unshuffled blocks per file and 2 to 4 chunks per file.
  5. MD5(decoded uint64[N]) must equal the ASDF block checksum.
- **Output:** the array is written unchanged in the published order, which is grouped by slab and cell. There is no unpacking into sibling fields, re-sort, deduplication or delta encoding.
- **Fatal layout checks** run in download, build and verify:
  - every index is below 6912;
  - bits 15/31/47 and 59–63 are zero;
  - 0 < tagged count < N;
  - at least 50 distinct density codes, with no code at 60% or more;
  - at least 1000 distinct words, with no word at 1% or more.

## Accepted output

**Totals**

- Samples: 25 (one series, `lightcone0_particle_packedpid_u64`)
- Values: 96,513,455
- Bytes: 772,107,640

**Per sample**

- Values per sample: 2,862,484 (ph008) to 5,147,333 (ph022); median 3,741,839 (ph019)
- Word range: 5,331 to 76,866,948,540,930,696 overall
- Distinct words: 100% in every sample
- i, j, k: each spans 0..6911 in every sample. They are concentrated in the top two grid deciles plus a periodic wrap near 0, the far-corner cap.
- Tagged words: 448,356 to 817,042 per sample (15.0–15.9%)
- Density codes: 101 to 137 distinct, maximum 100–136, median 3, code 0 at 34–36%

**Redshift:** 1.646 to 1.700, depending on the phase.

**Byte planes and compressibility**

- Bytes 0, 2 and 4 take all 256 values.
- Bytes 1, 3 and 5 take 7, the index high bits at the cap.
- Byte 6 takes 178–199 (tag plus low density bits).
- Byte 7 takes 1–2.
- On an 8 MB prefix, zlib-9 gives 1.97x and lzma 3.46–3.50x. Whole-sample zstd-19 gives 2.34x.

## Judge checks

- **Gate:** `gate.py` passes with no warnings. The builder's rewording of the semantic text ("opaque identifier" → "arbitrary label") cleared a false-positive hygiene match on a negated sentence. I confirmed the primary is decoded typed values by MD5 against the ASDF block checksum.
- **verify.sh:** I ran it myself and it exited 0 in about 78 s. Its checks:
  - all 25 publisher `cksum` CRC and length pairs;
  - an independent re-decode, using a table-driven inverse bit shuffle; `verify_samples.py` does not import `abacus_pid`;
  - decoded bytes == sample bytes and MD5 == pinned block checksum;
  - recomputed min/max, index spans, tagged counts and density-code statistics;
  - every index field and the manifest totals.
- **Local build only:** `build.sh`, `build_samples.py` and `abacus_pid.py` read only `.data/downloads`; grep finds no curl or http calls in the build path. No credentials appear in any script.
- **Bytes:** I read ph000, ph008, ph010, ph022 and ph024 with `array('Q')` and the abacusutils masks.
  - The fields decode to physically sensible values: a far-corner Lagrangian cap with periodic wrap, consecutive |Δi| with mode 1 (slab/cell grouping), a density distribution peaked at codes 0 and 3, and about 15% tagged.
  - Nondecreasing share is 0.516, so the data are not sorted.
  - All 25 block MD5s are distinct.
- **Cross-phase overlap:** phases at similar redshift share Lagrangian index triples, because the fixed A+B subsample hash and similar shell radii pick the same lattice sites.
  - ph019/ph000: 46% of index sets and 7% of full words are shared. ph000/ph008 and ph000/ph022 share 0%.
  - zstd-19 with a 2^27 window and long-distance matching saves only 0.00–0.02% on concatenated pairs, and position-aligned index equality is about 0. The samples are independent sequences, not near-duplicates.
- **Semantics (proxy question):** this is not an opaque ID.
  - The AbacusSummit data-products page, which I fetched myself, says the ID "is easily parsed as the initial grid position, as well as the kernel density estimate and a sticky bit".
  - The masks in abacusutils `bitpacked.py` (AUXXPID 0x7FFF, AUXYPID 0x7FFF0000, AUXZPID 0x7FFF00000000, AUXTAGGED 48, AUXDENS 0x07FE000000000000), which I fetched myself, match the decoded fields.
  - The word is the publisher's native packed numeric representation of Lagrangian coordinates plus a measured density, kept whole. That follows the accepted rvint packed-word precedent.
- **Width:** the source dtype is uint64 and about 56 bits are used. Nothing is widened.
- **Rights:** I fetched the license page myself. It states the portal-wide CC BY 4.0 grant, with the same scope relied on by the three accepted AbacusSummit recipes.
- **Novelty:**
  - `novelty.py --url` still crashes ("Invalid IPv6 URL" from another recipe's URL), so I grepped manifests instead. Only the three accepted AbacusSummit recipes use the portal, and none uses `lightcones/pid/`.
  - Terms `packedpid`, `lightcones/pid` and `LightCone0_pid` match nothing outside this recipe, and there are no downstream hits.
  - `--type/--instrument/--archive` returned 0/0/0.
- **Non-blocking notes:**
  - The card said the files hold all particles at z = 1.672. The recipe correctly narrows this to the 10% A+B subsample, with redshift varying by phase.
  - 25 samples is the full c000 base phase population at the pinned step.
  - Volume (772 MB) is well above the downstream selection size but within the cap, without tiling.
