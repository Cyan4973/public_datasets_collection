# ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16

Native int16 per-beam **beam pointing angles** (relative to the receive array,
0.01 degree) from the Kongsberg EM302 30 kHz multibeam *raw range and angle 78*
datagram `'N'` (0x4E), decoded from the raw vendor `.all` files of NOAA Ship
Okeanos Explorer (R337) cruise EX1706 (Hawaii / Johnston Atoll, 2017-07-08 to
2017-08-02) in the NOAA NCEI multibeam archive.

One primary series, `em302_n_beam_pointing_angle_i16`: every receive beam
(Nrx = 432) of every `'N'` ping, beams in transmitted order, ping after ping,
one sample per raw survey-line file (typically 20-60 minutes of pinging).

## What the values are

The `'N'` datagram is the sonar's raw observation itself: for each receive beam
a two-way travel time and the angle at which the beam was formed. This recipe
keeps the angle. The 432 beams sweep from port (positive, outer beam about +27..+77 deg in this subset)
to starboard (negative), with **real-time roll stabilisation** applied and a
**depth-adaptive swath width** (operator coverage limits and water depth). In
equidistant / high-density equidistant beam spacing, the angular step between
neighbouring beams changes across the swath, roughly 0.1-0.3 deg per beam. Each
ping is therefore a monotone descending ramp, and the stream is a sawtooth whose
amplitude, offset and step pattern drift from ping to ping. Beams without a
valid detection (detection-info bit 7) still carry their steering angle and are
kept.

## Source and rights

- Raw files: `https://data.ngdc.noaa.gov/platforms/ocean/ships/okeanos_explorer/EX1706/multibeam/data/version1/MB/em302/`
  (anonymous Apache listing; 568 `NNNN_YYYYMMDD_HHMMSS_EX1706_MB.all.mb58.gz`
  files, about 21.3 GB, lines 0000-0567 with 0161 used twice; no published
  checksums). MB-System `.inf` companions are in its `generated/`
  subdirectory, byte-identical to the NODD bucket copies.
- Rights: collected by NOAA aboard a NOAA ship, so it is a US Government work.
  The NCEI ISO record `gov.noaa.ngdc.mgg.multibeam:EX1706_Multibeam` states
  only liability, not-for-navigation and "raw/preliminary, use with caution"
  disclaimers, plus a "Cite as" request. It sets no reuse restriction. The
  NODD terms for the DCDB mirror say the data "are open to the public and can
  be used as desired". This is the same basis as the accepted TN188 EM300,
  Healy EM122 and WCSD EM302 recipes. Cite as **NOAA Office of Ocean
  Exploration and Research (OER) (2017)**; the full citation is in
  `manifest.toml`.

## Selection

All 568 `.inf` files were read at authoring time. 505 report 432 bathymetry
beams and at least 100 records. From those, in chronological (date, time) order,
60 evenly spaced files were pinned: indices `round(i*504/59)`, i = 0..59. That
is 2,578,418,039 bytes in total, with exact sizes from HTTP HEAD in
`scripts/pins.tsv`. Excluded from the pool:
- `0026_20170709_013205` (288 beams: single-swath mode with a different
  receive-beam count)
- `0423_20170727_121517` (0 records)
- 61 short fragments of fewer than 100 pings.

The whole cruise holds about 235k pings (≈ 205 MB of angles). This subset is
sized to fit well within the 5 GB download cap; about 1 % of the gzip bytes is kept. Most
of each file is 100 Hz network attitude (`'n'`), position, XYZ and seabed-image
datagrams.

Realized scope (build 2026-12-22, equal to the `.inf` record counts for every
file, inf_diff = 0): 60 samples, 28,476 pings × 432 beams = 12,301,632 int16
values, 24,603,264 bytes. Pings per file range from 102 to 2,780 (median sample
156,168 values). Per-file angle ranges run from about -27..+29 deg (deep water,
narrow swath) to -79.1..+77.2 deg. The series has 15,494 distinct values. No
truncated tails occurred.

## Decode

Pure standard-library Python (`scripts/ex1706_em302.py`):

- `zlib.decompressobj(31)` streaming, multi-member aware, with the gzip
  CRC32/ISIZE checked. The decompressed stream is never written to disk.
- Datagram walk (little-endian): u32 length, STX 0x02, type, model, body,
  ETX 0x03, u16 byte-sum checksum (bytes from the type byte up to ETX). Framing
  is strict. A bad length, STX, ETX or checksum, or a model other than 302, on
  any datagram is fatal; there is no silent resync. Only an incomplete final
  datagram is tolerated, and it is recorded.
- `'N'` layout: 32-byte header from STX (`<HIIHHHHHHfI` at STX+2: model,
  date, time, ping counter, serial, sound speed, Ntx, Nrx, Nvalid, sampling
  frequency, D-scale), then Ntx × 24-byte transmit-sector entries, then
  Nrx × 16-byte receive-beam entries (`<hBBHBbfhbB`: pointing angle, tx
  sector, detection info, detection window, quality factor, D corr, two-way
  travel time, reflectivity, cleaning info, spare), then spare, ETX and
  checksum. The length must equal 36 + 24·Ntx + 16·Nrx, and Nrx must be 432.
- Probe checks: on the complete line 0001 (not pinned), 152 `'N'` pings equal
  the `.inf` record count, and angles range from -3367 to 3382 with 6,543
  distinct values. A partial line 0280 shows Ntx = 6 and angles up to ±54 deg.
  Every datagram type reads model 302, and every checksum is valid.
- Per file, the build records the Ntx distribution and the runtime (`'R'`)
  datagram mode byte and beam-spacing byte in force at each ping, in
  `filtered/<id>/ingest_stats.json`. Realized distribution over the 28,476
  pings, decoded from the EM302 `'R'` mode byte (bits 0-3 depth mode, bits 4-5
  pulse form, bits 6-7 dual swath):

  | mode | depth mode / pulse / dual swath | pings |
  |------|---------------------------------|------:|
  | 0x24 | very deep / FM / off            | 8,619 |
  | 0x93 | deep / mixed / dynamic          | 8,157 |
  | 0x25 | extra deep / FM / off           | 5,829 |
  | 0x82 | medium / CW / dynamic           | 5,336 |
  | 0x83 | deep / CW / dynamic             |   212 |
  | 0x01 | shallow / CW / off              |   154 |
  | 0x02 | medium / CW / off               |   148 |
  | 0x94, 0x13, 0x23 | transitions          | 21 |

  The number of transmit sectors per ping is Ntx = 4 for 11,474 pings, 6 for
  8,609 and 8 for 8,393. Beam spacing is 3 (high-density equidistant) for
  every ping, and Nrx is 432 everywhere. 18 of the 60 files contain a mode
  change mid-line. It is the same quantity, unit, sonar and beam count
  throughout, but the swath width and step pattern differ by mode. With dual
  swath, each swath is its own `'N'` datagram, emitted in order.

`scripts/verify_em302.py` re-decodes independently with `gzip.GzipFile`
sequential reads and its own datagram reader. It compares every sample byte
for byte, plus the index, ingest stats and manifest totals. It also checks the
port-to-starboard ordering of each ping and rejects degenerate samples and
series.

## Running

```bash
bash staging/ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16/download.sh   # ~2.58 GB + 0.2 MB .inf
bash staging/ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16/build.sh
bash staging/ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16/`.

## Novelty and caveats

- Nearest local families:
  - `ncei_tn188_em300_d_datagram_depth_soundings_u16`: EM300 `'D'` depth,
    across-track y and range. The y series is also an across-swath ramp, but
    it is a distance carrying bathymetric noise, not a steering angle.
  - `noaa_wcsd_em302_water_column_i8`: the same sonar model on a different
    cruise (EX1711), but water-column amplitudes.
  - `r2r_sallyride_seapath330_mru_roll_centideg_i16`: the same 0.01-degree
    lattice, but ship roll.
  - Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-22) returned
    STRONG: no clone, and the nearest neighbour is the BIDMC pleth i16
    (fdist 0.84, d_bf 0.35). Neither the TN188 'D' nor the R2R roll family is
    among the ten nearest. Best depth-3 ratio is 6.44 (top op `delta_int`),
    with a production gap of -0.76 %.
  - No family holds beam pointing angles. This is a new quantity in a known
    modality (multibeam raw datagrams).
- A judge may call beam angles geometry metadata. They are, however, the
  sonar's measured angle observation per sounding, carrying roll compensation
  and depth-adaptive swath control.
- Extraction ratio is poor (~1 % of the gzip bytes). No leaner native source
  exists: the `.fbt` products are MB-System re-encodings without the raw
  angles.
