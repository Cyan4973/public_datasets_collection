# AbacusSummit base light cone 0 'rvint' packed position-velocity x word int32 development

## Outcome

Accepted `desi_abacussummit_base_lightcone_rvint_x_word_i32`.

**What each value is:** the AbacusSummit 'rvint' condensed phase-space word, x component. It is one signed int32 per particle:

```
word = (x_position << 12) | x_velocity_code
```

- `x_position` is the comoving box-frame position, with [-0.5, 0.5] box units mapped to ±500,000 (2 kpc/h resolution).
- `x_velocity_code` maps [-6000, 6000) km/s to [0, 4096), about 2.93 km/s per unit.

**What it covers:** every particle of the 10% A+B subsample that crosses light cone 0 during Abacus time step 1090, in the 25 independent-phase AbacusSummit base boxes.

**Relation to existing families:**
- It is the third AbacusSummit family and the first per-particle phase-space quantity at 32 bits.
- `desi_abacussummit_base_lightcone_heal_pixel_u32` uses different files (`lightcones/heal/`, Step0440) and a different quantity (HEALPix pixel ids of all particles).
- `desi_abacussummit_small_compaso_halo_npart_u32` holds halo particle counts.
- N-body particle positions already exist at 64 bits as interleaved float64 (`mdpl2_nbody_dm_particle_xyz_f64`). This family is a different simulation and representation and adds a velocity code, so it is labelled new_quantity, not new_modality.

**Strict v2: OK.**
- best_bf 1.75, top operation `zl.range_pack`.
- gap_pct -9.41: the production model is clearly below parity.
- Nearest family is `tr_ood:cris_n20_fsr_es_real_sw_radiance_f32` at fdist 0.222 (d_bf 0.26, c_top3 0.26).
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- **Source:** DESI public data portal, `https://data.desi.lbl.gov/public/cosmosim/AbacusSummit/AbacusSummit_base_c000_phNNN/lightcones/rv/LightCone0_rv_Step1090.asdf`, for NNN = 000..024.
- **Box parameters:** 2 Gpc/h, 6912^3 particles, Planck2018 c000 cosmology.
- **Observer and geometry:** observer at (-990, -990, -990) Mpc/h. Positions are referred to the centre of the periodic copy, which for LightCone0 is the box itself.
- **Pins:** 25 whole files, 15,691,985 to 31,839,029 bytes each, 482,514,047 bytes in total. For each file `sources.tsv` pins:
  - size and Last-Modified
  - the publisher's POSIX `cksum` CRC from `lightcones/rv/checksums.crc32`
  - tree length, N and block allocated/used size
  - ASDF block MD5
  - redshift, scale factor and light-cone coordinate distance
- **License:** CC BY 4.0, under the DESI portal's site-wide data license (https://data.desi.lbl.gov/doc/acknowledgments/): "The Dark Energy Spectroscopic Instrument (DESI) data are licensed under the Creative Commons Attribution 4.0 International License", covering the DESI data "available through this website ... for any purpose, including commercially". The two accepted AbacusSummit recipes rely on the same grant for the same `cosmosim/AbacusSummit` tree. `download.sh` re-checks the sentence on every run.
- **Citations:** Maksimova et al. 2021 (MNRAS 508, 4017) and Garrison et al. 2021 (MNRAS 508, 575), plus the DESI acknowledgment text.

## Shape and conversion

- **Natural record:** one published light-cone rv file, i.e. all subsample particles of one box crossing LightCone0 in one step. Each file gives one sample (its x column) and is never split.
- **Decode:** a pure-stdlib parser, `scripts/abacus_rv.py`, generalized from the heal recipe's decoder.
  1. The ASDF tree must declare exactly one ndarray, `data.rvint`: int32, little-endian, shape [N,3], source 0.
  2. The single `blsc` block must have data_size = 12N, and the block index must list only that block.
  3. The block payload is a series of `[u32 BE len][blosc1 chunk]` frames with flags 0x94 (zstd, don't split, bit shuffle) and typesize 12, so one [x,y,z] row is one blosc element.
  4. Each block is zstd-decompressed with `compression.zstd`. It is inverse bit-shuffled only when its row count is a multiple of 8 and copied as-is otherwise (the c-blosc 1.x rule). Across the 25 files there are 0 or 1 unshuffled blocks per file and 2 to 5 chunks per file.
  5. MD5(decoded int32[N,3]) must equal the ASDF block checksum.
- **Output:** column 0 is copied unchanged in the published order, which is grouped by slab and cell. There is no re-sort, deduplication or delta encoding.
- **Step choice:** at step 1090 the shell (radius 305 to 452 Mpc/h) lies next to the box's low-x face, so every word has its sign bit set. Steps where x takes both signs (about 498 to 902) would exceed the 1 GB cap for the x column alone. This is documented in the README and manifest.
- **Not emitted:** y and z are symmetric siblings.

## Accepted output

**Totals**

- Samples: 25 (one series, `lightcone0_particle_rvint_x_word_i32`)
- Values: 64,929,866
- Bytes: 259,719,464

**Per sample**

- Values per sample: 2,051,571 (ph006) to 4,385,296 (ph010); median 2,511,994 (ph002)
- Word range: -2,048,027,098 to -1,102,411,696 overall; 100% negative
- Positions (word >> 12): about -500,001 to -500,007 at the low end (the box face plus a tiny overshoot); at the high end -269,144 for ph010 (z 0.157, radius 452 Mpc/h) and about -317k to -343k for the others
- Velocity codes (word & 4095): 501 to 3,926 overall, medians 2,037 to 2,081, SD 129 to 155 codes (about 400 km/s)
- Distinct values per sample: 2,008,897 to 4,252,169 (about 97%)
- Most common value share: 2e-6

**Byte planes and compressibility**

- Byte 3 takes 40 to 58 distinct values.
- Bytes 0 and 2 take all 256.
- Byte 1 takes 123 to 208, because it carries the high velocity-code bits.
- On a 4 MB prefix, zlib-9 gives 1.27 to 1.28x and lzma 1.61 to 1.66x.

**Redshift:** 0.104 to 0.157, depending on the phase.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it exited 0 in about 42 s. Its checks:
  - all 25 publisher `cksum` CRC and length pairs;
  - an independent re-decode that does not import the build decoder, using table-driven byte-translation unshuffle;
  - MD5 against the pinned block checksum;
  - decoded column 0 byte-identical to each sample;
  - recomputed min/max, position and velocity ranges, distinct counts and the shell bound;
  - every index field and the manifest totals.
- **Local build only:** `build.sh`, `build_samples.py` and `abacus_rv.py` read only `.data/downloads`; grep finds no curl, urllib or http calls in the build path.
- **Bytes:** I read ph000, ph006, ph010 and ph024 with struct.
  - The position and velocity fields decode to physically sensible values: a shell near the box face, and a velocity code centred on 2048 (0 km/s) with an SD of about 400 km/s.
  - Adjacent |Δpos| is p50 about 78 and p99.9 about 565, which fits cell-grouped storage (cell width about 588 units).
  - The nondecreasing share is 0.50, so the data are not sorted.
  - All 25 sample MD5s are distinct.
  - 8-value window probes found 0 shared windows in 200k for both ph004/ph005 and ph000/ph001.
  - There is no fill and no interleave: one scalar per particle.
- **Semantics:** I confirmed the packing quote ("positions map [-0.5,0.5] to +-500,000 ... upper 20 bits"; "velocites ... [-6000,6000) km/s to [0,4096) ... lower 12 bits") and the A+B 10% subsample statement on abacussummit.readthedocs.io/data-products. The word is the publisher's on-disk numeric representation, not container bytes, and its ordering is dominated by the fixed-point position. Kept-whole packed words are established precedent (LQSF flag word, MOD09A1 QA word, PS1 mask bitfield, ChemStation packed abundance codes).
- **Width:** the source dtype is int32 and the top byte is genuinely used. Nothing is widened.
- **Rights:** I fetched the license page myself. It states the portal-wide CC BY 4.0 grant with no exceptions; it does not name simulations, the same situation as the accepted heal and halo recipes. No credentials appear in any script.
- **Novelty:**
  - The repository's `novelty.py --url` still crashes ("Invalid IPv6 URL" from an existing recipe URL), so I ran a copy under `/tmp` with `normalize_url` patched.
  - Its only same-portal matches are the two accepted AbacusSummit recipes, neither of which uses `lightcones/rv/`.
  - Terms `rvint` and `lightcones/rv` match nothing outside this recipe, and there are no downstream hits.
  - `--type/--instrument/--archive` returned 0/0/1, the 1 being the heal family.
- **Non-blocking notes:**
  - The scout card says the rv rows share the heal files' row order. The recipe correctly retracts that, because the heal files hold all particles and the rv files the 10% subsample.
  - Sample count (25) is the full c000 base phase population at the pinned step. Volume (260 MB) already exceeds the downstream selection size.
