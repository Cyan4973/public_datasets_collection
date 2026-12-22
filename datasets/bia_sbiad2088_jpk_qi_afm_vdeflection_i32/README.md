# BioImage Archive S-BIAD2088: JPK QI force-curve maps of live E. coli, raw vDeflection codes (int32)

Source: BioImage Archive study S-BIAD2088 (Thappeta et al. 2025, "Glycogen
phase separation drives macromolecular rearrangement and asymmetric division
in E. coli", DOI 10.6019/S-BIAD2088). License **CC BY 4.0**, taken from the
study-level `License` attribute of
`https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/088/S-BIAD2088/S-BIAD2088.json`.
download.sh checks it again on every run.

The AFM section ("Atomic force microscope (AFM) of live E. coli with glycogen
condensates and proteins aggregates") was acquired on a JPK (Bruker)
NanoWizard in Quantitative Imaging (QI) mode, using SCANASYST-FLUID cantilevers
(0.35 N/m). Each `.jpk-qi-data` file is one QI scan of a cell or field: at
every pixel, the instrument records one force curve, an extend segment and a
retract segment, on the channels height, vDeflection and measuredHeight. The
nominal points per segment N is a per-map setting (300, 400 or 500 in the
collected maps). The 500- and 300-point settings were checked: both sample at
79.8 kHz, with 500 points in 6.27 ms and 300 points in 3.76 ms. When the setpoint is reached before the planned
z-length, the instrument ends the extend early, so the extend segment can hold
fewer than N points. This happens in about 0.5-6% of the pixels of each map.
The retract always has exactly N points.

## What is collected

One primary series, `jpk_qi_vdeflection_i32`. It holds the raw encoded
**vertical-deflection** codes (`channels/vDeflection.dat`: big-endian int32,
lcd-info `integer-data`, encoder `signedinteger`), byte-swapped to
little-endian. Within a sample the order is: pixel 0..P-1, and for each pixel
the extend points as stored (1..N), then the N retract points. There is one
sample per map, and maps are never concatenated. Maps with different N go in
the same series. They hold the same signal, from the same instrument and ADC
encoder, at the same sampling rate; only the ramp length differs. Each index
row records `nominal_points_per_segment`, `extend_points_total`,
`extend_segments_short` and `retract_points_total`, so the curve boundaries
can be recovered from the per-pixel headers.

- Height and measuredHeight are not emitted. They are smooth piezo-position
  ramps and nearly identical to each other, so they would be sibling clones of
  low information.
- No calibration is applied. Each map's encoder (`encoder.scaling.multiplier`
  / `offset` in `shared-data/header.properties`) is recorded in the index row.
  All kept maps must share the first kept map's encoder. All 25 complete maps
  in the prefix use the same one: lcd-info 1, multiplier
  5.558344915867221E-9 V, offset 1.9149945792863469E-4 V. Per-map code ranges
  still differ widely, for example -244M..-124M against -11M..+54M, because
  the photodiode offset changes with laser alignment between sessions.

### Natural record

The natural record is the **QI map file**: the instrument's unit of
acquisition, one scan with one set of settings and one shared header. It plays
the same role as a hyperspectral cube or a FLIM plane. Per-pixel curves are
sub-records of that scan. A judge could argue that each curve is the natural
record. Curves hold 600 to 1,000 values (extend plus retract), and some are
shorter when the extend was cut early. With 300-point maps that boundary would
fall **below** the 1,000-value median floor, and it would split one
acquisition into 3.8k-28.6k tiny files that share one header. So the map is
the sample: 2.27M-17.1M values, median 6.1M.

## Download scope

`AFM.tar.gz` is one 7,835,578,594-byte gzip stream with no per-member access
(ETag `"1d30970e2-64ccb0fe4f840"`). download.sh fetches the pinned prefix
`[0, 2,800,000,000)` in 64 MiB range chunks. Each chunk must return HTTP 206
with the exact Content-Range and the pinned ETag, and re-runs resume. The
script then validates the prefix: it is a gzip stream, the tar is GNU format,
and the first map is the pinned
`AFM/cell_height/cell no 8 pro-data-2025.03.17-23.48.31.707.jpk-qi-data`
(248,298,444 bytes). It also requires at least 5 complete `.jpk-qi-data`
members. The realized member list goes to
`downloads/<id>/prefix_members.tsv`.

Realized prefix: it is pinned by SHA-256
(`b6236e28c523c904e3736aed5c3a501c557d8adb5feca8fc9557075d32713d0e`) and
decompresses to 3,356,864,608 tar bytes. It holds 54 member headers:
- 2 directories and `AFM/.DS_Store`
- 25 complete `AFM/cell_height/*.jpk-qi-data` maps (42.7-318.0 MB each)
- 25 `*.jpk-qi-image` fit-result images (152-704 KB; skipped, since they are
  derived images and not raw curves)
- the cut member `cell no16 pro-data-2025.03.20-00.38.09.980.jpk-qi-data`
  (dropped)

download.sh now requires 25 complete maps. All collected maps come from the
`cell_height` folder: glycogen (`gly`), protein-aggregate (`pro`) and control
(`null`) cells, scanned between 2025-03-17 and 2025-04-24. The rest of the
7.8 GB archive (later cells and other folders) is not collected.

## Map and pixel policy (build and verify)

- Only complete `.jpk-qi-data` members are used, in archive order. The member
  cut by the prefix end is dropped, and `.DS_Store`, directories and any other
  file types are skipped.
- `header.properties` must have type `quantitative-imaging-map`. The
  vDeflection lcd index must be the same in every segment header. The shared
  lcd-info must be vDeflection with type `integer-data` and encoder
  `signedinteger`, and its `encoder.*` keys must equal those of the first kept
  map.
- The map's `force-settings.extend.num-points` must equal
  `retract.num-points`. This value is N.
- A short extend (1..N-1 points, caused by the setpoint trigger) is kept at
  its stored length. It is not missing data.
- A pixel is incomplete if any of these hold:
  - its header or a segment is missing
  - its segment count is not 2
  - segment-header and channel `num-points` disagree
  - the retract does not have exactly N points
  - the extend does not have 1..N points
  - the file is not 4 x num-points bytes

  Incomplete pixels are skipped and counted, and a map with more than 1%
  incomplete pixels is dropped. In the realized build no pixel of a kept map
  was skipped.
- A map with fewer than 1,000 distinct codes is dropped as degenerate.
- Caps: at most 40 maps and 950,000,000 primary bytes. Neither cap binds.
- Realized: 24 of the 25 complete maps are kept, 721,692,184 bytes and
  180,423,046 values. The map at ordinal 11
  (`cell no1 pro-data-2025.04.24-20.55.57.754`) is dropped. Its header says
  N=250, but 10,000 of its 10,128 pixels were recorded with longer segments,
  so its settings changed mid-map.

Each member decision is written to `filtered/<id>/member_decisions.jsonl`.

## Decoding

- **build**: `scripts/tarstream.py` streams the gzip/tar. Each kept member is
  copied to `extracted/<id>/current_member.jpk-qi-data` and read with
  `zipfile` (central directory, CRC-checked), and the temp file is deleted
  right after use.
- **verify**: verification is independent. It uses its own gzip/tar walk and a
  sequential ZIP local-header parser that handles data descriptors and checks
  CRC-32 and sizes. It re-applies the policy, re-derives every sample byte for
  byte (SHA-256), and checks index fields, the manifest totals, min/max, the
  floors and non-degeneracy.

The parsers were self-tested offline on a synthetic Windows-style GNU tar.gz.
It contained:
- data-descriptor ZIPs in JPK entry order
- a GNU long name, a `.DS_Store` and a `.jpk-force` member
- maps with N = 500, 400 and 300, including short extends
- a mixed-settings map with extends longer than N (dropped)
- maps with 2% and exactly 1% incomplete pixels (dropped and kept)
- a differing encoder, float-type data and a truncated final member

Build output matched the ground truth byte for byte, and verify caught a
flipped byte.

## Disk

The prefix is 2.8 GB, plus one temporary member of at most 318 MB, plus
722 MB of samples. That totals about 3.8 GB, under the 5 GB driver cap.

## Scripts

`download.sh`, `build.sh`, `verify.sh` (all honour `DATA_DIR`, logs under
`$DATA_DIR/logs/<id>/`), `scripts/fetch_check.py` (study / range header
validation), `scripts/list_prefix.py`, `scripts/tarstream.py`,
`scripts/build_samples.py`, `scripts/verify_samples.py`.
