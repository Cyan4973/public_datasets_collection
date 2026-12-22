# AbacusSummit base light cone 0: packed 'rvint' position-velocity word, x component, at step 1090 (int32)

One primary series, `lightcone0_particle_rvint_x_word_i32`. For each of the
25 independent-phase AbacusSummit base boxes `AbacusSummit_base_c000_ph000`
to `ph024` (2 Gpc/h, 6912^3 particles, Planck2018 c000), the recipe takes the
complete `lightcones/rv/LightCone0_rv_Step1090.asdf` file. That file holds
`data.rvint`, an int32 `[N, 3]` array with one row per particle of the 10% A+B
particle subsample that crosses light cone 0 during Abacus time step 1090
(z = 0.104 to 0.157, depending on the phase). The recipe stores column 0 (the x
word) as one raw little-endian int32 file per box.

## Source and license

- Portal: https://data.desi.lbl.gov/public/cosmosim/AbacusSummit/ (DESI public data, NERSC)
- Docs: https://abacussummit.readthedocs.io/en/latest/data-products.html. Quotes:
  "The positions and velocities have been condensed into three 32-bit
  integers, for x, y, and z. The positions map [-0.5,0.5] to +-500,000 and
  are stored in the upper 20 bits. The velocites are mapped from
  [-6000,6000) km/s to [0,4096) and stored in the lower 12 bits."
  On light cones: "We store only a subsample of particles, the union of the A
  and B subsets (so 10%)"; "the light cone is structured as three periodic
  copies of the box, centered at (0,0,0), (0,0,2000), and (0,2000,0)";
  "This is observed from the location (-990, -990, -990)"; "the positions are
  referred to the center of each periodic copy".
- License: CC BY 4.0, under the DESI portal's site-wide grant at
  https://data.desi.lbl.gov/doc/acknowledgments/ ("The Dark Energy
  Spectroscopic Instrument (DESI) data are licensed under the Creative
  Commons Attribution 4.0 International License"). `download.sh` re-checks
  this sentence on every run. The accepted
  `desi_abacussummit_small_compaso_halo_npart_u32` and
  `desi_abacussummit_base_lightcone_heal_pixel_u32` rely on the same grant.
- Cite Maksimova et al. 2021 (MNRAS 508, 4017) and Garrison et al. 2021
  (MNRAS 508, 575), and include the DESI acknowledgment text.

## The value

Each stored value is a publisher-defined fixed-point word:

```
bit 31 ........................ 12 | 11 ........ 0
  signed x position (20 bits)      | x velocity code (12 bits)
  x / 2000 Mpc/h * 1e6             | (v_x + 6000 km/s) * 4096 / 12000
position = word >> 12   (arithmetic shift; box centre = 0, +-500,000 = box faces)
velocity = word & 4095  (about 2.93 km/s per unit, 2048 = 0 km/s)
```

The word is the published numeric representation of one quantized
phase-space coordinate, not container bytes. Its magnitude is dominated by
the position (2 kpc/h resolution). It is kept packed, exactly as published.

## Scope and choices

- One light cone (LightCone0), one step (FullStepNumber 1090) for every
  phase, one cosmology (c000), all 25 base phases, one component (x). y and
  z are the same packing on symmetric axes, so they are deliberately not
  emitted (no sibling clones). LightCone1/2, other steps, cosmologies and box
  sizes are never mixed in.
- **Why step 1090, and why every word is negative.** LightCone0 is the box
  itself, observed from (-990,-990,-990) Mpc/h, and positions are box-frame.
  A light-cone shell of radius r therefore reaches x >= 0 inside the box only
  when r >= 990 Mpc/h. It still reaches x < 0 only when r <= ~2983 Mpc/h,
  where the remaining in-box cap near the far corner no longer extends below
  x = 0. That two-sign window is roughly steps 498 to 902 (ph000: r = 2973
  Mpc/h at step 500, 999 at step 900, 959 at step 910). There the 25
  LightCone0 files total about 3.2 to 23 GB per step, so the x column alone
  would be about 1.7 GB or more, above the 1 GB primary cap. Every affordable
  step is single-signed:
  - High z (steps 440 to 460, r ~ 3300 Mpc/h): x is all positive, a thin cap
    at the far box corner. Probe: ph008 Step0450 gave positions
    +387,743..+500,001.
  - Low z (steps after ~902, r < 990 Mpc/h): x is all negative, an octant
    shell near the low-x face. Probe: ph006 Step1090 gave positions
    -500,001..-342,580.

  Step 1090 was chosen. All 25 phases exist (some phases end at step 1094),
  the download is 482,514,047 bytes (15.7 to 31.8 MB per file, a 2x spread),
  and every word has its sign bit set, so the int32 two's-complement sign is
  genuinely exercised. Light-cone radius per phase is 305 to 452 Mpc/h (ph010
  lags at z = 0.157), so positions lie between about -500,001 and -270,000.
  min/max are computed from the stored int32.
- Expected output: 25 samples, 64,929,866 values, 259,719,464 bytes. The
  median sample has 2,511,994 values; the range is 2,051,571 (ph006) to
  4,385,296 (ph010).
- Order is the file order as published. Particles are grouped by slab/cell,
  so successive positions are spatially coherent: on ph006, every adjacent
  |delta position| is < 1000. The low 12 bits carry the noisier velocity
  code (ph006: 1181..3137, median 2037). Nothing is re-sorted. The rv rows
  are the 10% subsample, so they are **not** row-aligned with the heal/pid
  files (the heal files hold every particle). No correspondence with the heal
  family is claimed.
- Probe statistics on ph006 Step1090: 2,008,897 distinct words among
  2,051,571; top value share 2e-6; zlib-9 1.28x; lzma 3.4x on the first 4 MB.

## Decode

`scripts/abacus_rv.py` is pure stdlib Python 3.14, using `compression.zstd`.
It generalizes the accepted heal recipe's decoder to typesize 12.

1. Parse the ASDF tree. It must hold exactly one ndarray, `data.rvint`:
   int32, little-endian, shape `[N, 3]`, source 0.
2. Read the single 54-byte block header. Compression must be `blsc` and
   data_size must equal 12N. The `#ASDF BLOCK INDEX` tail must list only
   this block.
3. Decode the blosc1 chunks: frames `[u32 BE len][chunk]`, flags 0x94
   (zstd, don't split, bit shuffle), typesize 12 (one `[x,y,z]` row is one
   blosc element), 12 MiB chunks, 3 MiB blocks.
4. Inverse bit-shuffle each block, full or final partial, whose row count
   (bytes / 12) is a multiple of 8: 96 bit-rows of rows/8 bytes, row index
   byte*8+bit, elements LSB-first. Copy every other block unshuffled. This is
   the c-blosc 1.x `bitshuffle()` rule (size = bytes / typesize; shuffle iff
   size % 8 == 0, else memcpy). It is the same rule the heal recipe
   established empirically for typesize 4.
5. Check that MD5(decoded int32[N,3]) equals the ASDF block checksum, then
   take every third int32 starting at index 0.

Real-file checks during authoring: ph000 Step0436 (1 chunk, unshuffled
50,854-row final partial block), ph008 Step0450 (2 chunks) and ph006
Step1090 (2 chunks) all decode with MD5 equal to the block checksum. The
verifier's independent decoder produces byte-identical arrays on all three.
The whole-file POSIX `cksum` of all three equals the publisher's
`checksums.crc32` entry.

`selftest` checks the fast unshuffle against a naive per-bit reference for
typesize 4 and 12 at odd lengths, including non-multiples of 8 rows and of
the typesize. It pins the bit layout with a single set bit. It also
round-trips a synthetic 7-chunk ASDF file covering these cases:
- full blocks of 256 rows (shuffled);
- split mode with 12 streams per block;
- single blocks of 96 rows (shuffled) and 95 rows (not shuffled);
- full blocks of 103 rows (not shuffled);
- final partial blocks of 128 and 144 rows (shuffled) and of 98 and 209
  rows (not shuffled);
- a stored raw block.

It checks the x column and the signed shift/mask fields. It rejects
corrupted payloads, bad checksums, extra blocks, a wrong dtype and a wrong
shape.

## Scripts

- `discover.sh`: metadata only (listings, `checksums.crc32`, HEAD requests,
  first 16 KiB of each file). It produced `sources.tsv`. Some phases list
  bare names in `checksums.crc32`, others absolute GPFS paths; the lookup
  matches on the basename.
- `download.sh`: license check, liveness probe, then a resumable curl
  download of each pinned file (`-C -`, speed-limit stall detection, no
  `--max-time`). Each file must match its size, Last-Modified and publisher
  cksum CRC, and must decode to the pinned N and MD5 with x positions
  inside +-520,000.
- `build.sh`: decodes the local files and writes the samples, `samples.jsonl`
  (with min/max, position and velocity-code ranges, sample MD5) and
  `filtered/.../ingest_stats.json`.
- `verify.sh`: checks the publisher cksum of every download, then runs an
  independent re-decode that does not import the decoder. It uses a
  table-driven inverse bit shuffle, checks the MD5, and requires decoded
  column 0 to equal the sample bytes. It also recomputes the stats from the
  stored int32, checks the LightCone0 shell bound, and checks the degeneracy
  rules, the index fields and the manifest totals.
