# MAVEN STATIC L2 direct events: per-ion-event TT2000 epochs (int64)

One primary series, `event_epoch_tt2000_i64`, holds the native
`CDF_TIME_TT2000` time tag of every ion direct event telemetered by the MAVEN
STATIC instrument on one UTC day. It is stored as little-endian int64, one
sample per daily file.

| | |
|---|---|
| Source | NASA SPDF CDAWeb `mvn_sta_l2_d6-events`, read from the public HelioCloud bucket `gov-nasa-hdrl-data1` (anonymous S3 HTTPS) |
| PDS collection | `urn:nasa:pds:maven.static.c:data.d6_events`, "MAVEN STATIC Raw Event Data Collection", doi:10.17189/1517756 |
| License | CC0-1.0 (NASA Science Data license; DataCite rightsList `cc0-1.0` plus a US Government work statement) |
| Scope | 106 pinned days, 2015-01-01..2025-12-31, v02, latest rNN revision; 420,021,664 bytes downloaded |
| Output | 106 samples, 20,313,070 int64 values, 162,504,560 bytes (median 193,601 events/day, min 64,594, max 306,408; 0 dropped days, 0 ties) |
| Tooling | pure-stdlib Python; CDF v3 reader `scripts/cdf3.py`, reused from the accepted `cdaweb_msl_rad_l2_let_neutral_histogram_f64` |

## What the values are

STATIC is the electrostatic analyzer and time-of-flight ion mass spectrometer
on MAVEN at Mars. APID d6 is its **direct-event** telemetry. Each record is
one ion that triggered the TOF analyzer, carrying its TDC words (`tdc_1..4`),
`event_code`, `cyclestep` and `energy`. The L2 product attaches a time tag to
each event, and `epoch` is that time tag:

- `FIELDNAM 'TT2000'`, `UNITS 'nanosec'`, `MONOTON 'INCREASE'`
- one value per event (`num_dists` = MaxRec+1)

The epoch is therefore the per-event measurement axis of an event list, in the
same way as photon arrival times in an X-ray or gamma-ray event file or
event-camera timestamps. It is not an alignment helper for binned data: the
binned STATIC products (APIDs c0-cf and d0-db) are separate files and are not
used here.

The values run from about 4.7e17 (2015) to 8.1e17 (2025) ns, so they use the
upper bytes of the int64. Exactly, they span 473,346,458,975,504,128 ..
814,016,977,701,080,320 ns. They are strictly increasing in all 106 emitted
days, with no ties.

The value grid is the float64 ulp of the nanosecond value (see below):

- multiples of **64 ns** for the 32 samples 20150101..20180305, whose values
  all lie below 2^59 = 576,460,752,303,423,488 ns (before 2018-04-04);
- multiples of **128 ns** for the 74 samples from 20180410 on.

No sample straddles 2^59. `verify.sh` checks the grid of every sample (the
lowest set bit of the OR of all values must be 64 or 128 ns according to the
side of 2^59) and compares it with the index field `value_grid_ns`.

### How the time tag is built (honest provenance)

This was measured on 2023-01-02 by comparing `epoch`, `cyclestep`, `time_met`
and `time_unix` event by event:

- STATIC sweeps its energy/deflection table in 1,024 steps per 4 s
  accumulation, so one step lasts 3.90625 ms.
- The L2 software stamps each event at
  `accumulation time + cyclestep x 3.90625 ms + k x (3.90625 ms / 64)`,
  where `k` is the event's index among the events of that step. The probe day
  never had more than 32 events in one step.
- That time is taken through the SPICE SCLK and leapseconds kernels to Unix
  time (float64, also stored as `time_unix`), then to TT2000. The
  nanosecond value passes through float64, so it lands on the float64 ulp
  grid: 64 ns below 2^59 ns, 128 ns above.

Consequences:

- **Within a step the delta is one sub-step**: 61,056 ns alternating with
  60,992 ns in the 64 ns era, or with 60,928 ns in the 128 ns era. That is
  one 1/64-step increment (61,035.16 ns) after the SCLK conversion and
  float64-ulp rounding. The sub-step share of consecutive deltas has a
  median of 82% across the 106 samples (range 39-90%).
- The other deltas are whole-step jumps (about 3.9, 7.8, 11.7 ms ..., less
  the in-step offset) and multi-ms to multi-s gaps at accumulation boundaries
  and from telemetry sampling. The probe day had 1,112 distinct deltas.
- **The 1/64-step spacing within a step is assigned by the software. It is
  not a sub-millisecond measurement of arrival time.** The measured timing
  content is the accumulation time, the sweep step (3.9 ms resolution), and
  the order and count of events in each step. Event density follows the
  plasma environment along the orbit, which shows in the per-day value count
  and in the gap structure.

**Homogeneity across the grid change.** The switch from a 64 ns to a 128 ns
grid in April 2018 is a float64 rounding artifact of the same L2 software:
the TT2000 value crosses 2^59, so the spacing of representable doubles
doubles. The 3.90625 ms / 64 sub-step, the step and accumulation structure
and the generation process do not change. It is not a different instrument
tick or a different product, so all 106 days form one series.

The series is still the archive's pinned, machine-facing time variable, the
one CDAWeb and PDS tools index on, at its native width. Every event of every
emitted day is checked to agree with `round(time_unix*1e9)` + the TT2000
leap-second offset to within ±512 ns.

The float64 siblings (`time_met`, `time_unix`, `time_ephemeris`) carry the
same fact in another representation and are **not** emitted. Neither are
`tdc_*`, `event_code`, `cyclestep` and `energy`: they are other quantities,
outside the scope of this recipe.

## Selection (`discover.sh` → `scripts/discover.py` → `sources.tsv`)

The listing below was taken on 2026-12-20 with S3 ListObjectsV2 and
continuation tokens (4 pages):

- 3,885 keys `YYYY/MM/mvn_sta_l2_d6-events_YYYYMMDD_v02_rNN.cdf`
- all of them v02, with exactly one rNN per day
- from 2014-10-14 to 2025-12

The selection rule:

1. Keep the latest rNN per day. Any key that is not v02 is an error.
2. Keep days 2015-01-01..2025-12-31: whole science-phase years, without the
   2014 transition months. That leaves 3,830 days.
3. Keep files of at least 1,000,000 bytes (about 48k events) so that
   near-empty telemetry days do not drive the median. That leaves 3,809
   days.
4. Take every 36th day, starting from index 0. That gives 106 days: 10 per
   year, except 8 in 2022 and 9 in 2023 and in 2025.

`sources.tsv` pins each day's key, revision, size, single-part S3 ETag (MD5)
and LastModified. Its SHA-256 is checked by `download.sh`.

## Scripts

- **`download.sh`**
  - Runs the self-test.
  - Checks the `sources.tsv` SHA-256.
  - Fetches the NASA license page and requires its CC0 sentence.
  - Fetches the DataCite JSON for 10.17189/1517756 and requires the title,
    the PDS collection URN and `cc0-1.0`.
  - Runs a one-byte liveness GET.
  - Downloads each day with resumable curl into `.part`
    (`-C -`, `--speed-limit 1024 --speed-time 120`, no `--max-time`), then
    requires the size, the MD5 and `maven_d6.py validate`.
  - The validate step requires:
    - an uncompressed CDF v3 in network encoding;
    - Logical_source / Logical_file_id matching the file day and v02;
    - Project MAVEN, `Rules_of_use` pinned, `apid` = d6;
    - `epoch` scalar TT2000 with no CPR/CVVR, and count = MaxRec+1 =
      `num_dists`.
  - Validate exit code 2 (the day decodes but the record policy will drop it)
    keeps the file. build and verify then record the drop.
- **`build.sh`**
  - Runs `scripts/maven_d6.py build`, which walks CDR → GDR → zVDR chain →
    `epoch` VDR → VXR tree (VXRnext chain and nested VXRs) → raw VVR leaves.
  - Unpacks `>q` and writes `<q` to
    `samples/<id>/event_epoch_tt2000_i64/<YYYYMMDD>.i64`.
  - Writes `samples.jsonl`, including min/max computed from the stored int64,
    `tied_consecutive_epochs` and the source key, plus
    `filtered/<id>/ingest_stats.json`.
- **`verify.sh`**
  - `scripts/verify_samples.py` re-derives every day with its own CDF walker
    (no shared code) and applies the same day policy.
  - It checks byte equality and that drop reasons match, the index fields,
    that there are no stray files, the value grid (64 ns below 2^59 ns,
    128 ns above, no sample straddling 2^59, equal to `value_grid_ns`),
    non-degeneracy (≥ 1,000 values, > 99%
    distinct, ≥ 20 distinct deltas per sample), the floors, the 1 GB cap and
    the manifest totals.
- **`scripts/selftest.py`**
  - Builds synthetic network-encoded d6-shaped CDFs:
    - an epoch over 4 VVRs, through a VXRnext chain and a nested VXR;
    - `time_unix` in 2 GZIP CVVRs.
  - Checks byte-exact decoding on both code paths.
  - Checks 11 rejection cases: compressed epoch, whole-file compression,
    backward step, FILLVAL, time_unix mismatch, day outside its file date,
    too few events, wrong Logical_file_id, changed Rules_of_use, truncated
    file, and the MD5 check.
  - Checks the TT2000 leap-second arithmetic: 2017-01-01T00:00Z =
    536500869184000000.

### Missing-value / day policy (same in build and verify)

A day produces no sample if:

- the epoch contains its FILLVAL (int64 min);
- any value lies outside [VALIDMIN, VALIDMAX];
- there is any backward step;
- the first or last value falls outside the file's UTC day ±300 s;
- any event disagrees with `time_unix` by more than 512 ns after the
  leap-second offset;
- the day has fewer than 1,000 events.

Ties are kept and counted. Values are never sorted, deduplicated or
modified. There is no event-level filtering on `quality_flag` or `valid`:
those flags describe the instrument mode, not whether the time tag is valid.

## Novelty and nearest families

- No MAVEN STATIC recipe exists. The only MAVEN recipes are
  `pds_ppi_maven_rose_tnf_carrier_frequency_observable_f64` (radio tracking)
  and `nasa_pds_maven_ngims_l1b_neutral_counts_u32`.
- Nearby event-time families:
  - `fermi_gbm_tte_nai_photon_arrival_times_f64` (photon event list, float64)
  - `hf_edged_uslam_davis346_event_timestamps_u64`
  - `google_clusterdata2011_task_events_time_us_u64`
  - the lidar GPS-time f64 families
- Novelty kind: **new source** (ion-analyzer direct events), not a new
  modality.
- Strict v2 on the full 106-sample build:
  - verdict **STRONG**, no redundant series, no sibling clones;
  - best_bf 31.07 (top op `zl.delta_int`), production gap −9.27%;
  - nearest family (local) `dc_lidar_2015_gps_time_f64` at fdist 0.580
    (d_bf 0.22), then the SHOALS GPS-time family (fdist 0.588 local /
    0.625 OOD) and the HiSPARC trigger timestamps (fdist 0.72), all far
    above the 0.15 clone threshold. The nearest families are other
    timestamp axes: this is an event-time family in a different regime
    (spacecraft ion direct events at Mars).

## Risks a reviewer should weigh

- **Derivation.** The sub-step spacing is software-assigned (see above). The
  stream is the archive's own time variable, not a local remap, but its fine
  structure is a deterministic lattice.
- **Rights wording.** The file's own `Rules_of_use` reads "Open Data for
  Scientific Use". It is not a license and not a restrictive notice. The CC0
  grant comes from the NASA SMD license page and the DataCite record of the
  PDS collection that holds this product: same product name, and the files
  carry PDS_* attributes. The CDAWeb NotesM page timed out from the authoring
  host, so the CDAWeb → PDS mapping rests on the product name, the in-file
  PDS attributes and the DataCite description ("raw event data derived from
  APID d6").
- **In-file metadata.** `Data_version` reads '0' and `Generation_date`
  reads 2014-04-28 (a template date) in every probed file. The file names
  carry v02/rNN, and Logical_file_id carries v02.
