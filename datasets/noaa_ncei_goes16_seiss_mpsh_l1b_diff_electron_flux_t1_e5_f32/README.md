# noaa_ncei_goes16_seiss_mpsh_l1b_diff_electron_flux_t1_e5_f32

GOES-16 **energetic electron differential flux** at geostationary orbit,
1-s cadence, native float32. It comes from the SEISS Magnetospheric Particle
Sensor High Energy (MPS-HI) Level-1b daily files at NOAA NCEI. The recipe
collects one telescope and one energy band.

## What is collected

| series | source field | unit | sample |
|---|---|---|---|
| `goes16_mpsh_t1_e5_diff_electron_flux_f32` | `DiffElectronFluxes[:,0,4]` (`Telescope-1`, `ElectronEnergyBand-5`) | cm-2 sr-1 s-1 keV-1 | one UTC day, 86,400 float32 |

- **Quantity.** The in-situ differential flux of energetic electrons, measured
  by one of the five MPS-HI electron solid-state telescopes. The band is the
  fifth of ten bands spaced evenly in log energy between 50 keV and 4 MeV.
  Split into ten equal log intervals, band 5 would cover about 0.29-0.45 MeV,
  but the file itself only labels it `ElectronEnergyBand-5`.
- **Representation.**
  - The L1b value is the background-corrected count rate times a per-channel
    calibration factor, so the stream lies close to a quantized count
    lattice.
  - Author probe: within a 60-s window, values stand at near-integer ratios
    of the window minimum, with ~1e-4 jitter. On 2023-07-15 the values are
    multiples of ~5.594; on 2020-06-01 they step by k/21. The lattice step
    changes with flux level and with calibration updates.
  - The flux spans about two orders of magnitude, driven by substorm
    injections, local-time modulation, storms and dropouts. Quiet intervals
    reach zero counts.
  - The stored float32 words are written unchanged.
- **Why telescope 1, band 5.**
  - One representative channel is emitted instead of 50 sibling streams.
  - Telescopes 2-5 in the same band are symmetric siblings that look in
    other directions. The MPS-HI ReadMe says telescope 1 has the steadiest,
    near-unity inter-telescope scale factors.
  - Band 5 sits mid-spectrum. Bands 1-3 are high and rarely zero. Band 8 is
    often more than 80% zero, and bands 9-10 carry negative
    background-subtracted values.
- **Scope.**
  - Every 10th UTC day from 2018-01-01 to 2025-04-04: 266 rule dates. One of
    them, 2019-07-25, is not in the archive, which leaves 265 days. No
    substitute day is taken.
  - The archive runs from 2017-12-16 to 2025-04-07, when GOES-16 left
    GOES-East. The rule was fixed before looking at the data. It covers solar
    minimum (2018-2020) and the solar-cycle-25 maximum (2023-2025).
  - GOES-16 only.
- **Realized output.** 264 samples × 345,600 B = 91,238,400 B (at most
  265 × 345,600 B = 91,584,000 B; the day policy dropped 2019-02-25).
- **Excluded:**
  - the other 49 telescope/band channels;
  - uncertainties, DQFs, the integral channel, protons, dosimeters and
    housekeeping;
  - the `seis-l1b-mpsh_science` reprocessing, which covers 2017 only;
  - GOES-17, 18 and 19.

## Download: byte ranges, not whole files

The daily files are 30.8-51.2 MB each, 11.53 GB for the 265 days.
`DiffElectronFluxes` is only about 11.5 MB of each file, in 43 chunks
interleaved with other variables. Probes on 2018, 2020, 2023 and 2025 files
show that all the HDF5 metadata used here sits in the first ~160 KB and the
last ~20 KB. `download.sh` therefore fetches:

1. per file, a 256 KiB head and a 64 KiB tail. The tail's `Content-Range`
   must name the pinned file size. A day whose metadata does not fit gets a
   4 MiB / 1 MiB tier instead.
2. the exact stored byte range of each `DiffElectronFluxes` chunk, plus any
   label or `product_time` chunk outside the head and tail. These ranges are
   read from the chunk B-tree in the head.

The estimated total is about 3.1 GB, under the driver's 5 GB cap. Each piece
is written to `<piece>.part` and promoted only at its exact length. Pieces
are at most 4 MiB, so an incomplete piece is discarded and re-requested on
the next pass; this replaces `curl -C -`. curl runs with `--speed-limit` /
`--speed-time` and no `--max-time`.

`download.sh` then decodes every day completely.
`downloads/<id>/observed_sha256.tsv` records the piece count, piece bytes
and a SHA-256 over the offset-tagged pieces, plus the payload SHA-256.

`files.tsv` pins, for each day, the date, filename, `Content-Length` and
listing timestamp. `download.sh` fails if a file is no longer listed or its
timestamp has changed, which means it was regenerated.

## Decode

- Reader: `scripts/h5lite.py`, pure stdlib, copied unchanged from the SGPS
  recipe (sha256 `f4ad5f14…`).
- Superblock v0 is used in the 2018-2020 reprocessed files, v2 in the
  near-real-time files.
- Pieces are pasted into a zero image of the pinned size. Every inflated
  chunk and both B-tree leaf nodes must lie inside fetched bytes. All v2
  metadata is checked with lookup3 checksums, so a read of unfetched bytes
  fails and is never read as zeros.

Build (`scripts/mpsh_e5.py`):

1. Resolve `DiffElectronFluxes` by link name. Require:
   - shape (86400,5,10) and the exact LE float32 datatype;
   - filters exactly `[shuffle(4), deflate]`;
   - chunk dims (2048,5,10,4) and 43 chunks tiling the rows with filter
     mask 0;
   - attributes `units`, `long_name`, `_FillValue`=-9.999999848243207e+30
     and `valid_range`;
   - `_Netcdf4Coordinates` = [3,0,1], that is, dimensions time, telescope,
     band, whenever the attribute is present. This optional netCDF-C hint
     is missing from all three variables in the 15 selected files from
     2020-12-26 to 2021-05-15 (written in early 2021). For those files the
     axis order is pinned by the shape (86400, 5, 10), whose telescope and
     band extents differ, and by the labels in step 2.
2. Check that `direction_label[0]` = `Telescope-1` (dims [0,6]) and
   `energy_electron_label[4]` = `ElectronEnergyBand-5` (dims [1,7]). This
   fixes the index order [time, telescope, band].
3. Inflate each chunk to exactly 409,600 B, un-shuffle it at element size 4,
   and take 32-bit element 4 of each 50-element row.
4. Run the global checks: `dataset_name`, `platform_ID=G16`,
   `orbital_slot=GOES-East`, license, institution, title and
   `time_coverage_start`. `product_time` granule starts must be non-decreasing
   and inside the UTC day (a repeated granule start is tolerated: on
   2018-11-27 a short granule at 64410 s is followed by the full one, giving
   2881 rows; the flux variable still has exactly 86,400 rows).

Verify (`scripts/verify_mpsh_e5.py`):

- reassembles the pieces with its own code;
- resolves links through the creation-order index;
- re-checks the labels and dimension ids;
- gathers element 4 straight from the four shuffled byte lanes, without a
  full un-shuffle;
- recounts fill, NaN, zero and negative values by bit pattern;
- re-applies the day policy, byte-compares every sample, and checks the
  index, `ingest_stats.json` and manifest counts.

Self-test (`scripts/selftest_mpsh_e5.py`):

- builds synthetic superblock-v0 and v2 files with the real structures:
  rank-3 float32 with 4-dimension chunk keys, a decoy variable with the same
  layout, labels and `product_time`. All metadata is written after the data;
- emulates curl against the range planner. The tail must escalate from tier
  0 to tier 1 and every chunk must then be requested separately;
- checks that build and verify return element 4 exactly;
- checks rejection of: a missing, corrupted or short piece; a bad
  `Content-Range`; unresolvable metadata; a wrong date, filename, license or
  platform; big-endian or shuffle-2 variants; a truncated or missing chunk; a
  missing variable; a wrong `_FillValue`; swapped band labels; a swapped
  dimension order; a bad `product_time`; and corrupted checksummed blocks;
- runs before download checks, build and verify.

The author probes decoded byte-identically through both link indexes and the
verifier on five real days: 2018-01-01, 2020-06-01, 2023-07-15, 2025-04-01
and 2025-04-04.

## Missing values

- `_FillValue` (word `0xF2FC6F7C`) marks missing seconds. A missing second is
  a whole fill row across all channels. Fill is kept in place, so samples
  stay aligned to the UTC second. NaN would be kept bit-exactly.
- Probes had 0, 178, 556 and 824 fill seconds per day.
- The screener suggested dropping any day that contains fill. That would
  discard 112 of the 264 kept days (42%), so the recipe follows the accepted
  XRS and SGPS siblings instead: fill stays in place, and a day is dropped if
  - more than 10% of its values are fill or NaN, or
  - it has fewer than 1,000 distinct valid values.
- Realized: 264 of 265 days kept. 2019-02-25 was dropped (16.5% fill).
  The kept days hold 44,837 fill words (0.20% of values) on 112 days, at most
  6.74% on one day; 152 days have no fill. No NaN, no negatives,
  461,931 zeros (2.0%).
- No value is patched. Zeros and any negatives are native and kept. Index
  `min`, `max` and `distinct_valid` exclude fill and NaN and are computed
  from the stored float32 words.

## Breadth pre-check

An early Strict v2 gate ran on four full probe days (2018-01-01, 2020-06-01,
2023-07-15, 2025-04-01) and gave verdict **OK**:

- nearest family `nd:h1_psi_r` at fdist 0.31, then
  `tr_ood:acoustic_maze_pressure_f32` at 0.35;
- best_bf 1.57, top op `zl.sparse_num`, production gap -3.05%;
- no clones, fill or interleave warnings.

The accepted `noaa_goes16_xrs_1s_flux_f32`, from the same server and also a
1-s daily f32 series, is not among the nearest neighbours.

The Strict v2 gate on the full 264-day build (`zlsim.py gate`, 2026-12-24)
also gave verdict **OK**, with a closer feature neighbour than the probe:

- nearest `local:opensky_states:opensky_heading_deg` at fdist 0.068
  (d_bf 0.126, c_top3 0.173, gap -11.5%), then `opensky_velocity_mps` at
  0.077 (d_bf 0.20); not clones, because d_bf and c_top3 are well above the
  0.05/0.10 thresholds;
- best_bf 1.513, top op `zl.sparse_num`, production geomean 1.531, gap
  -0.58% (production parity);
- mode share 10.8%; no redundant series, sibling clones, fill or interleave
  warnings. XRS is not among the nearest neighbours.

## Source and license

- U.S. Government work (NOAA/NESDIS; 17 U.S.C. 105).
- In-file globals: `license = "Unclassified data."`,
  `institution = "DOC/NOAA/NESDIS> ..."`.
- NCEI ISO record `gov.noaa.ncei.swx:seis-l1b-mpsh-goesr`, fetched
  2026-12-24. It contains only:
  - a citation request;
  - the NCEI liability disclaimer;
  - a provisional-maturity no-warranty `useLimitation`.

  There is no use restriction.
- Cite: *GOES-R SEISS MPS-HI L1b Data in Daily Aggregations*, NOAA National
  Centers for Environmental Information.

## Files

- `files.tsv`: the pinned inventory.
- `discover.sh`: maintainer tool that rebuilds the inventory from the
  listings plus HEAD requests. It fetches metadata only.
- `download.sh`, `build.sh`, `verify.sh`.
- `scripts/mpsh_e5.py`, `scripts/verify_mpsh_e5.py`,
  `scripts/selftest_mpsh_e5.py`, `scripts/h5lite.py`.
