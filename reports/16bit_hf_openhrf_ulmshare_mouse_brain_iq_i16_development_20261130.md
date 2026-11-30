# Open-H-RF ULMShare L22-14v plane-wave IQ channel data int16 development

## Outcome

Accepted `hf_openhrf_ulmshare_mouse_brain_iq_i16`: pre-beamformed baseband IQ
channel data from contrast-enhanced (microbubble) transcranial ultrasound
localization microscopy of anesthetized mice. The data was recorded on a
Verasonics Vantage 256 with an L22-14v linear array. It was released as
ULMShare by the Provost Ultrasound Lab (Polytechnique Montréal) and is read
from NVIDIA's zea HDF5 conversion in Hugging Face `nvidia/Open-H-RF`, subset
`ulmshare`.

This is the corpus's first ultrasound channel-data family at any width. The
existing ultrasound families (`zenodo_hc18_fetal_head_ultrasound_u8`,
`tcia_remind_intraop_brain_ultrasound_u8`, `zenodo_rat_fus_image_sequence_f32`)
are all reconstructed images. The radio `rf_iq_baseband` families are a
different physical modality. Measured breadth: OK. The nearest family is
`aind_bci_2p_scanimage_trials_i16`, at feature distance 0.0506 with 1.76%
compression loss.

## Source and rights

- Source: `https://huggingface.co/datasets/nvidia/Open-H-RF`, revision
  `4d1c88e8898a68f2d91e09c4b0259fc9638a72fc`, `ulmshare/data/*.hdf5`
  (103 files, 99 acquisitions, 61 mice, 20.74 TB).
- 73 files pinned by name, size and LFS sha256 in `acquisitions.tsv`
  (14.12 TB). Access is by HTTP range requests only.
- License: CC BY 4.0. The pinned ulmshare card says `license: cc-by-4.0`
  and "Creative Commons Attribution 4.0 International (CC BY 4.0). Retain
  attribution and identify modifications when reusing the data."
  `download.sh` re-checks these lines on every run. The upstream FRDR
  deposit (doi:10.20383/103.01550) is CC BY 4.0 per its DataCite rights
  record (SPDX `cc-by-4.0`).
- Citation: Rauby et al. (2026), ULMShare, FRDR doi:10.20383/103.01550,
  arXiv:2606.07851. zea conversion by NVIDIA Open-H-RF.
- The manifest and README state the modification (subset extraction and
  blosc decode only).
- Data comes from healthy mice under institutional animal-use protocols. No
  human subjects, no PHI.

## Shape and conversion

- Natural record: one frame = one HDF5 chunk of
  `tracks/track_0/data/raw_data`, shape `(11 transmits, n_ax, 128 elements,
  [I, Q])`.
- Frames are 1 ms apart. Three frames per acquisition are kept, at
  `n_frames*k//4` for k = 1, 2, 3. The earliest kept frame is 40,000, far
  past the card's ~400-transmit missing-channel start-up window.
- `scripts/zea_plan.py` resolves HDF5 metadata in rounds of 16 KiB range
  blocks: superblock v2 checksum and EOF, v1 object headers, symbol-table
  groups, and the chunk v1 B-tree. Per file it checks:
  - `probe/name == "L22-14v"`
  - fs = fc = fdemod = 15.625 MHz
  - shape and chunking
  - little-endian signed int16 dtype
  - blosc filter 32001 with cd_values `(2,2,2,nbytes,7,2,5)`
  - filter mask 0 for each planned chunk
- Each chunk is a blosc1 frame (flags 0x94: zstd, no split, bitshuffle,
  typesize 2). Each block is decompressed with the zstd CLI and
  bit-unshuffled in pure Python. The decoded int16 array is written
  unchanged in C order.
- Excluded:
  - GEL818iD (15) and L22-14vX (7) acquisitions: different probes.
  - The four `_partNof2` split acquisitions (mouse_58 acq 1, mouse_59
    acq 1-3): different root layout, and the card marks them as air-puff
    sessions.
- Native caveats, kept as stored and documented:
  - I and Q are a quarter carrier period apart but stored as simultaneous
    (card Known Issues).
  - Values saturate at ±16384 (14-bit full scale).
  - A per-line offset at axial sample 0 produces the only values beyond
    ±16384.

## Accepted output

- Planned frames: 219; excluded by the dead-element rule: 0
- Primary samples: 219 (213 × [11, 320, 128, 2] = 901,120 values;
  6 mouse_42 × [11, 256, 128, 2] = 720,896 values)
- Acquisitions: 73; mice: 41
- Primary values: 196,263,936
- Primary bytes: 392,527,872
- Minimum / median / maximum sample: 720,896 / 901,120 / 901,120 values
- Global range: -32,589 .. +32,610
- Values at exactly ±16384: 301,538 (0 to 7,542 per frame, median 1,015)
- Values beyond ±16384: 173,184, all at axial sample 0 (0 / 1,408 / 2,816
  per frame in 103 / 109 / 7 frames)
- Zeros: 1,539,575 (1,127 to 30,589 per frame); largest modal share 3.4%
- Distinct values per frame: 10,101 to 30,806
- Download: 258,214,151 bytes, of which 238,647,303 are chunk bytes
- Aggregate decoded SHA-256 (samples concatenated in index order):
  `24a3c8493e51805fd4bcb09c25900ed5250d6b292b58a9782afd50bf986466f5`

## Judge checks

- `gate.py` PASS with no warnings.
- Re-ran `verify.sh`: VERIFY OK, samples=219, excluded=0,
  bytes=392,527,872.
- `build.sh` and `verify.sh` touch only `.data/`. The only subprocess is
  zstd, and the scripts contain no network code or credentials.
- Independent decode: my own blosc header parse, the zstd CLI and a naive
  per-bit unshuffle reproduce `mouse_26_acquisition_1_f080000` and
  `mouse_42_acquisition_1_f075000` byte for byte.
- Byte statistics on 8 frames, which fit IQ channel data:
  - RMS falls with depth (about 10k near field to about 300 deep)
  - axial lag-1 correlation 0.49-0.81
  - neighbouring-element correlation 0.18-0.37
  - I vs Q correlation about 0
- In 35 frames, every value beyond ±16384 was at axial sample 0, matching
  the index counts. Saturation is confined to the near field and zeros grow
  with depth.
- Redundancy between frames: correlations within an acquisition range from
  -0.67 to 0.9, and xz on three concatenated frames is 0.999 of the separate
  sizes. No near-duplicates.
- Scope: the tree listing has 103 HDF5 files. The 30 unpinned files are
  mice 39-41 and 43-57 (22 files, consistent with 15 GEL818iD + 7 L22-14vX)
  plus the 8 split parts of mice 58/59, which fits L22-14v 77 = 73 + 4.
- License: read the pinned card lines locally and confirmed the upstream
  FRDR DataCite rights are CC BY 4.0.
- Novelty: `novelty.py` `--url`, `--terms`, `--type`/`--instrument`/
  `--archive` (0/0/0) and `--vocabulary` show no ultrasound channel-data
  family locally or downstream.
- Minor doc nit, not blocking: the README's "about 235 MB" download estimate
  is below the realized 258 MB.
