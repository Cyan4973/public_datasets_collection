# Dublin City 2015 aerial full-waveform LiDAR: low-power return waveforms (uint8)

Digitized received-echo waveforms from an airborne RIEGL LMS-Q680i full-waveform
laser scanner (TopEye system S/N 443), flown at about 300 m over central
Dublin on 26 March 2015. They are taken from the LAS 1.3 + WDP export
(RiPROCESS 1.6.5) of the NYU UltraViolet record
[aqjnq-6c976](https://ultraviolet.library.nyu.edu/records/aqjnq-6c976)
(DOI 10.17609/n8mq0n).

- **Material**: per recorded pulse, a 60-, 120- or 180-sample segment of the
  received laser echo at 1 ns spacing (raw digitizer code, gain 1, offset 0).
  Baseline about 2-4, echo peaks up to the 255 ceiling.
- **Sample**: one LAS 1.3 external waveform-data-packet file
  (`*_las/T_x_y/F_<flightline>_T_x_y.wdp`) = all waveform packets of one flight
  line clipped to one 500 x 500 m tile. The sample is the WDP payload after its
  60-byte EVLR header, in file order. WDP files are never concatenated.
- **Scope**: 43 WDP files from 24 of the 41 flight lines and 29 of the 39
  tiles. 273,087,540 uint8 values; per sample 2.13 M to 11.98 M values
  (median 6.59 M).
- **License**: CC BY 4.0. The record's `rights` is `cc-by-4.0`, and its
  description says "These data were released with an Attribution 4.0
  International (CC BY 4.0) license." Cite Laefer, Abuwarda, Vo, Truong-Hong
  and Gharibi (2017), NYU CUSP, doi:10.17609/n8mq0n.

## Why one WDP file is the natural record

The waveform packets (60/120/180 samples, 120-360 bytes) are the per-pulse
entries of the WDP file, just as point records are the entries of a LAS
tile. The publisher distributes waveforms only as these per-flight-line-tile
WDP objects, each paired with the LAS file whose point records index into it
(byte offset + packet size). The WDP file is the distributed, independently
usable object, and packets cannot be used without it. A pulse stream ordered
in time within one flight-line tile is the record, the same convention as
corpus LAS/LAZ tiles of per-point records. This recipe never merges WDP files
across tiles or flight lines.

## Homogeneity evidence (one channel, one unit)

- The full PulseWaves export of the same pulses (`.pls`/`.wvs` in the same
  tile zips) samples three things: the outgoing reference pulse (channel 3),
  the returning **low-power** channel (channel 1, LUT 1) and the returning
  high-power channel (channel 0, LUT 2). All are 8 bits per sample.
- `scripts/probe_channel.py` parsed the PulseWaves descriptors and segments and
  matched every distinct LAS waveform packet against them (2026-11-30 probe):
  - `F_150326_132905_T_316000_232500`: 180,772 of 180,772 packets are
    low-power segments (177,792 x 60, 2,975 x 120, 5 x 180 samples).
  - `F_150326_145809_T_315500_233500`: 159,268 of 159,268 packets are
    low-power segments.
  - In both files no packet is a high-power or reference segment. The LAS
    export therefore holds a single receiver channel.
- WPD#1/#2/#3 differ only in segment length (60/120/180 samples). Pulses with
  several separated echoes use the longer ones. All three share the same
  descriptor values: 16 bits/sample, no compression, 1000 ps, gain 1,
  offset 0. Build and verify enforce this for every packet of every file.
  The value distributions of the 60- and 120-sample packets match (modes 3,
  2, 4, mean 15 and 11).

## Width (lossless u16 -> u8)

LAS 1.3 stores each code in a 16-bit word, but the instrument digitizes at
8 bits:

- the PulseWaves sampling records of the same survey declare
  `bits per sample = 8`, with 256-entry amplitude conversion tables for the low
  and high channels;
- the LAS packets are byte-identical to those 8-bit low-power segments;
- in the probe files the maximum code is 255, reached but never exceeded.

Narrowing to uint8 is therefore lossless at the documented digitizer width.
`build.sh` (array narrowing) and `verify.sh` (requires every high byte to be
zero) both hard-fail on any value above 255.

## Selection

`scripts/discover.py` (metadata-only range reads) parsed the ZIP64 central
directories of all 39 per-tile zips: 453 WDP members, 153 GB as u16. It keeps
every WDP whose uncompressed size is 4,000,000 to 24,000,000 bytes, together
with the LAS file of the same name. The results are pinned in `sources.tsv`:
zip size and md5, member data offset, compressed and uncompressed size, CRC32.
The size window holds output near 300 MB while spreading samples over 29
tiles and 24 flight lines. Small members are the partial crossings of a
flight line through a tile edge, still complete WDP objects. The
per-flight-line zips (19-49 GB each) are not used because they repeat the same
pulses.

## Scripts

- `download.sh`: fetches the record JSON and file listing, checks that the
  license is CC BY 4.0, that files are public, and that all 29 zips still
  match the pinned size and md5. Then it curl range-fetches the 86 raw-deflate
  member streams (310,358,726 bytes) and resumes partial members by appending
  the missing tail. `--max-filesize` stops a server that ignores the range.
  Each member is inflated and checked for size, CRC32 and LAS/WDP magic
  before acceptance.
- `build.sh` -> `scripts/fwf.py build`: inflates each member and parses the
  LAS 1.3 header, the WPD VLRs and the format-4 point records. It requires
  that the distinct packets tile the WDP exactly (no gap, no overlap, no
  unreferenced byte), checks every descriptor, then narrows and writes.
  Points whose packet fields are exactly (descriptor 0, offset 0, size 0) are
  the LAS 1.3 "no waveform for this point" marker. They reference no WDP bytes,
  so both scripts skip them and the index counts them in
  `las_points_without_waveform`. That is 7 of 5,097,105 points, in 5 files.
  Any other use of descriptor 0 fails. Output goes to
  `samples/<id>/riegl_q680i_lowpower_return_waveform_u8/<F_..._T_...>.bin`
  and `index/<id>/samples.jsonl`. Each index row carries the flight line,
  tile, packet counts by length, the mode share and the sha256.
- `verify.sh` -> `scripts/verify_fwf.py`: an independent implementation
  (`struct.iter_unpack`, low-byte slicing with a zero-high-byte check). It
  compares samples byte for byte and checks the index fields and manifest
  totals. It rejects samples under 1 M values, with fewer than 64 distinct
  values, with mode share above 0.40, or duplicated.

## Caveats

- One campaign, one instrument and one 4-hour flight day. Diversity comes from
  urban scene content across 29 tiles and 24 flight lines, not from varied
  campaigns.
- The low baseline (values 1-6) dominates. In the realized build, mode share
  is 0.116-0.288 per file, and the mode is 3 in 40 files and 2 in 3. Per-file
  maximum is 255 in 32 files and 219-254 in the rest; minimum is 0 everywhere.
- The 8-bit claim rests on the PulseWaves `bits per sample = 8` declaration
  and on byte-identity with those segments, not on a sentence in the PDF
  documentation. The PDFs say only that full-waveform data come as LAS 1.3
  (format 4) + WDP and PulseWaves.
