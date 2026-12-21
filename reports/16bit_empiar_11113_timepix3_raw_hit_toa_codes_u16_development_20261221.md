# EMPIAR-11113 Timepix3 per-hit coarse ToA uint16 development

## Outcome

Accepted `empiar_11113_timepix3_raw_hit_toa_codes_u16`. It is the first hybrid-pixel (Timepix3) event-detector stream in the corpus: the native 14-bit coarse time-of-arrival (ToA) counter of every electron pixel hit, taken from the raw, unprocessed `.tpx3` SPIDR readout files of EMPIAR-11113, "Integration of an event-driven Timepix3 hybrid pixel detector into a cryo-EM workflow".

It differs from the other EMPIAR families:
- `empiar_13527_falcon4i_eer_electron_event_index_u32` stores event *positions*.
- `empiar_10318_microed_diffraction_frames_u16` stores dense frames.
- The remaining EMPIAR families are float micrographs, frames and angles.

Per-event time families elsewhere in the corpus (event-camera timestamps, photon time tags) sit only at 32 and 64 bits and are absolute timestamps, not a wrapping on-chip TDC code. Novelty kind: new source.

## Source and rights

- Source: EMPIAR-11113 (released 2023-01-30, 2.7 TB), imageset "Raw, unprocessed Timepix3 data.", `data/timepix3`, format TPX3, 512x512. The listing holds 2,975 files of 718-840 MB in 32 grid-square groups.
- Access: anonymous HTTPS byte ranges from `ftp.ebi.ac.uk/empiar/world_availability/11113/data/timepix3/`. Each of the 96 files is pinned by name, full size (Content-Range total) and ETag in `scripts/tpx3_files.tsv`.
- License: CC0 1.0. The EMPIAR FAQ states "All data in EMPIAR is freely and publicly available to the global community under the CC0 license". `download.sh` fetches the FAQ and fails if that sentence disappears, as the accepted EMPIAR recipes do.

## Shape and conversion

A natural record is one 1.5 s acquisition file. Each sample is the leading 8,388,608 bytes of one file, cut at the last complete TPX3 chunk, giving exactly one sample per file. Whole files would be about 195 MB of ToA each (75 GB for the 96 files), so bounded leading ranges keep the family under the cap while spanning all 32 grid squares. This follows the `bam_read_mapq_u8` bounded-prefix precedent.

Selection is deterministic: within each group, files are sorted by acquisition number and positions floor((2k+1)n/6), k = 0..2, are taken.

Decoding:
- Each chunk is an 8-byte header: `TPX3`, chip, mode, LE u16 size.
- The payload is read as LE u64 packets.
- For every packet with `p>>60 == 0xB`, the recipe emits `(p>>30)&0x3FFF` as LE uint16, in native readout order.
- Nothing is sorted, unwrapped, remapped or split by chip. Chips appear as whole 1,119-hit chunks on one shared clock.
- ToT, FToA, pixel address and spidr_time are not emitted.
- No non-0xB packet occurred in any range.

## Accepted output

- Primary series: `timepix3_hit_toa_u16` (native_numeric, uint16 LE, values 0..16,383)
- Samples: 96 (3 from each of the 32 grid-square groups)
- Primary values: 100,548,877
- Primary bytes: 201,097,754
- Per sample: 94 samples hold 1,047,384 hits (936 chunks of 1,119 packets); frame_5-A_349 holds 1,047,393 and frame_56-A_1919 holds 1,047,388 (each contains one short chunk)
- All 96 samples use all 16,384 codes; zero-delta fraction 0.0261-0.0282
- Download: 805,306,368 bytes of ranges plus about 0.8 MB of metadata
- Strict v2: OK, best_bf 1.7075 (top op `zl.delta_int`), gap_pct 0.0. Nearest family is `tr_ood:ouster_os1_128_ambient_nir_u16` at fdist 0.2125, d_bf 7.65%, c_top3 8.48%, not a clone. No redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py`: PASS with no warnings (values 100,548,877, bytes 201,097,754, 96 samples, median 1,047,384, width 16).
- `verify.sh`: re-run by the judge, exit 0 after 90 s. Both decoders (struct, and 32-bit-half bit slicing) byte-match all 96 stored samples. Index rows and manifest totals were rebuilt and match. `build.sh` reads only local ranges.
- Selection: `check-listing` on the local autoindex reproduces all 96 pins (2,975 files, 32 groups).
- Field semantics, from the raw packets of 4 ranges:
  - spidr_time increments exactly when ToA wraps, so `spidr<<14|ToA` steps by less than 16384 between 100% of successive packets. That confirms bits 30-43 are the coarse ToA.
  - FToA uses all 16 values, and ToT peaks at 5-12.
  - All chunks are mode 0 with 1,119 packets, apart from the documented short chunk.
- Value structure, on stored samples:
  - The marginal is near-uniform (64k-67k per 1,024-code bin).
  - Within a chunk the codes form a drifting ramp: |Δ| quantiles are 37/92/167/251/423 (25th/50th/75th/90th/99th percentiles), and a chunk spans about 3,300 codes.
  - Hits of one electron cluster nearly repeat.
  - zlib gives 1.17 raw and 1.42 on deltas.
  - The series is not degenerate, and its width is honest: 14 bits in the smallest standard width.
- No near-duplicates: lzma on concatenated sample pairs saves only 0.10-0.15%.
- Rights: the judge read the CC0 sentence in the downloaded FAQ text. No credentials appear in any script. The entry JSON with depositor contacts is used only for validation and is never emitted.
- Novelty:
  - '11113' appears only in this candidate's ledger row; it is in no `datasets/` manifest and no registry row.
  - Terms timepix, tpx3 and medipix: no local or downstream family.
  - The type and instrument-line keys have no existing families.
  - `novelty.py --url` crashes on a malformed stored URL ('Invalid IPv6 URL'), so the URL check was done by grep instead.
