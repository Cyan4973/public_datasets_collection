# Open-H-RF ULMShare: mouse-brain plane-wave IQ channel data (L22-14v), int16

Pre-beamformed baseband **IQ channel data** from contrast-enhanced
(microbubble) transcranial ultrasound localization microscopy of anesthetized
mice, recorded on a Verasonics Vantage 256 with an L22-14v linear array and
released as **ULMShare** by the Provost Ultrasound Lab (Polytechnique
Montréal). This recipe reads NVIDIA's zea-format (HDF5) conversion in the
Hugging Face dataset `nvidia/Open-H-RF`, subset `ulmshare`.

- **Primary series** `ulm_l22_14v_planewave_iq_i16`: 219 samples, each one
  complete frame = one HDF5 chunk of `tracks/track_0/data/raw_data`, shape
  `(11 transmits, n_ax, 128 receive elements, [I, Q])`, native little-endian
  int16. n_ax = 320 for 213 samples (1,802,240 bytes) and 256 for the 6
  samples of mouse_42 (1,441,792 bytes). 196,263,936 values,
  392,527,872 bytes.
- **Scope**: all 73 unsplit L22-14v acquisitions (41 mice) of the 99, three
  frames each at positions `n_frames*k//4`, k = 1, 2, 3 (frames are 1 ms
  apart; the kept frames are 40-100 s apart).
- **Download**: about 235 MB (≈19 MB HDF5 metadata blocks + ≈215 MB of chunks)
  out of 14.1 TB upstream, by HTTP range requests only.

## License and attribution

CC BY 4.0. The `ulmshare/README.md` at the pinned revision says:
"Creative Commons Attribution 4.0 International (CC BY 4.0). Retain
attribution and identify modifications when reusing the data." The top-level
card declares `license: cc-by-4.0` and readiness for commercial or
non-commercial use.

Cite the dataset: Rauby, B., Ghigo, N., Ramos-Palacios, G., Leconte, A., Lee,
S., Wu, A., Xing, P., Gulenko, O., Caron, L., Malescot, A., Martineau, É.,
Porée, J., Gasse, M., Rungta, R., Sadikot, A., Provost, J. (2026). *ULMShare:
A Large-Scale In Vivo Ultrasound Localization Microscopy Dataset for
Microvascular Imaging.* FRDR, doi:10.20383/103.01550; preprint
arXiv:2606.07851. zea conversion: NVIDIA Open-H-RF.

**Modifications**: the recipe extracts a subset (3 frames from each of 73 of
the 99 acquisitions) and decodes the HDF5 blosc chunks. The int16 values are
not changed.

## Source facts (pinned revision `4d1c88e8898a68f2d91e09c4b0259fc9638a72fc`)

- 103 HDF5 files. Probe per acquisition (read from `probe/name` in every file
  header during authoring): L22-14v 77, GEL818iD 15, L22-14vX 7. The four
  split acquisitions (`mouse_58_acquisition_1`, `mouse_59_acquisition_1..3`,
  `_partNof2`) have a different root layout and are excluded, which leaves the
  73 files in `acquisitions.tsv` (name, size, LFS sha256, n_frames, n_ax).
- L22-14v files: raw_data `(n_frames, 11, n_ax, 128, 2)` int16, n_frames
  160,000-400,000, chunk `(1, 11, n_ax, 128, 2)` = one frame,
  sampling = centre = demodulation frequency = 15.625 MHz, frame rate 1000 Hz.
  GEL818iD files are `(…, 9, 192, 168, 2)` at 5.2 MHz and are a different
  probe, so they are not mixed in. (The candidate card's probe slab of
  `mouse_40` was actually GEL818iD; its "2268 x 128" reading of one chunk was
  a misreading of 9×192×168.)
- HDF5: superblock v2, version-1 object headers, old-style symbol-table
  groups, chunk index in a version-1 B-tree, blosc filter 32001 with
  cd_values `(2, 2, 2, nbytes, 7, 2, 5)` = typesize 2, clevel 7, bit-shuffle,
  zstd. The repository's `h5lite.py` handles only v2 object headers, so
  `scripts/zea_h5.py` is a small reader scoped to exactly these structures.

## Pipeline

`download.sh` (curl only; Python only parses what curl wrote)
1. Fetches the ulmshare README and the `data/` tree listing at the pinned
   revision. It checks the license lines and confirms that every pinned
   file's size and LFS sha256 match.
2. Resolves HDF5 metadata in rounds. `scripts/zea_plan.py missing` prints the
   16 KiB blocks it still needs and curl fetches them, until every file
   resolves (about 17 rounds, about 16 blocks per file). The planner checks
   the superblock checksum and EOF, `probe/name == "L22-14v"`, the
   frequencies, shape, dtype, chunking and blosc parameters against the pins.
   It then descends the chunk B-tree to each planned frame and writes
   `plan.tsv` (file, frame, chunk address, stored size).
3. Fetches each chunk with one range request. Each must be a complete blosc1
   frame: version 2, flags 0x94, typesize 2, nbytes = 11·n_ax·128·4, and its
   blocks must tile the frame exactly. Multi-threaded blosc writes blocks in
   completion order, so the start table is not monotonic. Realized sizes and
   sha256 go to `downloads/<id>/chunk_sha256.tsv`.

`build.sh` runs `scripts/selftest.py` first: lookup3 vectors, bit-shuffle
round trips, a synthetic 0x94 blosc frame built with the zstd CLI, and a
hand-built two-level chunk B-tree. It then decodes each chunk: the zstd CLI
decompresses each block and a pure-Python bit-unshuffle (16 bit planes,
`bytes.join` lookup plus big-int OR) restores the values. The decoded
little-endian int16 array is written unchanged.

`verify.sh` re-resolves every chunk location from the cached metadata. It
checks 4,096 values per frame bit by bit, straight from the zstd-decompressed
bit planes, without using the bulk unshuffle. It also checks axial structure
(the same element one sample deeper differs less than an unrelated lag),
recomputes all statistics, content rules and index fields, and checks the
manifest totals.

## Content notes and caveats

- **I/Q quarter-period offset**: the card states that Verasonics BS100BW
  sampling captures I at t = kT and Q at t = kT + T/4, and that the
  conversion stored them as simultaneous. This is native to the release
  (zea#672 adds a correction, but these files were not reconverted). It is
  kept as stored.
- **Range**: the IQ conversion saturates at ±16384 (14-bit full scale).
  Across the 219 built frames, 0-7,542 values per frame (median 1,015;
  301,538 in total, 0.15%) sit at exactly ±16384. Each frame also has 0
  (103 frames), 1,408 (109) or 2,816 (7) values beyond ±16384, 173,184 in
  total, with realized extremes -32,589 and +32,610. All of them
  sit at **axial sample 0** of every receive line (1,408 = 11 transmits × 128
  elements), which looks like a conversion edge effect. Both are kept as
  stored and counted per sample in the index (`saturated_14bit`,
  `beyond_14bit`).
- **Missing channels**: the card notes that some acquisitions lack a subset
  of channels for roughly the first 400 transmits. The earliest kept frame is
  40,000 (440,000 transmits in). Any frame with a receive element that is
  all-zero in I and Q is excluded by a shared rule. No probe frame had one.
- **Homogeneity**: one system, one probe model, one IQ rate, one 11-angle
  plane-wave sequence, one tissue/process (transcranial mouse brain with
  microbubbles). The only variation is n_ax (320 vs 256 depth samples,
  mouse_42 only). Mice with several acquisitions contribute each acquisition.
  The release lists them as distinct recordings. This recipe has not checked
  whether they differ by day, imaging plane or injection.
- Animal data from healthy mice under institutional protocols. No PHI.
