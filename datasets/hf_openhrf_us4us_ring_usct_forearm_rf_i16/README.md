# Open-H-RF us4us: in-vivo forearm ring-array USCT raw RF channel data, int16

Raw, pre-beamformed **through-transmission RF channel data** from ultrasound
computed tomography (USCT) of the left and right forearms of 8 healthy adult
volunteers. It was recorded with a us4us Ltd. **us4R** research system and a
**Draminski 1024-element ring probe** (130 mm radius, 2 MHz centre frequency,
8.125 MHz sampling). The recipe reads NVIDIA's zea-format (HDF5) conversion
in the Hugging Face dataset `nvidia/Open-H-RF`, subset `us4us`.

- **Primary series** `us4us_ring_usct_forearm_rf_i16`: 816 samples. Each is
  one **single-element transmit event**: ring element `tx` fires one 1-period
  2 MHz pulse, and the 512 elements on the opposite side record 470 time
  samples. The sample is `raw_data[slice, tx, :, :, 0]`, shape
  `(470 time samples, 512 receive-aperture elements)`, in native
  little-endian int16 (240,640 values, 481,280 bytes). Totals:
  196,362,240 values, 392,724,480 bytes. Realized build: 816 samples,
  0 events excluded, all 16 files contributing.
- **Scope**: all 16 forearm files (s1..s8 × l/r). From each, slices 1, 4
  and 7 (27 mm apart in depth), and for each slice one whole HDF5 chunk of 17
  consecutive transmit events, at a ring position that changes per file and
  slice. 48 chunks = 816 events, out of 16 × 10 × 1024 = 163,840 in the
  release.
- **Download**: about 152 MB (≈2.1 MB HDF5 metadata blocks + 149,963,335
  bytes of chunks) out of 30.5 GB upstream, by HTTP range requests only.

## Why a transmit event is the sample

One slice of one file holds 1,024 transmit events (493 MB decoded), so whole
slices would give two samples under the 1 GB cap. The transmit event is the
elementary firing record of the acquisition, like a seismic shot gather. The
card describes the scheme as "1024 transmit-receive events", and the
reconstruction pipeline (`pipeline.yaml`) treats each event as one row of
the sinogram. Each fetched HDF5 chunk is exactly 17 whole events
(chunk shape `(1, 17, 470, 512, 1)`). Events are neither cut nor
concatenated.

## License and attribution

CC BY 4.0. The `us4us/README.md` at the pinned revision declares
`license: cc-by-4.0` and says: "Creative Commons Attribution 4.0
International (CC BY 4.0). Retain attribution and identify modifications when
reusing the data." The top-level Open-H-RF card declares `license: cc-by-4.0`
and readiness for commercial or non-commercial use.

Cite: Klimonda, Z. (PI), Jarosik, P., Rozbicki, J., Karwat, P.,
Lewandowski, M., us4us Ltd. (2026). *us4us Ring-Array USCT (forearm, breast
phantom, water).* zea conversion in NVIDIA Open-H-RF (`nvidia/Open-H-RF`,
subset `us4us`, revision `385b5b783dbbbff87dcc12c7af7a025ae39b5cd1`).

**Modifications**: the recipe extracts a subset (51 of the 10,240 transmit
events of each forearm file) and decodes the HDF5 blosc chunks. The int16
values are not changed.

## Source facts (pinned revision `385b5b783dbbbff87dcc12c7af7a025ae39b5cd1`)

- 18 HDF5 files: 16 forearm files (10 slices each, 1.89-1.93 GB),
  `yezitronix-b-rg-1.2.hdf5` (breast phantom, 11 slices, excluded: different
  medium) and `reference_water.hdf5` (one water slice, excluded). The 16 used
  files are pinned in `files.tsv` (name, size, LFS sha256).
- `tracks/track_0/data/raw_data`: shape `(10, 1024, 470, 512, 1)`, signed
  little-endian int16, chunk `(1, 17, 470, 512, 1)`, blosc filter 32001 with
  cd_values `(2, 2, 2, 8181760, 7, 2, 5)` (typesize 2, clevel 7, bit-shuffle,
  zstd). 1024 = 60 × 17 + 4, so chunk 60 is partial and never used.
  `probe/name = "usct"`, scan sampling 8.125 MHz, centre 2 MHz. All of this
  was confirmed on all 16 files during authoring by resolving the metadata,
  8 aligned 16 KiB blocks per file (128 blocks, 2.1 MB in total).
- HDF5 layout: superblock v2, version-1 object headers for every object read,
  old-style symbol-table groups, version-1 chunk B-tree. The reader
  `scripts/zea_h5.py` is copied from the accepted
  `datasets/hf_openhrf_ulmshare_mouse_brain_iq_i16` recipe with unchanged
  logic. (`metadata/annotations` has a v2 object header, but it is never read.)
- The receive aperture follows the card: "for the 0th transmission, the 0th
  probe element transmitted, and the receiving aperture consisted of probe
  elements 256–767". In general it is the opposite half of the ring,
  `A(tx) = {(tx + 256 + m) mod 1024 : m = 0..511}`. **Column order**: column
  `j` of `raw_data[slice, tx, :, :, 0]` holds element `sorted(A(tx))[j]`,
  i.e. the aperture's elements in ascending absolute element number. For
  `tx <= 256` or `tx >= 768` this is `(tx + 256 + j) mod 1024`. For
  `257 <= tx <= 767` the aperture wraps past element 1023: columns
  `0..tx-257` hold elements `0..tx-257` and columns `tx-256..511` hold
  elements `tx+256..1023`, with a seam at column `tx-256`. This is the native
  source order and the recipe does not reorder columns. The index records
  `rx_column0_element = min(A(tx))` (0 for wrapped apertures, else
  `(tx + 256) mod 1024`) and `rx_seam_column` (`tx - 256` for
  `257 <= tx <= 767`, else null). 372 of the 816 events have a wrapped
  aperture.
- The mapping is checked on every event (`common.check_columns`, called by
  build and verify): every column that holds a README-damaged element must
  peak below |x| = 100, and the median column peak must be at least 1000.
  Realized: all 4,572 damaged-receiver columns peak at max |x| <= 56 and are
  the quietest columns of their event, while no healthy column peaks below 132
  and the smallest median column peak is 5,680. The naive rule
  `(tx + 256 + j) mod 1024` puts the damaged columns in the wrong place in 297
  of the wrapped events and fails this check.

## Pipeline

`download.sh` (curl only; Python only parses what curl wrote)
1. Fetches the us4us README and the `data/` tree listing. It checks the
   license and acquisition lines and the damaged-element list, and confirms
   the 16 pinned sizes and LFS sha256 values and the 18-file listing.
2. Resolves HDF5 metadata in rounds. `scripts/us4us_plan.py missing` prints
   the 16 KiB blocks still needed and curl fetches them (9 rounds in the dry
   run). The planner checks the superblock checksum and EOF, `probe/name`,
   `metadata/subject/type == "human"` and `subject/id ==` file stem (checked,
   never copied), frequencies, shape, dtype, chunking and blosc parameters.
   It then descends the chunk B-tree and writes `plan.tsv`.
3. Fetches each chunk with one range request. Each must be a complete blosc1
   frame (version 2, flags 0x94, typesize 2, nbytes 8,181,760) whose blocks
   tile the frame exactly. Realized sizes and sha256 go to
   `downloads/<id>/chunk_sha256.tsv`.

**Chunk plan**: slices `(1, 4, 7)`. For slice position k of the file at
position i of `files.tsv`, the chunk is `ALLOWED[(3i + 17k) mod 51]`. ALLOWED
is the full chunks 0-59 minus the 9 chunks that contain a damaged
transmitter (chunks 21, 22, 24, 26, 27, 43, 44, 45, 46). The 48 chunks sit at
48 distinct ring positions.

`build.sh` runs `scripts/selftest.py` first. It covers lookup3 vectors,
bit-shuffle round trips, a synthetic blosc frame, a hand-built chunk B-tree,
and a **full-size synthetic us4us chunk**: 17 × 470 × 512 int16, 16 blosc
blocks of 524,288 bytes written out of order, which decodes to exactly
8,181,760 bytes and splits back into its 17 events. It also tests the content
rules, the plan rule and the receive column rule `E(tx, j)` at
tx = 0, 256, 257, 500, 767, 768 and 1019. The build then decodes each chunk (zstd CLI +
pure-Python bit-unshuffle) and writes every event unchanged.

`verify.sh` re-resolves every chunk location from the cached metadata. For
8,192 positions per chunk it rebuilds the value bit by bit from the
zstd-decompressed bit planes and compares it with the event sample, without
using the bulk unshuffle. It also checks temporal structure (the same
receiver one time sample later must be closer than an unrelated offset),
re-runs the damaged-receiver column check of the column mapping,
recomputes all statistics, content rules and index fields, checks the index
order and the manifest totals, and requires all 16 files to contribute.

## Content rules (scripts/common.py, identical in build and verify)

- **Excluded, logged**: an event with max |x| < 1000, i.e. no transmitted
  pulse. Authoring probe: transmit events 367 and 368 of `s1_l` slice 1 (both
  listed as damaged) have max |x| = 44 and 21-22 distinct values, while real
  events reach 18,000-27,000. The plan already avoids every documented damaged
  transmitter, so this rule only catches undocumented ones.
- **Fatal on a kept event** (regime guards; a file in a different gain or
  lattice regime is to be dropped, not mixed): any value not a multiple of 4;
  fewer than 1,000 distinct values; a modal value above 30%; zero share
  outside [0.03, 0.25]; median |x| outside [4, 64]; 99th-percentile |x|
  outside [1000, 16000]; a constant or duplicate event.

## Content notes and caveats

- **Value regime** (4 probed chunks from s1_l, s5_r and s8_l, 68 events): a
  low noise floor (median |x| = 12 counts, ~10% exact zeros) with strong,
  sparse through-transmission arrival bursts. 99th percentile |x| is
  3,500-5,800, 99.9th 10,600-12,900, extremes about ±30,000. Every value is a
  multiple of 4, consistent with a 14-bit ADC scaled into int16; the recipe
  does not otherwise interpret the gain. Per-event order-0 entropy is about
  6.1-6.3 bits, and zlib reaches about 2.2×.
- **Damaged elements**: the card lists elements 367, 368, 390, 409, 457, 470,
  739, 764, 775, 776 and 792 as damaged. As **receivers**, their columns are
  kept in place as native values wherever they fall inside an aperture. They
  read as near-noise (max |x| <= 56 over all 4,572 such columns). As **transmitters**, their
  events are kept out of the plan.
- **Homogeneity**: one system, one probe, one 1024-event single-element
  transmit scheme, one 470-sample receive window at 8.125 MHz, one medium (a
  forearm in water). Subjects, arms, slices and ring positions vary. The probe
  statistics match across subjects (see above), and the regime guards enforce
  this on every event.
- **Strict v2 pre-check** (authoring): `tools/autocollect/zlsim.py gate` ran
  on the 51 events of three probe chunks (s1_l slice 1, s5_r slice 7, s8_l
  slice 4). Verdict STRONG: nearest family `rousettus_vocalization_pcm_i16`
  at fdist 0.80, then DWWSSN seismometer counts (0.81) and the local Chandra
  ACIS event PHAs (0.82). No clones, top op `zl.sparse_num`, production gap
  −1.1%. The accepted sibling `hf_openhrf_ulmshare_mouse_brain_iq_i16`
  (pulse-echo plane-wave baseband IQ of mouse brain) was not among the
  nearest neighbours.
- Human-subject data: healthy adult volunteers who took part voluntarily (per
  the card). Only acoustic voltage samples are emitted. No subject metadata
  strings are copied.
