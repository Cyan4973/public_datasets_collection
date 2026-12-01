# EMPIAR-13137 EMPAD 4D-STEM diffraction frames float32: development

## Outcome

Accepted `empiar_13137_empad_ptychography_diffraction_f32`. The recipe emits native little-endian IEEE-754 float32 convergent-beam electron diffraction frames from EMPIAR-13137, "Cryo electron ptychography of the Thermoplasma acidophilum 20S proteasome". They were recorded by a Thermo Fisher EMPAD hybrid pixel-array detector during a 300x300-position 4D-STEM raster.

This family differs from the existing local electron-diffraction families:
- `empiar_10318_microed_diffraction_frames_u16`: MicroED Bragg-spot frames, integer, 16-bit.
- `zenodo_astar_niti_sped_patterns_u8`: precession spot patterns from a screen camera, 8-bit.
- `empiar_10017_falcon_integrated_micrograph_f32`: real-space micrographs.

Here each frame is a background-subtracted float detector signal: a defocused-probe bright-field disk carrying a shadow image of the specimen, on a near-zero, partly negative noise floor. The novelty label is `new_content_same_modality`, because scan-point electron diffraction already exists locally at 8 and 16 bits. This is the first such family at 32 bits and the first from a pixel-array detector or ptychography.

## Source and rights

- Entry: EMPIAR-13137, DOI 10.6019/EMPIAR-13137, released 2025-12-22, 1.8 TB.
- Imageset used: `data/session1`, "32 BIT FLOAT", EMPAD G1 `.raw`.
- Files: `session1/241028_ptycho/<scan>/scan_x300_y300.raw`. Each file holds 90,000 frames of 66,560 bytes, 5,990,400,000 bytes in total, verified by HEAD for all 18 scans.
- Bytes kept: 36 pinned HTTP byte ranges of 19,968,000 bytes each, one whole 300-frame raster row per range (718,848,000 bytes). The download directory totals 719,041,327 bytes.
- Integrity: EMPIAR publishes no checksums. Integrity rests on:
  - the exact remote size of each raw file;
  - 18 acquisition XMLs pinned by SHA-256;
  - a pinned SHA-256 for the first frame of each range;
  - a per-frame trailer `90000, 300, 300, frame_index` that proves alignment for all 10,800 frames.
- License: CC0-1.0, the archive-wide EMPIAR grant. The FAQ states "All data in EMPIAR is freely and publicly available to the global community under the CC0 license". `download.sh` fails if that sentence disappears. Five accepted EMPIAR recipes use the same basis.

## Shape and conversion

- Natural record: one detector frame, i.e. the 128x128 diffraction pattern at one probe position.
- Source layout: each source frame is 130 rows x 128 columns of LE float32.
  - Rows 0-127 are the background-subtracted detector frame. They are copied byte for byte, with no rounding and no byte swap.
  - Rows 128-129 are per-frame metadata (an integer count block, header words, uint32-sized counters and the raster-index trailer). They are dropped.
- Scan selection: the 18 `NN_320kx_S11G5_2700mm_300x300_uf1000nm_3.69mrad` scans of 2024-10-28. The two 450kx gun-lens-6 scans of the same day are excluded because they are a different dose regime.
- Row selection: for the k-th scan, raster rows y1 = 20 + 7k and y1 + 150, giving 36 staggered specimen lines.
- Shared settings, checked in all XMLs: EMPAD software 1.2.2, one background reference, exposure 1, 300 kV, spot 11.

## Accepted output

- Series: `empad_cbed_frame_f32` (primary, native_numeric, float32 LE, ieee754)
- Samples: 10,800 (18 scans x 2 rows x 300 frames)
- Values per sample: 16,384 (shape [128, 128])
- Primary values: 176,947,200
- Primary bytes: 707,788,800
- Per-frame statistics (min / median / max across frames):

| Statistic | Min | Median | Max |
|---|---|---|---|
| Mean | 129.9 | 148.3 | 157.0 |
| Std | 289.7 | 324.4 | 345.1 |
| Frame max | 1,979.8 | 2,610.2 | 4,069.3 |
| Frame min | -35.0 | -15.6 | -11.6 |
| Distinct values | 15,529 | 15,631 | 15,741 |

- Global range: -35.03 to 4,069.31

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` myself. It passed: "verify ok: 10800 samples, 707788800 bytes, 36 ranges, 18 scans". It re-decodes every source frame with struct, byte-compares every sample, rebuilds the index and checks the manifest totals.
- **Build:** `build.sh` makes no network calls.
- **Bytes (struct, 10 samples):**
  - The bright-field disk covers about 24% of pixels above 100 and p99 is about 1,450. The dark field has p50 about 1.7 and about 35% negative values.
  - There are 0-1 integral values per frame.
  - The mantissa shows a cancellation lattice from background subtraction: 2^-21 for |v| < 8, 2^-18 for 8-64, full precision above. These are not widened integer codes, and the exponent byte varies.
- **Near-duplicates:** none. Adjacent frames differ by relative L2 of about 0.78, the same as frames from other scans, with dark-field correlation about 0.05. Each frame is an independent shot-noise realization.
- **Homogeneity:** the XML camera-length readbacks disagree (0.682 / 2.68 / 0.86 m). I measured the disk in the bytes: radius 15-22 px and centre about (62, 65) in all 18 scans, with per-scan mean and std in the same narrow band. The geometry is one regime, and the readbacks are stale.
- **Rights:** I read the CC0 sentence in the fetched FAQ myself. No credentials appear in any script. Depositor contacts in the entry JSON are never emitted.
- **Novelty:**
  - URL matches are only other EMPIAR entries, which are different files and modalities.
  - Term searches (empad, ptychography, 4d-stem, cbed, 13137) have no hits in the registry or downstream.
  - The type, instrument and archive keys have 0 members.
  - zlsim breadth is OK: nearest family is `opensky_longitude` at 0.073, with loss 0.097.
