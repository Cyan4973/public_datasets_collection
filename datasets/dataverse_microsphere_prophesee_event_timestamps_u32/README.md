# Event-Based Polymer Microsphere Flow: event-camera timestamps (us), 4 um / 10x / low flow, uint32

Source: Harvard Dataverse doi:10.7910/DVN/4DTC8B, version 2.0 (released
2026-10-13), CC BY 4.0. Cui, Chen, Zhang, Hou, Zhong, Wang (2026),
"Event-Based Polymer Microsphere Flow Dataset".

The dataset holds 182 event-camera recordings of flowing polystyrene microspheres
imaged by a custom neuromorphic microscope (1280x720 event sensor). Each
recording is one `N.zip` with five members: `N.avi` (derived video),
`N.csv` (headerless raw events `x,y,p,t`, t in microseconds),
annotation files and a frame-timing CSV.

## What is collected

One primary series, `event_t_us_u32`: the full `t` column of `N.csv` for each
of the 16 recordings in `4um/10x_low`, written verbatim as little-endian
uint32, one sample per recording, in file order. About 10 M events per
recording; values reach about 2e8 us (27-28 bits).

x, y and p are validated but not emitted.

Realized output (build 2026-12-16): 16 samples, 164,752,467 values,
659,009,868 bytes; per recording 10.08-10.43 M events, t_max
166,066,019-230,827,891 us (2.8-3.8 min), mean delta 15-23 us, 99th
percentile delta 72-108 us, max delta 229-369 us, 2.2-3.3% zero deltas.
Several recordings share an identical event count (10,079,862 for #1, #2, #16;
10,432,373 for #4-#9; 10,281,279 for #11-#14), most likely a fixed-size cap in
the publisher's recorder/export. They are not copies: start values, t_max,
distinct counts and the delta sequences all differ (a check over the first
200,000 deltas of every pair found no pair with more than 20% position-wise
agreement). zlsim Strict v2: OK. The nearest family is
`empiar_13527_falcon4i_eer_electron_event_index_u32` (fdist 0.25); the
zeroswarm TCP seq/ack families sit at fdist about 0.54.

## Scope decisions

- Only `4um/10x_low`. The probes (2026-12-16, first 3 MB of the compressed
  CSV of 5 recordings) show two different regimes:
  - 10x_low #10, #16: about 46-58 k events/s, deltas 1..300 us spread
    geometrically, 2-3% zero deltas, delta entropy about 5.6-5.9 bits.
  - 10x_mid #1, #5 and 10x_high #1: about 9-11 M events/s, deltas only 0/1
    us (89-91% zeros), sub-second recordings, t below about 2^20.
  Mixing them would bundle two compression regimes, and mid/high would be a
  hollow 32-bit use. Following the screener rule, they are dropped.
- 20x/40x and 10 um conditions are other optical regimes and are excluded.
- Whole recordings only. No windowing or sharding.

## Access path

`/api/access/datafile/<id>` answers 303 with a signed S3 URL (valid one hour)
that supports Range. `download.sh` re-requests the access URL for every
range. It fetches:

1. the version-pinned dataset JSON (license and file pins checked), the
   README and the condition's `parameter_settings.json` (md5-pinned);
2. each zip's central directory + EOCD (`[cd_offset, zip_size)`,
   sha256-pinned); `check-cd` re-derives `selection.tsv` from them;
3. each `N.csv` member slice `[local header offset, next local header
   offset)`, resumable, then `check-member` (local header vs central
   directory, inflate length and CRC32, and full row semantics).

Download is 949,851,521 bytes of member slices plus about 181 KB of
metadata. The AVI members (about 1.4 GB in total) are never fetched.

`selection.tsv` was produced by
`scripts/microsphere_events.py discover --dataset-json <v2.0 json> --tails-dir <dir of last-4096-byte range GETs, one per zip>`.

## Validation

Missing-value policy (fatal everywhere): non `[0-9,\n]` bytes, an empty
field or row, a row with a field count other than 4, x outside [0,1280),
y outside [0,720), p outside {0,1}, t >= 2^32, decreasing t, a CRC or
length mismatch, and degenerate samples.

`verify.sh` re-parses every member row by row with a separate parser, then
compares the stored words. It checks the stored words alone for order and
non-degeneracy, re-derives the index and summary, and checks the manifest
counts.

## Scripts

- `scripts/microsphere_events.py`: stdlib-only. Subcommands `discover`,
  `selftest`, `check-meta`, `check-cd`, `check-member`, `build`, `verify`.
- `selection.tsv`: the 16 pinned recordings.
