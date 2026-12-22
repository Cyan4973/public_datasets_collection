# ATLAS simulated low-level channel readout (CERN Open Data 15009): per-event channel ordering index `idx`, uint32

**Status: staging (built and verified).** 9,409 events, 26,242,340 values,
104,969,360 bytes of primary output.

## Source

- Record: <https://opendata.cern.ch/record/15009>, "Simulated low-level channel
  readout for Z->ee+jets decays in the ATLAS detector", DOI
  10.7483/OPENDATA.ATLAS.53PM.J6PS, note ATL-PHYS-PUB-2021-002. The record
  covers 119,545 events.
- Files: `z2e2j_zz4e_csv_data.tgz` (9,574,309,832 B, adler32:012176e0) and
  `read_example.py` (1,106 B, adler32:140444ad, the column list).
- License: CC0-1.0. The portal terms of use
  (<https://opendata.cern.ch/docs/terms-of-use>) say "All metadata and datasets
  in the CERN Open Data Portal are made available under the terms of the CC0
  waiver." The record has no license field of its own, which is the same basis
  as the accepted `cern_opendata_atlas_fastcalo_photon_voxel_energy_f32`.

## Material

The tarball holds one header-less, tab-separated CSV per simulated event, for
example `zej/<uuid>_nevts1_evtid00000005_graphcnn_1l_0j.csv`. Each row is one
fired readout channel. Tracker rows (Pixel, SCT) have 17 fields; calorimeter
rows (LAr, Tile) have 14 and stop after `truth_pt`, because they carry no
`trk_*` columns. The record's `dataset_semantics` describe column 2, `idx`, as
the "unique incremental index for each point that orders the detector channels
into a one-dimensional vector". `idx` is the position of each fired channel
in that 1-D ordering, for that event. Within each event it is unique and
strictly ascending. It is **not** a stable detector channel ID for every
subdetector:

- Calorimeter values are stable cell indices. For every cell that fires in
  more than one event, LAr and Tile `idx` are identical across events (38,573
  of 38,573 repeat observations in the first 300 events).
- Pixel and SCT values are event-dependent positions. The same `hwid` (one
  fixed x/y/z) almost never keeps its `idx` from one event to the next. The
  acceptance judge found 914 agreements in 1.63M shared tracker observations
  over the first 300 events. A builder re-check found 22 of 80,937 repeat
  observations matching the first-seen `idx`. The differences are
  event-dependent offsets of order 1e5 to 1e6, with no single dominant
  value: recurring offsets include -191,299 and -241,569, each well under
  0.1% of repeat observations. Relative order is
  canonical: pairwise order concordance across events is 99.96%.
- Pixel and SCT ranges interleave, so the ordering is not Pixel then SCT.

Exact `idx` ranges per subdetector over all 9,409 kept events (computed by
`build.sh` into `ingest_stats.json` as `idx_range_by_subdetector` and
recomputed by `verify.sh`):

| subdetector | idx min | idx max |
|---|---:|---:|
| Pixel | 1,774 | 115,053,464 |
| SCT | 21,804,850 | 115,053,535 |
| LAr | 115,053,536 | 115,232,411 |
| Tile | 115,236,004 | 115,241,187 |

The maximum, 115,241,187, is the extent of the index space, not a count of
ATLAS channels.

One sample is the `idx` column of one event CSV, in stored order, written as
little-endian uint32. The values reach about 1.152e8 (27 bits), so the upper
bytes are used. The steps between values are multi-scale. The acceptance
judge measured the step lattice on the first 300 events of the prefix (steps
between consecutive same-subdetector rows within an event):

| subdetector | most frequent steps |
|---|---|
| Pixel | 1 (26.7%), 144 (7.5%), 244 (4.1%), 143 (1.4%), 243 (1.0%) |
| SCT | 1 (35.5%), 144 (6.2%), 143 (0.9%) |
| LAr | 1 (42.1%), 64 (10.8%), 63 (4.7%) |
| Tile | 1 (50.8%), 2 (11.7%) |

Jumps reach about 2^22.

For Pixel and SCT these step sizes do **not** encode spatial or hardware-ID
adjacency:

- A step of 1 is about as frequent between consecutive rows more than 10 mm
  apart (Pixel 23.5%, SCT 34.1%) as between rows less than 0.1 mm apart
  (Pixel 27.7%, SCT 36.0%).
- When both members of an SCT hwid-neighbour pair (hwid and hwid+2^32) fire,
  their `idx` differ by 1 in only 33% of cases, and 3% are in reverse order.
- Consecutive step-1 Pixel rows can sit on different modules about 100 mm
  apart (e.g. idx 2347909/2347910/2347911 in the first event).

## Scope (bounded subset)

The full archive is 9.57 GB. `download.sh` fetches only bytes
0..749,999,999. `build.sh` keeps every event CSV member whose data lies
entirely inside that prefix, in tar order, and drops the single truncated tail
member. The cut depends only on the prefix bytes, so it is deterministic.

Realized on the 750 MB prefix (sha256 of the whole prefix as downloaded
2026-12-22: `69067cca1d89c00b29b8e383a4fc57c993c6ba6ba24760d1688114d105db630c`):
9,409 complete events, all under `zej/`, from 3,609,400,772 inflated bytes.
Values per event: min 473, median 1,728, max 22,841. 1,359 events (14%) have
fewer than 1,000 values. idx ranges from 1,774 to 115,241,187. No two events
have the same payload. Rows by subdetector: Pixel 7,839,699; SCT 15,407,672;
LAr 2,595,600; Tile 399,369. The dropped tail member is
`zej/acddf31b-..._evtid00000035_graphcnn_4l_0j.csv`.

Earlier, a 32 MB probe gave 428 complete events: values per event min 614, median
1,490, max 10,147, mean 2,600. 72 of the 428 events (17%) are below 1,000
values. The maximum idx was 115,241,187. Extrapolated, the 750 MB prefix
should give about 10,000 events and about 104 MB of primary output.

Process mix: the archive name says Z->ee+jets and ZZ->4e. Every probe event
sits under the `zej/` directory, so the directory does not separate the two
processes. The filename tag `graphcnn_<L>l_<J>j` mostly matches the number of
truth leptons and jets in the `pid`/`n` columns (378 of 428 events match
exactly). 190 of the 428 probe events are `4l_0j`, which is probably the ZZ->4e
part. In the full build the top tags are `4l_0j` 3,671, `2l_2j` 1,804,
`2l_3j` 1,146, `3l_0j` 657, `2l_4j` 559, `2l_1j` 326, `2l_5j` 248, and
`2l_0j` 196. `source_evtid` is a per-job counter, not unique (200 distinct
values); the member UUID is what identifies an event. The index records `source_dir`, `filename_lepton_tag` and
`filename_jet_tag`, plus Pixel/SCT/LAr/Tile row counts for each event, so the
mix can be audited. Both processes use the same detector, simulation chain and
1-D channel ordering, so they form one regime.

## Not collected

- `hwid` is 64-bit. It is used only to validate rows and count them per
  subdetector.
- The float columns are float16-exact values in decimal text, so they do not
  fit at 32 bits.
- `pid` and `n` are labels.
- No events beyond the prefix are taken.

## Scripts

- `download.sh` validates `record.json` and `read_example.py` (identity, size,
  adler32 and column list). It then appends the prefix range by range into a
  `.part` file. Each curl call asks for `<have>-749999999` and is ended only by
  a stall (`--speed-limit 1024 --speed-time 120`), never by `--max-time`. Each
  response must be a 206 with the exact Content-Range and an ETag that contains
  `012176e0`. Finally it checks the exact size, the gzip magic, a pinned sha256
  of the first 32 MB, and that the first event CSV decodes.
- `build.sh` runs the selftest, then streams the inflate with
  `zlib.decompressobj(wbits=31)`, parses the ustar/pax headers by hand (header
  checksum verified), and checks every row. The checks are: 14 or 17 fields,
  matching the hwid subdetector; idx an integer in [0, 2^31); idx strictly
  ascending. Any violation is fatal.
- `verify.sh` re-derives everything independently with `tarfile` in `r|gz`
  stream mode and the `csv` module. It compares sample bytes, complete index
  rows, ingest stats and the manifest scope. It rejects degenerate output:
  fewer than 5,000 events, max idx below 1e8, a median event below 1,000
  values, more than 1% duplicate events, or an empty subdetector.

## Pre-download breadth check

`zlsim.py gate` (Strict v2) on the 428 probe events returned **OK** with no
clones. The nearest family by fdist is `zenodo_marine_dom_positive_ms1_f32`
(0.26); the nearest integer families are the Hi-C contact positions
(fdist 0.32, d_bf 0.21). Best brute-force ratio 2.66 (`zl.delta_int`),
production gap -5.1%.

## Post-build breadth check

`zlsim.py gate` on the full 9,409-event output returned **OK**: no redundant
series and no sibling clones. Own best ratio 2.86 (`zl.delta_int`), production
geomean 2.54, gap -5.35%. Nearest neighbours:
- `zenodo_marine_dom_mz_f32`: fdist 0.27, d_bf 0.25
- `jsoc_aia_lev1_171_spike_pixel_index_i32`: fdist 0.28, d_bf 0.29
- `fourdn_hct116` Hi-C pos1: fdist 0.33, d_bf 0.28
