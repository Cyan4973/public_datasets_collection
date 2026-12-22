# ETH RSL GrandTour — Hesai XT32 lidar per-point return intensity (uint8)

The per-point return intensity of the Hesai XT32 lidar (32 beams, 905 nm,
10 Hz mechanical spin) on the GrandTour ANYmal D legged robot. Values are
native 8-bit units (0-255), taken from the raw driver output
(`hesai_points`). There is one sample per 10 Hz sweep, with the values in the
driver's point order. The scope is the middle 512-sweep chunk of each of 16
evenly spaced field missions (2024-10-01 to 2024-12-09). The missions cover
alpine, urban, off-road and indoor scenes.

- Source: https://huggingface.co/datasets/leggedrobotics/grand_tour_dataset,
  pinned to revision `af6b6dd6f91696f8ec8c98134e195514834911b2`.
- License: data is under **CC BY-SA 4.0** (attribution to RSL, ETH Zurich;
  share-alike). The project website https://grand-tour.leggedrobotics.com/
  (re-read 2026-12-21) says: "All data is licensed under the Creative Commons
  Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)" and "All software
  is licensed under the MIT License". The HF card metadata says `license: mit`,
  but this recipe follows the website's data license. The accepted sibling
  `hf_grandtour_anymal_anydrive_joint_position_f32` makes the same choice.
- Scope: 51 missions exist at the pinned revision, and 48 of them carry
  `data/hesai_points.tar`. `missions.tsv` pins 16 of those 48 (tar size and
  Git-LFS sha256), at sorted indices `round(i*47/15)` (`discover.sh`). That
  gives 16 x 512 = 8,192 candidate sweeps before the exclusion rules. The
  realized counts are in `filtered/<id>/build_stats.json` and in the manifest.
- Realized (build 2026-12-21): 8,192 samples (0 excluded), 376,430,217 uint8
  values = 376,430,217 bytes, median 47,255 values per sweep, overall zero
  fraction 7.9% (per mission 1.6%-33%). Download was 542 MB of member ranges.

## Source layout (probed)

Each `hesai_points.tar` is an uncompressed pax tar of a zarr v2 group
`hesai_points/` with these arrays:

- `intensity`: `<f4` `[N, 69000]`, chunks `[512, 69000]`.
- `time`: `<f8` `[N, 69000]`, absolute epoch seconds per point, chunks
  `[256, 69000]`.
- `valid`: `<u4` `[N, 1]`, one chunk.
- `points` (`<f4` `[N, 69000, 3]`), `ring` (`<u2`), `sequence_id` and
  `timestamp`.

All arrays use blosc lz4 with shuffle=1 and fill 0. Each row is one sweep
zero-padded to 69,000 points. `.zattrs` says `"description": "10Hz - Hesai XT-32"`.

Probe findings on missions 2024-10-01-11-29-55 (intensity chunk 2) and
2024-11-02-21-12-51 (chunk 3):

- **Padding rule:** `valid[row]` is the sweep's point count. It equals the
  non-zero span of `time[row]` exactly: every timestamp inside it is non-zero
  and everything after it is zero, checked on 768 rows. Intensity beyond it
  is zero, and so is xyz, checked on one points block. The build trims to
  `valid[row]` and never strips zeros by value.
- **Zeros are real returns:** in sweep 1536 of 2024-11-02-21-12-51, all
  19,615 intensity-0 points of 37,066 have non-zero xyz at 1-13 m range. The
  driver drops no-return slots, so the point count per sweep varies:
  31k-49k were observed, against a nominal maximum of 64k.
- **Values:** every intensity is an exact integer 0..255. A chunk uses all 256
  values, and a single sweep has about 110-160 distinct values. The
  zero-intensity share depends on the scene: about 12% in the first probed
  mission and about 33% in the second, where it reached 53% in some sweeps.
- **Sweep span:** the time span within a sweep is about 0.0997 s (10 Hz).

## Pipeline

`download.sh` never downloads whole tars (35 GB for the 16 selected). It
works in steps:

1. Re-check the pinned revision: tar sizes and LFS sha256 through the HF
   `paths-info` API, and the HF README identity.
2. Walk each tar's headers with 64 KiB range GETs: about 35-45 requests and
   30 s per tar, 4 tars in parallel, resumable per mission. The walk handles
   pax `x`/`g`, GNU `L` and ustar headers, verifies checksums, and requires
   the end-of-archive block. It then asserts the `.zattrs` identity and the
   `.zarray` contracts and selects these members:
   - `intensity/<c>.0` with `c = nchunks // 2`;
   - the `time/<k>.0` chunks that cover rows `512c .. 512c+511`;
   - `valid/0.0`.
3. Range-fetch those 4 members per tar, about 25-35 MB per mission and
   ~0.5 GB in total, resumable per member. Every request goes through the HF
   resolve URL with `-L`, because the signed CDN redirect expires.
4. Validate everything: tar names and sizes, the contracts, a full blosc
   decode with exact block tiling, the per-sweep padding contract, and
   integral 0..255 intensities. Then write a sha256 ledger.

`build.sh` first runs a synthetic self-test that covers:

- LZ4;
- blosc split, non-split, stored, memcpy, leftover and out-of-order blocks;
- the tar parser;
- the f32->u8 narrowing;
- a full synthetic mission with each contract violation.

Then, for each mission, it decodes the chunk and checks each sweep. These
violations are fatal:

- `valid > 69000`;
- non-zero intensity or time beyond `valid`;
- a zero time inside the valid span;
- any value that is not one of the 256 float32 bit patterns of 0.0..255.0.

Each sweep is written as `<mission>_sweep<row:05d>.bin` (raw uint8).

A sweep is excluded (and logged) in any of these cases:

- fewer than 1,000 points;
- one value covering 80% or more of the points;
- fewer than 16 distinct values.

`verify.sh` re-derives each sweep through a separate path:

- The length comes from the time row (the first zero timestamp, with only
  zeros after it) and must equal `valid`.
- The intensity padding must be zero.
- The stored uint8 values, widened back to float32, must equal the source
  float32 values exactly.
- The same exclusion rules are re-applied, and the index must cover exactly
  the passing sweeps.
- Files must be byte-identical and match their sha256, and none may be
  constant or a byte-duplicate of another.
- The manifest counts and the floors must hold.

## Homogeneity and novelty

The series covers one sensor unit and model (the XT32 on the GrandTour sensor
box), one driver and one quantity in native units. Samples are whole sweeps,
and the missions differ only in environment. These sources are deliberately
excluded:

- motion-undistorted or DLIO-processed variants (`hesai_points_undistorted*`,
  `dlio_*`);
- the packet-level `hesai.tar`;
- the Livox MID-360 `livox_points`, because a MID-360 reflectivity family
  already exists.

The nearest local families are `boreas_velodyne_alpha_prime_intensity_u8`
(Velodyne VLS-128 on a car) and `zenodo_livox_mid360_driving_reflectivity_u8`
(solid-state, non-repetitive scan). The only other GrandTour recipe reads
`anymal_state_actuator.tar`, which is a different file and modality. I ran
Strict v2 (`zlsim.py gate`) on probe sweeps before writing this recipe; both
probes gave a verdict of **OK**, and neither Boreas nor Livox was among the
nearest neighbours:

| Probe | Nearest family | fdist | Production gap |
| --- | --- | --- | --- |
| Mission 1, 25 sweeps | Voyager ISS raw DN | 0.326 | -8.3% |
| Mission 2, 512 sweeps | IUE raw DN | 0.268 | -1.8% |
