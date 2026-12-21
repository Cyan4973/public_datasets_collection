# EMPIAR-11113 Raw Timepix3 Event Streams: Per-Hit Coarse ToA Codes UInt16

Per-hit coarse time-of-arrival (ToA) codes taken from the raw, unprocessed
Timepix3 `.tpx3` event files of
[EMPIAR-11113](https://www.ebi.ac.uk/empiar/EMPIAR-11113/), "Integration of an
event-driven Timepix3 hybrid pixel detector into a cryo-EM workflow". Each
sample is the 14-bit ToA field of every pixel-hit packet in the **leading
8 MiB of one acquisition file**, cut at the last complete TPX3 chunk, kept in
the detector's native readout order and stored as raw little-endian uint16.

- Series: `timepix3_hit_toa_u16` (primary, `native_numeric`, uint16 LE, values 0..16,383)
- Samples: 96, three files from each of the 32 grid-square groups. 94 samples
  hold 1,047,384 hits (936 full chunks of 1,119 packets); two
  (`frame_5-A_349`, `frame_56-A_1919`) contain one short chunk and hold
  1,047,393 and 1,047,388 hits. Realized total: 100,548,877 values,
  201,097,754 bytes. All 96 samples use all 16,384 codes; zero successive
  deltas are 2.61-2.82 %; no packet other than 0xB occurred in any range.
- Download: 96 x 8 MiB = 805,306,368 bytes of HTTP byte ranges, plus about
  0.8 MB of metadata. The 96 full files are about 75 GB and the whole entry is
  2.7 TB.

## Licence

CC0-1.0. The EMPIAR FAQ (<https://www.ebi.ac.uk/empiar/faq>) says: "All data
in EMPIAR is freely and publicly available to the global community under the
CC0 license". `download.sh` fetches the FAQ and fails if that sentence
disappears. This is the same check used by the accepted `empiar_10017_*` and
`empiar_13527_*` recipes. Citing DOI 10.6019/EMPIAR-11113 is good practice.

## Source and selection

EMPIAR-11113 was released on 2023-01-30. Its imageset "Raw, unprocessed
Timepix3 data." sits in `data/timepix3` (format TPX3, 512x512, 1.2 A pixels).
The API describes it as "Recorded 1.5 s at a flux of 29 e/A^2/s". The
autoindex lists 2,975 files named
`frame_<square>-A_<acq>_<hh>_<mm>_<ss>_000000.tpx3`, each 718-840 MB. They fall
into 32 grid-square groups (3, 5, 6, 9-18, 52-57, 59-65, 67-72) of 27-202
files each, and `<acq>` is a running acquisition number (4..2967). The second
imageset, `data/mrc` (processed float32 MRCS), is not used.

The selection is deterministic (`discover.sh`, `scripts/tpx3_toa.py select`).
Within each group, files are sorted by `<acq>`, and positions
floor((2k+1)n/6) for k = 0, 1, 2 are taken. That gives 96 files spread over
every grid square and over the whole session. `scripts/tpx3_files.tsv` pins
the name, full size and ETag of each file. `download.sh` re-applies the rule
to the live listing and fails if it no longer reproduces the pins.

### Why a leading byte range

One natural record, a single 1.5 s acquisition file, is about 780 MB. Even
three whole files would be 2.4 GB to download and 600 MB of primary output.
Each sample is therefore a bounded leading range of one acquisition: bytes
0-8,388,607, ending at a whole chunk. This follows the bounded-prefix
precedent of `bam_read_mapq_u8`. The range is not sharded and not
concatenated: one source file gives exactly one sample, and the
`natural_record_kind` is `timepix3_acquisition_file_leading_byte_range_whole_chunks`.
Taking more files was preferred over longer ranges of fewer files, so the
family covers 96 exposures across all 32 grid squares.

## TPX3 layout and decode

A `.tpx3` file, as written by the SPIDR readout and parsed by tpx3HitParser
(doi:10.5281/zenodo.3641237), is a sequence of chunks. Each chunk has:

```
bytes 0-3  b'TPX3'
byte  4    chip index (0..3 on this quad)
byte  5    mode
bytes 6-7  payload size in bytes, little-endian u16
payload    size/8 little-endian 64-bit packets
```

The fields of a pixel-hit packet (`p >> 60 == 0xB`) are:

| bits  | field |
|-------|-------|
| 60-63 | type 0xB |
| 44-59 | pixel address (dcol / spix / pix) |
| 30-43 | **ToA**, 14-bit coarse time of arrival, 25 ns ticks |
| 20-29 | ToT, time over threshold |
| 16-19 | FToA, fine ToA (negative 1.5625 ns steps) |
| 0-15  | spidr_time |

Emitted value: `(p >> 30) & 0x3FFF` for every 0xB packet, in stream order.
Packets of other types (TDC 0x6, global time 0x4, control 0x7, or 0xA in other
modes) are dropped and counted in the index. Values are not sorted, not
unwrapped, and not split by chip. The chip interleaving is kept as stored.

Probe evidence comes from 2 MiB head ranges of `frame_3-A_4`, `frame_13-A_591`
and `frame_72-A_2967`. Each held 234 chunks, all with a payload of 8,952 bytes
(1,119 packets) and mode 0. Chips 0-3 owned 57-60 chunks each, interleaved.
All 261,846 packets were 0xB. ToA covered 0..16,383 with 16,285-16,295
distinct codes, 2.7 % of successive deltas were zero, and the longest equal
run was 4-5. Compression on the probe streams was zlib 1.17 and lzma 1.80. The
card's 1 MiB probe at offset 400 MB found the same packet mix.

## Validation

The following checks are shared by `download.sh`, `build.sh` and `verify.sh`.
Any failure is fatal:

- every chunk starts with `TPX3`, has a chip index of 0..3, and a payload size
  that is non-zero and a multiple of 8
- the dropped trailing partial chunk is shorter than one chunk
- there are at least 200 complete chunks, and each chip owns at least 10 % of
  them
- 0xB packets are at least 90 % of all packets, with at least 500,000 hits
- the ToA set has at least 4,096 distinct codes and max-min of at least 16,000
- at most 50 % of successive deltas are zero, and no run of equal codes is
  longer than 4,096
- each range is exactly 8,388,608 bytes, its Content-Range total equals the
  pinned size, and its ETag equals the pin (download only)
- no two samples have the same payload

`verify.sh` also re-decodes every range with an independent decoder that
slices bits 30-43 from the two 32-bit halves of each packet. It byte-compares
both decodes with the stored sample, recomputes the statistics with `struct`,
rebuilds every index row, and checks the sample directory and the manifest
totals. The parser self-test (`scripts/tpx3_toa.py selftest`) round-trips a
synthetic stream that has mixed packet types, extreme field values, a partial
trailing chunk and corrupted headers.

## Novelty and risks

- `novelty.py --terms timepix tpx3 11113 medipix` finds no recipe, registry
  entry or downstream family. The existing EMPIAR families cover EMPAD
  ptychography (f32), Falcon micrographs and movies (f32/u8), MicroED frames
  (u16), SBF-SEM slices, RELION angles (f64) and the Falcon 4i EER event
  address (u32). EER stores an event *position*, not a time.
- The ToA marginal is near-uniform over 0..16,383. The structure lies in local
  near-repeats within electron clusters and in the wrapping sawtooth. Strict v2
  may still find a near-uniform 16-bit neighbour.
- ToA alone is a wrapping counter: absolute time needs spidr_time and FToA.
  It is emitted as the native 14-bit packet field.

## Files

- `discover.sh`: how the pins were resolved (listing, selection, one-byte
  range GETs).
- `scripts/tpx3_files.tsv`: the 96 pinned files (name, size, ETag).
- `scripts/tpx3_toa.py`: selection, TPX3 decoders, validation, build, verify
  and self-test (pure standard library).
- `download.sh`, `build.sh`, `verify.sh`: the script contract. All honour
  `DATA_DIR` and log to `$DATA_DIR/logs/empiar_11113_timepix3_raw_hit_toa_codes_u16/`.
