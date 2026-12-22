# AbacusSummit base light cone 0: packed PID/aux word (Lagrangian lattice index + density code) at step 460 (uint64)

One primary series, `lightcone0_particle_packedpid_u64`. For each of the 25
independent-phase AbacusSummit base boxes `AbacusSummit_base_c000_ph000` to
`ph024` (2 Gpc/h, 6912^3 particles, Planck2018 c000), the recipe takes the
complete `lightcones/pid/LightCone0_pid_Step0460.asdf` file. That file holds
`data.packedpid`, a uint64 `[N]` array with one word per particle of the 10%
A+B particle subsample that crosses light cone 0 during Abacus time step 460
(z = 1.646 to 1.700, depending on the phase). The recipe stores the array
unchanged as one raw little-endian uint64 file per box.

## Source and license

- Portal: https://data.desi.lbl.gov/public/cosmosim/AbacusSummit/ (DESI public data, NERSC)
- Docs: https://abacussummit.readthedocs.io/en/latest/data-products.html. Quotes:
  "A separate file contains the unique particle ID number, which is easily
  parsed as the initial grid position, as well as the kernel density
  estimate and a sticky bit that is set if the particle has ever been in the
  most massive L2 halo of a L1 halo with more than 35 particles." On light
  cones: "We store only a subsample of particles, the union of the A and B
  subsets (so 10%). Positions are in the "RV" format; ID numbers and kernel
  density estimates are in the "PID" format."
- Bit layout: abacusutils
  https://github.com/abacusorg/abacusutils/blob/main/abacusnbody/data/bitpacked.py
  (`AUXXPID = 0x7FFF  # bits 0-14`, `AUXYPID = 0x7FFF0000  # bits 16-30`,
  `AUXZPID = 0x7FFF00000000  # bits 32-46`, `AUXTAGGED = 48`,
  `AUXDENS = 0x07FE000000000000`, `ZERODEN = 49  # The density bits are 49-58`;
  `density = ((packed & AUXDENS) >> ZERODEN) ** 2`, `lagr_pos = idx * box/ppd - box/2`).
- License: CC BY 4.0, under the DESI portal's site-wide grant at
  https://data.desi.lbl.gov/doc/acknowledgments/ ("The Dark Energy
  Spectroscopic Instrument (DESI) data are licensed under the Creative
  Commons Attribution 4.0 International License"). `download.sh` re-checks
  this sentence on every run. The accepted `desi_abacussummit_small_compaso_halo_npart_u32`,
  `desi_abacussummit_base_lightcone_heal_pixel_u32` and
  `desi_abacussummit_base_lightcone_rvint_x_word_i32` rely on the same grant.
- Cite Maksimova et al. 2021 (MNRAS 508, 4017) and Garrison et al. 2021
  (MNRAS 508, 575), and include the DESI acknowledgment text.

## The value

```
bit 63..59 | 58 ........ 49 | 48     | 47 | 46 ... 32 | 31 | 30 ... 16 | 15 | 14 ... 0
  zero     | density code   | tagged | 0  |  k index  | 0  |  j index  | 0  |  i index
```

- i, j, k (0..6911): the particle's integer coordinates on the 6912^3 initial
  lattice. The Lagrangian position is `index * 2000/6912 - 1000` Mpc/h. In
  Abacus the "particle ID" is defined as this lattice position.
- density code (0..1023): the local kernel-density estimate measured by the
  code at output time. Density in units of the cosmic mean is `code**2`.
- tagged: the CompaSO L2 "sticky" bit.

So the word is a quantized Lagrangian coordinate triple plus a measured
density. It is not an arbitrary label: every sub-field has a magnitude
and an ordering meaning. It is the publisher's on-disk numeric
representation, kept packed exactly as published and not split into sibling
fields. That is the same treatment as the accepted rvint packed
position-velocity word.

## Scope and choices

- One light cone (LightCone0), one step (FullStepNumber 460) for every phase,
  one cosmology (c000), all 25 base phases. Steps, light cones, cosmologies
  and box sizes are never mixed.
- Step 460 is used by neither the accepted heal recipe (Step0440) nor the
  rvint recipe (Step1090). The pid rows are the same 10% subsample as the rv
  files, so they are not row-aligned with the heal files, which hold every
  particle. At step 460 the LightCone0 shell (radius 3198-3261 Mpc/h around
  (-990,-990,-990)) is a thin cap at the far corner of the box. The download
  is 239,325,368 bytes (7.05-12.39 MB per file). The output is
  772,107,640 bytes, under the 1 GB cap with no tiling. LightCone1/2 at the
  same step are about 285 MB each per box, so they are out of budget.
- Redshift per phase is pinned in `sources.tsv` from each file's own header,
  for example ph000 z = 1.6724 and ph008 z = 1.7 (that header holds exactly 1.7).
- Expected output: 25 samples, 96,513,455 values, 772,107,640 bytes. The
  median sample has 3,741,839 values; the range is 2,862,484 (ph008) to
  5,147,333 (ph022).
- Order is the file order as published, nothing re-sorted. Particles are
  grouped by slab/cell, so consecutive words have nearby Lagrangian indices
  (ph008 starts with i = 5667, 5667, 5670, 5685, ...; j near 0/6911,
  wrapping; k = 4..11). They are not sorted: ph008 has 1,392,139 descents in
  2,862,484 words.
- Probe statistics on ph008, a whole file fetched during authoring:
  - every word is distinct, ranging from 380,836,525 to 7.35e16;
  - i, j and k each span 0..6911;
  - 453,253 words are tagged;
  - 131 distinct density codes, median 3, 34.7% zero;
  - bits 15/31/47/59-63 are never set;
  - zlib-9 gives 1.98x and lzma 3.51x on the first 8 MB.

## Decode

`scripts/abacus_pid.py` is pure stdlib Python 3.14, using `compression.zstd`.
It is the accepted heal/rvint decoder with typesize 8.

1. Parse the ASDF tree. It must hold exactly one ndarray, `data.packedpid`:
   uint64, little-endian, shape `[N]`, source 0.
2. Read the single 54-byte block header. Compression must be `blsc` and
   data_size must equal 8N. The `#ASDF BLOCK INDEX` tail must list only this
   block.
3. Decode the blosc1 chunks: frames `[u32 BE len][chunk]`, flags 0x94 (zstd,
   don't split, bit shuffle), typesize 8, 12 MiB chunks, 3 MiB blocks.
4. Inverse bit-shuffle each block, full or final partial, whose word count is
   a multiple of 8. Copy every other block unshuffled, following the c-blosc
   1.x rule.
5. Check that MD5(decoded uint64[N]) equals the ASDF block checksum, check
   the bit layout, and write the bytes unchanged.

Real-file check during authoring: ph008 Step0460 (2 chunks, 1 unshuffled
final block) decodes with MD5 equal to the block checksum. Its whole-file
POSIX `cksum` (1571620405 7052856) equals the publisher's `checksums.crc32`
entry. The verifier's independent decoder and lane-based field recompute
agree byte-for-byte and field-for-field with the build path.

`selftest` checks the fast unshuffle against a naive per-bit reference for
typesize 4, 8 and 12 at odd lengths. It pins the bit layout with a single set
bit. It round-trips a synthetic 8-chunk ASDF file covering these cases:
- full blocks (shuffled) and split mode with 8 streams;
- single blocks of 128 words (shuffled) and 127 words (not shuffled);
- 103-word blocks (not shuffled);
- final partial blocks of 128 and 120 words (shuffled) and of 102 and 13
  words (not shuffled);
- a stored raw block.

It also checks that the field checks reject a set bit 47, a set bit 60, an
index of 6912 and an all-untagged stream. It rejects corrupted payloads, bad
checksums, extra blocks, a wrong dtype and a wrong shape.

## Scripts

- `discover.sh`: metadata only (listings, `checksums.crc32`, HEAD requests,
  first 16 KiB of each file). It produced `sources.tsv` and confirms in every
  header that FullStepNumber is 460, ppd is 6912.0, the datatype is uint64
  and the subsample fractions are A 0.03 and B 0.07.
- `download.sh`: license check, liveness probe, then a resumable curl
  download of each pinned file (`-C -`, speed-limit stall detection, no
  `--max-time`). Each file must match its size, Last-Modified and publisher
  cksum CRC, decode to the pinned N and MD5, and pass the bit-layout checks.
- `build.sh`: decodes the local files and writes the samples, `samples.jsonl`
  (with word and field statistics and the sample MD5) and
  `filtered/.../ingest_stats.json`.
- `verify.sh`: checks the publisher cksum of every download, then runs an
  independent re-decode that does not import the decoder. It uses a
  table-driven inverse bit shuffle, requires decoded == sample bytes, and
  recomputes every statistic from the stored uint64 through 16-bit lanes.
  It also checks the layout and degeneracy rules, the index fields and the
  manifest totals.
