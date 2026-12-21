# Janelia FlyEM Male CNS v1.0 body-ID segmentation, 2048 nm level (uint32)

Tissue-bearing complete z-sections of the proofread neuron body-ID segmentation of the
Janelia FlyEM **Male CNS v1.0** connectome (the whole male *Drosophila*
central nervous system, brain plus ventral nerve cord, imaged by FIB-SEM).
The recipe uses the 2048 nm isotropic pyramid level that FlyEM publishes. It
has 368 x 306 x 526 voxels, and each sample is one uint32 label plane.

- Source: `gs://flyem-male-cns/v1.0/segmentation`, documented at
  <https://male-cns.janelia.org/download/>
- License: CC BY 4.0. The download page says "The Male CNS dataset is licensed
  under CC-BY" and links to creativecommons.org/licenses/by/4.0/.
- Download: `info` (7,606 B) and `2048x2048x2048/0.shard` (10,628,468 B),
  both pinned by size and MD5. Build and verify also check the shard's SHA-256
  (`88e88453...0e43e`).
- Output: one series, `malecns_v10_body_id_2048nm_u32`. Each sample is one
  z-section of 306 rows x 368 columns, x fastest, written as raw little-endian
  uint32 (450,432 B). 352 samples (brain z=46..169, VNC z=266..493),
  158,552,064 B in total.

## Why uint32

FlyEM stores the labels as `uint64`. The download page states for this exact
layer: "Voxels are stored as `uint64`, but the upper 32 bits are never used."
The 158,083 annotated bodies have ids from 10,001 to 1,338,931,584, so the
ids span the full 32-bit range. The recipe narrows the labels losslessly and
checks the claim rather than trusting it:

- the fast build decoder aborts if any LUT entry a block references is
  >= 2^32
- the independent verifier checks the upper word of every decoded voxel

Precedent for lossless narrowing: `ibl_bwm_pykilosort_spike_sample_index_u32`.
The hemibrain v1.2 family stays at uint64 because its ids reach about 7e9.

## Decode

The decoder is pure stdlib, adapted from
`janelia_hemibrain_v12_connectome_segmentation_1um_u64`:

1. The shard is `neuroglancer_uint64_sharded_v1` with the identity hash,
   `preshift_bits` 9, `minishard_bits` 1 and `shard_bits` 0. The shard index
   is 2 x [start,end) uint64 pairs. Each gzip'd minishard index holds 3n
   uint64 values: delta chunk ids, delta offsets (restarting at 0 in each
   minishard) and sizes. Minishard 0 lists 109 chunks and minishard 1 lists 4
   (the gz=8 layer).
2. Chunk ids are compressed Morton codes over the 6 x 5 x 9 grid of 64^3
   chunks (bit counts 3, 3, 4). Only 113 of the 270 chunks exist. Absent
   chunks are outside the tissue and decode as background 0.
3. Chunks are gzip'd `compressed_segmentation`: 8^3 blocks, uint64 LUT
   entries, bit-packed indices of 0/1/2/4/8/16/32 bits. Edge chunks are cut
   to 48 x 50 x 14.

`scripts/selftest.py` runs first in `build.sh`. It checks both decoders on
synthetic data: every encoded_bits width, labels up to 2^32-1, rejection of
labels >= 2^32, the real edge remainders, Morton codes over (6,5,9), and
synthetic shards with two minishards, absent chunks and wrong-minishard
entries.

## Sample rule

A z-section becomes a sample only if at least 5% of its 112,608 voxels are
labelled: `nonzero_voxels >= 5631` (integer comparison, `TISSUE_MIN_NONZERO`
in `scripts/malecns_seg.py`). This is the tissue-extent rule of the
same-regime MICrONS 2 um recipe
(`bossdb_microns_minnie65_static_segmentation_2um_u64`). The hemibrain and H01
segmentation recipes also use a tissue-extent rule, at 20%.
`verify.sh` applies the rule again independently. It fails if any emitted
plane is below the threshold or if any plane that meets it is missing.

Realized build:

- 352 samples: brain z=46..169 (124 planes) and VNC z=266..493 (228 planes).
- They hold 5,840,316 of the volume's 6,149,165 labelled voxels (95.0%).
  Every kept plane has at least 5,652 labelled voxels and at least 1,552
  distinct body ids.
- 174 planes are dropped, all listed in `filtered/<id>/ingest_stats.json`:
  - `dropped_all_background_z`: 12 planes (z=0..11), entirely background.
  - `dropped_below_tissue_threshold_z`: 162 planes. These are z=12..45 (the
    leading edge; z=12 has 11 labelled voxels, all of one body), z=170..265
    (around the cervical connective, which is under 1% tissue at
    z~202..240), and z=494..525 (the VNC tail).
- `per_slice` keeps the per-plane statistics and `kept` flags for all 526
  planes.

Background (the gate's fill warning remains):

- Kept planes average 85.3% background (median 91.6%, max 95.0%). 240 of the
  352 planes are at least 90% background.
- Brain planes average 72.3% background (minimum 56.1%). VNC planes average
  92.3% (range 90.2%..95.0%).
- The VNC is a narrow cord inside the full 368 x 306 section bounding box, so
  its sections are about 92% background at any tissue cutoff. This comes with
  the uncropped natural section and is not a decode artifact. The recipe keeps
  the full section rather than cropping per plane. A rule strict enough to
  clear the 80% fill level (e.g. 20%) would drop the VNC entirely, and the VNC
  is what this specimen adds over hemibrain.

## Reported statistics

`ingest_stats.json` records id statistics twice: `id_stats` for the emitted
planes and `id_stats_volume` for the whole volume. Each gives the max id, the
number of distinct ids, the labelled-voxel count and the fraction of labelled
voxels with ids above 65,535 and above 2^24. `per_slice` records the
background fraction of each plane. `verify.sh` recomputes both sets
independently. Build and verify fail if no emitted id exceeds 65,535, since
32 bits would then be hollow.

Realized id statistics:

| Statistic | Emitted planes (352) | Whole volume (526) |
|---|---|---|
| Max id | 1,571,857,248 (31 bits) | 1,571,857,248 |
| Min nonzero id | 10,001 | 10,001 |
| Distinct nonzero ids | 362,877 | 378,944 |
| Labelled voxels | 5,840,316 | 6,149,165 |
| Background fraction | 85.3% | 89.6% |
| Labelled voxels with id > 65,535 | 45.2% | 46.6% |
| Labelled voxels with id > 2^24 | 5.2% | 5.6% |
| Distinct ids > 65,535 | 86.1% | 86.7% |
| Distinct ids > 2^24 | 32.8% | 33.8% |
| High word | 0 for every voxel (both decoders) | 0 |

The ids are not confined to 16 bits, but they are not spread evenly over 32
bits either: most labelled voxels belong to low-id bodies.

## Files

- `download.sh`: curl, resumable, with size, MD5 and semantic checks on the
  shard index
- `build.sh`: runs `scripts/selftest.py`, then `scripts/malecns_seg.py build`
- `verify.sh`: runs `scripts/verify_malecns.py`, an independent per-voxel
  reference decoder that compares the output byte for byte
