# UMich NCLT Hokuyo UTM-30LX planar range scans (uint16)

Per-beam range codes from the Hokuyo UTM-30LX planar laser scanner on the NCLT
Segway (University of Michigan North Campus Long-Term dataset). They are kept
in the publisher's native uint16 encoding: `range_m = code * 0.005 - 100`.
Code `20000` is 0 m, meaning no return. Each scan has 1,081 beams covering
-135 to +135 degrees in 0.25 degree steps, at 40 Hz.

- License: ODbL 1.0 for the database, DbCL 1.0 for the contents. This is the
  same grant as the accepted `umich_nclt_velodyne_hdl32e_xyz_u16`, and it is
  share-alike. The quote is in `manifest.toml`.
- Source: the 27 `hokuyo_data/<session>_hokuyo.tar.gz` objects in the official
  S3 bucket `nclt.perl.engin.umich.edu`. Size, ETag and Last-Modified for each
  object are pinned in `sessions.tsv`.
- Format: `read_hokuyo_30m.py` from the publisher. Each record is a `<Q` utime
  followed by 1,081 `<H` codes (2,170 bytes).

## What is collected

There is one sample per session, for all 27 sessions (2012-01-08 to
2013-04-05). Each sample is the window of 16,000 consecutive complete scans
(about 400 s) centred on the middle scan of that session's `hokuyo_30m.bin`.

| series | role | type | shape per sample | total |
|---|---|---|---|---|
| `hokuyo_utm30lx_range_code_u16` | primary | uint16 LE | 16,000 x 1,081 | 27 x 34,592,000 = 933,984,000 B |
| `hokuyo_scan_utime_u64` | auxiliary | uint64 LE | 16,000 | 3,456,000 B |

The full logs are 88-583 MB each, 11.3 GB over the 27 sessions. That exceeds
the 1 GB cap, so each sample is a bounded contiguous window of the session
log.

Why the window sits mid-session rather than at the start of the log: I probed
the first 1 MiB of every session. That covers about the first 1-2 minutes, and
those scans are 49-84% no-return codes (median about 80%). The Segway is
mostly standing still at that point. Across the whole 2013-01-10 log the
no-return share is about 50%, and its mid window is 50.7%.

`hokuyo_4m.bin` is never read. It comes from the URG-04LX, a different sensor
with a different format.

## Pipeline

- `download.sh` works through the following steps for each session:
  1. A one-byte range GET checks the object's size and ETag.
  2. It range-GETs bytes `0..guess-1` of the gzip prefix, then extends in
     4 MiB steps until the decompressed stream reaches the end of the window.
     Every response must be a 206 at the expected offset with the pinned ETag.
     Interrupted transfers resume from the `.part` size.
  3. It checks that the first tar member is `<session>/hokuyo_30m.bin`, with
     the pinned size and a valid header checksum.
  4. It checks that the window's utime values strictly increase and that its
     codes lie within 20000..40000.
  5. It trims the prefix to the smallest 4 KiB multiple that covers the
     window, which makes the prefix deterministic.
  6. It writes `<session>_hokuyo.receipt.json` with the size, SHA-256 and
     window statistics.

  The expected download is about 1.4-1.8 GB in total. The full objects are
  3.34 GB.
- `build.sh` runs `scripts/nclt_hokuyo.py build`. It re-checks each receipt,
  decodes the window and writes the samples, the index and
  `filtered/<id>/build_stats.json`.
- `verify.sh` runs `scripts/verify_hokuyo.py`, an independent decoder built on
  `gzip`, `tarfile.TarInfo.frombuf` and `array`. It byte-compares every sample
  and checks index fields, receipts, manifest totals and the degeneracy policy.

## Missing values and degeneracy

- Code 20000 is kept unchanged as an in-band no-return sentinel. Each sample
  records its `no_return_count` and `no_return_fraction`.
- Codes below 20000 or above 40000 are fatal, and so is a non-increasing
  utime.
- Dropped scans show up as utime steps of 50 or 75 ms. They are kept and
  counted in `gap_count`.
- Build and verify fail in any of these cases:
  - a window is at least 95% no-return
  - a window is constant
  - a window has more than 1,600 byte-identical consecutive scans
  - the median per-session no-return fraction is at least 0.80

## Novelty and risks

- Same source host as `umich_nclt_velodyne_hdl32e_xyz_u16`, but a different
  sensor and different files. That recipe holds Velodyne HDL-32E per-hit
  x/y/z on the same 5 mm / -100 m code lattice.
- The only other Hokuyo family is `cartographer_backpack2d_hokuyo_ranges_f32`
  (float32, a different platform).
- Pre-gate: I ran Strict v2 on five 8,000-scan windows from 2013-01-10. The
  verdict was STRONG, with nearest-family fdist 0.63 and mode share 0.60.
- The no-return fill was the main risk. Measured over the built windows, the
  per-session no-return fraction is 0.266-0.624 (median 0.507). No window has
  byte-identical consecutive scans. Dropped-scan gaps number 46-102 per window.
  About 69% of beams (median) repeat the previous scan's code, mostly
  persistent no-return beams.
