# AbacusSummit base light cone 0: per-particle HEALPix pixel numbers at step 440 (uint32)

One primary series, `lightcone0_particle_healpix_pixel_u32`. For each of the
25 independent-phase AbacusSummit base boxes `AbacusSummit_base_c000_ph000`
to `ph024` (2 Gpc/h, 6912^3 particles, Planck2018 c000), the recipe takes
the complete `data.heal` array of
`lightcones/heal/LightCone0_heal_Step0440.asdf`, the Nside=16384 HEALPix
pixel of every particle that crosses light cone 0 during Abacus time step 440
(z = 1.759 to 1.823 depending on the phase). It stores that array as one raw
little-endian uint32 file per box.

## Source and license

- Portal: https://data.desi.lbl.gov/public/cosmosim/AbacusSummit/ (DESI public data, NERSC)
- Docs: https://abacussummit.readthedocs.io/en/latest/data-products.html. Quote:
  "The HealPix pixels are computed using +z as the North Pole ... We choose
  Nside=16384 ... We output HealPix from all particles. Particle pixel numbers
  from each slab in the box are sorted prior to output."
- License: CC BY 4.0, under the DESI portal's site-wide grant at
  https://data.desi.lbl.gov/doc/acknowledgments/ ("The Dark Energy
  Spectroscopic Instrument (DESI) data are licensed under the Creative
  Commons Attribution 4.0 International License"). `download.sh` re-checks
  this sentence on every run. The accepted
  `desi_abacussummit_small_compaso_halo_npart_u32` relies on the same grant.
- Cite Maksimova et al. 2021 (MNRAS 508, 4017) and Garrison et al. 2021
  (MNRAS 508, 575), and include the DESI acknowledgment text.

## Scope and choices

- One light cone (LightCone0), one step (FullStepNumber 440), one cosmology
  (c000), all 25 base phases. LightCone1/2, other steps, other cosmologies
  and other box sizes are never mixed in.
- Step 440 keeps the download small: 25 whole files, 56,709,387 bytes. Files
  after about step 500 are 16 to 550 MB compressed.
- Expected output: 25 samples, 159,625,210 values, 638,500,840 bytes. The
  median sample has 6,157,650 values; the range is 2,195,030 (ph008) to
  11,797,213 (ph020). The count varies by phase because step 440 falls at a
  slightly different redshift in each realisation.
- Values are kept in file order, which is the publisher's per-slab sorted
  order. Nothing is re-sorted, deduplicated or delta-encoded.

## Character of the stream

The stream is made of ascending runs, one per slab, with about 83 to 193
descents per file. About 72 to 79% of deltas are zero, the rest are mostly
small positive steps. Repeated values count the particles that fall in each
pixel, so the stream is in effect a run-length encoding of the projected
density on a thin redshift shell. At z of about 1.8 the cone covers only a
small sky patch, so values lie between 63,127,499 and 66,224,176 (26 bits). The top byte is
used but stays small. All values are below 12*16384^2 = 3,221,225,472. The
pixel number is a sky-coordinate quantization, not an identifier.

## Decode

`scripts/abacus_heal.py` is pure stdlib Python 3.14, using `compression.zstd`.

1. Parse the ASDF tree. It must hold exactly one ndarray, `data.heal`:
   uint32, little-endian, source 0.
2. Read the single 54-byte block header. Compression must be `blsc`, and the
   `#ASDF BLOCK INDEX` tail must list only this block.
3. Decode the blosc1 chunks: frames `[u32 BE len][chunk]`, flags 0x94
   (zstd, don't split, bit shuffle), typesize 4, blocksize 3 MiB.
4. Inverse bit-shuffle each block that holds a multiple of 8 elements: 32
   bit-rows of n/8 bytes, row index byte*8+bit, elements LSB-first. This uses
   a big-integer bit-spread, about 0.1 s per 3 MiB block.
5. Copy every other block unshuffled. This is the c-blosc 1.x `bitshuffle()`
   rule: a block whose byte size is not a multiple of 8*typesize is memcpy'd.
   The rule depends only on the element count. It does not matter whether the
   block is full or the final partial block of a chunk. Two earlier guesses
   failed during download validation, each with an MD5 mismatch:
   - "only full blocks are shuffled" failed on ph004 Step0440. Its last chunk
     is one block of 701,081 elements, stored unshuffled.
   - "final partial blocks are never shuffled" failed on ph011 Step0440. Its
     last partial block holds 41,624 elements (a multiple of 8) and IS
     shuffled. In every earlier file, the partial blocks happened to have
     non-multiple-of-8 counts.
6. Check that MD5(decoded) equals the ASDF block checksum. The final rule was
   confirmed on the real ph000 to ph011 Step0440 files, and every file is
   re-checked on download.

`selftest` checks the fast unshuffle against a naive per-bit reference at odd
lengths (0 to 12,345 bytes, including non-multiples of 8 elements). It also
round-trips synthetic multi-chunk ASDF files with split and stored blocks,
full blocks of 101 and 1025 elements (left unshuffled), a final partial block
of 256 elements (shuffled) and partial blocks of 3, 141 and 212 elements (left
unshuffled). It checks that corrupted payloads, bad checksums, extra blocks and
a wrong dtype are all rejected.

## Scripts

- `discover.sh`: metadata only (listings, HEAD requests, first 16 KiB of
  each file). It produced `sources.tsv`.
- `download.sh`: license check, liveness probe, then a resumable curl
  download of each pinned file. Each file must match its size and
  Last-Modified and decode to the pinned n and MD5, with pixels < 12*16384^2.
- `build.sh`: decodes the local files and writes the samples, `samples.jsonl`
  and `filtered/.../ingest_stats.json`.
- `verify.sh`: an independent re-derivation that does not import the
  decoder. It forward bit-shuffles each stored sample and compares the result
  with every zstd-decompressed blosc stream. It also checks the MD5, the
  value range, the degeneracy rules, the index fields and the manifest totals.
