# AbacusSummit base light cone 0 per-particle HEALPix pixel uint32 development

## Outcome

Accepted `desi_abacussummit_base_lightcone_heal_pixel_u32`. It holds the Nside=16384 HEALPix sky pixel of every particle that crosses AbacusSummit light cone 0 during Abacus time step 440. The data come from the 25 independent-phase base boxes. This is the first light-cone and first per-particle sky-pixel family in the corpus. The only other AbacusSummit family, `desi_abacussummit_small_compaso_halo_npart_u32`, uses different files (small boxes, `halo_info`) and a different quantity (halo particle counts).

Strict v2 rates it STRONG. The nearest family is `local:fhwa_hpms2023_road_section_aadt_u32` at fdist 0.549 (d_bf 0.46, c_top3 0.69). best_bf is 25.6, the top operation is `zl.delta_int`, and gap_pct is 18.64.

## Source and rights

- **Source:** the DESI public data portal, `https://data.desi.lbl.gov/public/cosmosim/AbacusSummit/AbacusSummit_base_c000_phNNN/lightcones/heal/LightCone0_heal_Step0440.asdf`, for NNN = 000..024.
- **Box parameters:** 2 Gpc/h, 6912^3 particles, Planck2018 c000 cosmology.
- **Pins:** 25 whole files, 807,526 to 4,047,073 bytes each, 56,709,387 bytes in total. `sources.tsv` pins each file's size, Last-Modified, tree length, n, block allocation and ASDF block MD5.
- **License:** CC BY 4.0, under the DESI portal's site-wide data license (https://data.desi.lbl.gov/doc/acknowledgments/), which covers "the DESI data available through this website ... for any purpose, including commercially". The accepted AbacusSummit halo recipe relies on the same grant for the same `cosmosim/AbacusSummit` tree. `download.sh` re-checks the sentence on every run.
- **Citations:** Maksimova et al. 2021 and Garrison et al. 2021, plus the DESI acknowledgment text.

## Shape and conversion

- **Natural record:** one published light-cone heal file, i.e. all particles of one box crossing LightCone0 in one step. Each file becomes one sample and is never split.
- **Decode:** a pure-stdlib parser handles the ASDF tree, which declares exactly one ndarray, `data.heal`: uint32, little-endian, source 0. It then reads the single `blsc` block and checks that the block index lists only that block. The block is made of `[u32 BE len][blosc1 chunk]` frames with flags 0x94 (zstd, don't split, bit shuffle, typesize 4). Each frame is zstd-decompressed with `compression.zstd` and bit-unshuffled. Blocks whose element count is not a multiple of 8 are copied as-is, following the c-blosc 1.x memcpy rule. That rule was confirmed by an MD5 mismatch on ph004 and on ph011 under the earlier variants.
- **Output:** the decoded bytes are written unchanged as raw little-endian uint32. MD5(sample) equals the ASDF block checksum.
- **Order:** the publisher's per-slab sorted order is kept, with no re-sort, deduplication or delta encoding.

## Accepted output

**Totals**

- Samples: 25 (one series, `lightcone0_particle_healpix_pixel_u32`)
- Values: 159,625,210
- Bytes: 638,500,840

**Per sample**

- Values per sample: 2,195,030 (ph008) to 11,797,213 (ph020); median 6,157,650 (ph009)
- Pixel range: 63,127,499 to 66,224,176 overall, 26 bits; all values are below 12·16384² = 3,221,225,472
- Distinct values: 176,529 to 981,171
- Most common value share: 0.024% to 0.187%
- Zero deltas: 71.9% (ph004) to 78.6% (ph003)
- Slab descents: 83 (ph008) to 193 (ph020)

**Byte planes and compressibility**

- Byte 3 is always 0x03.
- Byte 2 takes 11 to 28 distinct values (0xC3 to 0xF2).
- Bytes 0 and 1 carry the in-patch position.
- zlib-6 ratio is 6.4 to 7.8 on a 4 MB prefix.

**Geometry (judge-measured)**

- Under a NESTED decode, every sample is one compact patch, θ 53.6° to 57.1° and φ 42.5° to 47.6°. That is the cone clipping the far corner of the replicated box along the (1,1,1) diagonal.
- Redshift is 1.759 to 1.823, depending on the phase.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it passed in 37 s. It does not import the build decoder. It forward bit-shuffles each stored sample and compares the result with every zstd-decompressed blosc stream from the downloaded file (3 to 16 streams per file). It also checks the exact ASDF declaration, the block header and the block-index tail, the MD5 against the pin, the range and degeneracy rules, every index field and the manifest totals.
- **Local build only:** `build.sh` and `build_samples.py` read only `.data/downloads`.
- **Bytes:** I read ph000, ph008, ph011 and ph020 in full with array/struct.
  - Deltas within runs: about 75% are 0, 18% are 1, 5% are 2 to 5, and about 0.1% exceed 100.
  - There are 84 to 194 ascending runs per file, with a median run of 20k to 64k values.
  - All 25 MD5s are distinct.
  - There is no fill and no interleave: one scalar per particle.
- **Semantics:** I implemented HEALPix pix2vec for both orderings. The NESTED decode gives a compact patch. Inside each slab run the x component of the direction is nearly constant (std ≈ 0.0003), which is an x = const slab plane on a thin shell. The RING decode gives incoherent full-φ arcs. So the values really are NESTED sky-pixel coordinates, not identifiers.
- **Near-duplication:** I compared ph004, ph005, ph007 and ph013, whose min/max are nearly identical.
  - The exact-pixel Jaccard overlap is 0.91 to 0.96, because the light-cone footprint is the same.
  - Particle counts in 256-pixel NESTED cells correlate only at r = 0.08 to 0.23, so the density fields are independent.
  - Sampled shared 64-value windows: 20 hits in about 290k probes.
- **Width:** native uint32 with values above 2^16, and the source dtype is uint32. The constant top byte comes from the NESTED face-0 geometry of the patch, not from widening, and there is no 24-bit width.
- **Rights:** I read the fetched license page text myself. The same grant and tree were reviewed in depth for the accepted halo recipe on 2026-12-20. No credentials appear in any script.
- **Novelty:**
  - The repo copy of `novelty.py --url` still crashes ("Invalid IPv6 URL" from an existing recipe), so I ran a patched copy under `/tmp`.
  - Its only same-portal match is the halo recipe.
  - The healpix term hits are WMAP float sky maps and DESI flux/coefficient products. There are no downstream hits.
  - `--type/--instrument/--archive` returned 0/0/0.
  - Nearby u32 index streams (isis_sans2d neutron pixel id, EMPIAR EER event index, fourdn bin2_id, timsTOF index) are not Strict v2 neighbours.
- **Non-blocking documentation gaps:**
  - The manifest `semantic_meaning` and the README say the cone "covers only a small sky patch near the pole". The patch is actually about 3.5° × 5° centred near θ ≈ 55°, φ ≈ 45°, the box body diagonal. The ordering scheme, NESTED, is not stated.
  - The 26-bit range follows from NESTED face 0, not from the patch being near the pole.
  - The correct geometry is recorded above; no value or count is affected.
