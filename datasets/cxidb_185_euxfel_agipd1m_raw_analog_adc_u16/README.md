# CXIDB ID 185: EuXFEL AGIPD-1M raw analog ADC frames (uint16)

Raw, uncorrected frames of the AGIPD-1M adaptive-gain integrating pixel
detector at the European XFEL SPB/SFX instrument. They come from the
multi-million-image lysozyme serial femtosecond crystallography deposition of
Kirkwood et al. (Sci. Data 9, 161, 2022), CXIDB entry 185, licensed CC0.

One sample is one module frame: plane 0 (analog) of
`/INSTRUMENT/SPB_DET_AGIPD1M-1/DET/<m>CH0:xtdf/image/data[i]` for one pulse and
storage cell. That is 512 x 128 little-endian `uint16` values, 131,072 bytes,
copied unchanged.

| | |
|---|---|
| Series | `agipd_analog_adc_u16` (primary, native numeric) |
| Samples | 1,152 = 9 runs x 16 modules x 8 frames |
| Bytes | 150,994,944 |
| Download | about 0.17 GB of byte ranges, out of 144 files of about 23.4 GB each |
| License | CC0-1.0, quoted from https://cxidb.org/id-185.html |

## What the values are

AGIPD stores up to 352 images per 10 Hz pulse train in analog memory cells. It
then digitises each pixel with a 14-bit ADC into two planes. Plane 0 is the
analog signal, and plane 1 is the digital value that encodes the gain stage.
EuXFEL's EXtra-data library documents this order: "For AGIPD raw data, each
module records a frame as a 3D array with 2 entries on the first dimension,
for data & gain information, so `roi=np.s_[0]` will select only the data
part". The Kirkwood paper likewise describes each image as "two analog values,
the analog signal and gain stage information".

The raw analog plane still contains the per-pixel, per-memory-cell pedestal
(roughly 3,100-5,500 ADU), its fixed pattern, and the photon signal on top. It
also contains pixels that switched to medium or low gain, which can reach
about 14,900 ADU. In this experiment 300 of the 352 cells received X-ray
pulses. The others are dark readouts of the same detector and are kept as
selected. No hit finding is done (the deposition has no hit list), so frames
with Bragg peaks appear only at the natural hit rate.

The recipe emits only plane 0. The digital plane is a different quantity, so
it is not fetched at all rather than interleaved or added as a sibling series.

## Scope and selection

The scope is all 9 released runs (r0079, r0080, r0084, r0085, r0095-r0099)
and all 16 modules, with one `RAW-R<run>-AGIPD<mm>-S<seq>.h5` file per
(run, module). The sequence index rotates with run and module, and the
(often short) last sequence of each module is skipped. In each file the recipe
takes one 32-frame chunk, from 8 frames 4 storage cells apart. The chunk's
position spreads the 11 cell blocks of the 352-cell train over different files,
and its train position over the run. Frames of the same storage cell on
different trains are nearly identical (the pedestal dominates), so the recipe
takes no repeats. Build and verify reject a repeated (module, train, cell) and
any byte-identical frame. The rule is in `scripts/discover_pins.py:select` and
in `manifest.toml` `deterministic_notes`.

Excluded:
- the DA01/DA03/MCTRL aggregator files;
- the calibrated `proc/` CORR files (a different, float, corrected quantity);
- CXIDB ID 80, a 2017 AGIPD deposition from a different calibration era.

## How it is fetched and decoded

Each raw file is about 23.4 GB. The HDF5 structure is superblock v2, OHDR v2
object headers, fractal-heap links, and v1 chunk B-trees. Chunk addresses can
be odd (the first data chunk starts at byte 95,983), and the chunks hold no
filters. `scripts/pins.tsv` pins, for each of the 144 files:

- its name and Content-Length;
- `meta` ranges: the header region and the B-tree nodes plus the small
  cellId/trainId/pulseId chunks on the path to the selected chunk, each with
  its exact offset, length and SHA-256 (about 4-6 ranges per file after
  merging);
- 8 `frame` ranges, each the 131,072-byte analog plane at
  `chunk_addr + k*262,144`, with its cellId, trainId and pulseId.

`download.sh` fetches only these ranges, using one curl process per file. Each
range must come back as HTTP 206 with exactly the pinned length. A
`--max-filesize` guard refuses Cloudflare's occasional full-body 200 answer
before it starts. Meta ranges must match their SHA-256. Frame ranges must pass
the analog-plane checks (at most 16383, at least 256 distinct values, no
dominant value, mean 1000-12000). Failed ranges are retried, and kept ranges
make re-runs resume.

`scripts/agipd_h5.py` wraps the repository reader `scripts/h5lite.py`, which
is copied verbatim from `datasets/noaa_cdr_seaice_conc_nh_daily_u8/scripts/`.
The wrapper's `RangeView` is a sparse byte view with the full file length. It
raises on any byte that was not fetched, so nothing is zero-filled or guessed.
It also adds a `find_chunk` B-tree descent that touches only the path to one
chunk. `build.sh` re-resolves every frame from the meta ranges alone and checks
the chunk address, frame offset, cellId, trainId and pulseId against the pins.
It then writes the samples and `index/<id>/samples.jsonl`, whose rows hold
run, module, sequence, frame index, cell, train, pulse, source offset,
min/max/mean and SHA-256.

`verify.sh` does not use h5lite. It re-derives the chunk addresses and IDs
directly from the type-1 leaf entries in the fetched bytes, and byte-compares
every sample with its fetched range. It then re-applies the frame rules and
checks the index fields, the 9 x 16 x 8 scope, at least 300 distinct cells,
and the manifest totals.

`scripts/selftest_agipd.py` builds a synthetic EuXFEL-shaped HDF5 file with
odd chunk addresses and a two-level B-tree, and checks it through full and
sparse-only views. It also covers the rejection cases. Build and verify run it
first.

## Realized build (2026-12-21)

- Download: 174,503,596 bytes in 601 s, covering 144 file directories, the page and the listings.
- Output: 1,152 samples, 150,994,944 bytes, covering 9 runs x 16 modules and
  all 352 storage cells. Global min 900 and max 14,997 ADU, under the 14-bit
  limit of 16,383.
- `verify.sh` passes, and so does `tools/autocollect/gate.py`.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, full output) gives the
  verdict OK.
  - Nearest neighbour: tr_ood `ign_lidarhd_intensity_u16` (fdist 0.218,
    d_bf 0.103), then the AWQ group scales (fdist 0.224).
  - best_bf 1.576, production gap -0.53%, mode_share 0.0037.
  - No sibling, fill or interleave warnings.

## Known limitations

- Frame SHA-256s are not pinned in advance, because that would have meant
  downloading the payload while writing the recipe. Frames are located through
  SHA-pinned B-tree bytes and checked semantically. `download.sh` records
  `SHA256SUMS.realized`.
- 8 frames per file come from a single train, at consecutive cells 4 apart.
  Diversity across trains, sequences, runs and modules comes from the 144
  files.
- The CXIDB directory index `/data/185/` returns 403; `raw/` and the per-run
  listings work.
