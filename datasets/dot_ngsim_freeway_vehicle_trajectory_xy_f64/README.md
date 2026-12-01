# US DOT NGSIM freeway vehicle trajectories: Global X/Y passage tracks (float64)

FHWA's Next Generation Simulation (NGSIM) program recorded freeway traffic in 2005
with synchronized overhead video cameras. Its NGVIDEO software transcribed the
position of every vehicle in the study section every 0.1 s. This recipe collects
the published **Global_X / Global_Y** state-plane coordinates for the two freeway
sites:

| site | location, date | periods | server rows | exact duplicate rows |
|---|---|---|---|---|
| `us-101` | southbound US-101 (Hollywood Fwy), Los Angeles, 2005-06-15 | 07:50-08:05, 08:05-08:20, 08:20-08:35 | 4,802,933 | 704,000 |
| `i-80` | eastbound I-80, Emeryville, 2005-04-13 | 16:00-16:15, 17:00-17:15, 17:15-17:30 | 4,566,387 | 0 |

Each primary sample is one **vehicle passage**: a continuous run of one vehicle's
rows, stored as interleaved `x0, y0, x1, y1, ...` little-endian float64 values in
the published units (feet, 0.001 ft print lattice).

## Source and license

- Dataset: *Next Generation Simulation (NGSIM) Vehicle Trajectories and Supporting
  Data*, US DOT ITS DataHub, Socrata view `8ect-6jqj` on data.transportation.gov.
- License: **CC BY-SA 3.0 Unported**. The view metadata
  (`https://data.transportation.gov/api/views/8ect-6jqj.json`) declares
  `"licenseId": "CC_30_BY_SA"` and
  `"license": {"name": "Creative Commons Attribution | Share Alike 3.0 Unported", "termsLink": "http://creativecommons.org/licenses/by-sa/3.0/legalcode"}`.
  `download.sh` re-fetches this JSON and fails if the license id changes.
  Share-alike applies: redistributed adaptations must carry CC BY-SA 3.0 or a
  compatible license.
- Attribution (provider's recommended citation): U.S. Department of
  Transportation Federal Highway Administration. (2016). *Next Generation
  Simulation (NGSIM) Vehicle Trajectories and Supporting Data*. [Dataset].
  Provided by ITS DataHub through Data.transportation.gov.
  http://doi.org/10.21949/1504477. Publisher: US DOT ITS Joint Program Office.

## Acquisition (`download.sh`)

- SODA 2.1 CSV endpoint `https://data.transportation.gov/resource/8ect-6jqj.csv`,
  anonymous, with source-side projection
  `$select=:id,vehicle_id,frame_id,global_time,global_x,global_y`. Only the
  columns needed for segmentation and the payload are fetched; velocity,
  acceleration, headways, lanes, Local_X/Y and the other columns are not.
- **Keyset paging**, not `$offset`: `$order=vehicle_id,global_time,:id`,
  `$limit=50000`. The next page's predicate is
  `(vehicle_id, global_time, :id) > last row`. `(vehicle_id, global_time)` alone
  is *not* unique, because of the US-101 duplicates (see below), so Socrata's row
  identifier `:id` breaks ties. Probe timing was about 13-17 s per page.
- Each page goes to `page_NNNNN.csv.part` and is validated before the rename:
  - the exact header;
  - integer `vehicle_id`, `frame_id` and `global_time`, with `global_time` on the
    100 ms grid;
  - Global_X/Y as plain decimals with at most 3 fractional digits, inside the
    pinned per-site min/max;
  - keys never decreasing, and no repeated `:id` on an equal key.
- Before paging, the live server count must equal the pinned count. Afterwards,
  `check-downloads` rechecks the whole page sequence and the pinned totals, and
  writes a per-page SHA-256 table (`download_manifest.tsv`).
- `rowsUpdatedAt` must still be `1535394233` (2018-08-27). If the table is ever
  reloaded, the recipe fails rather than silently changing.
- Re-runs revalidate stored pages and resume after the last complete one. A
  resume test refetched three pages byte-identically.
- Expected download: about 9.37 M rows × about 75.5 B ≈ **710 MB** of CSV
  (189 pages).

## Build (`build.sh`)

1. Stream the pages, which are already sorted by (vehicle_id, global_time, :id).
2. **Exact duplicates.** The Socrata copy of US-101 contains 704,000
   `(vehicle_id, global_time)` keys that appear twice: vehicles 341-1656,
   global_time 1118848010100-1118848558700, apparently a block loaded twice. A
   server-side group-by over all projected columns shows that every one of them
   is an exact duplicate. Build drops the second copy and requires the drop count
   to be exactly 704,000 (US-101) and 0 (I-80). A repeated key with different
   content is fatal.
3. **Segmentation.** Within one vehicle_id, a new passage starts wherever the
   next row is not exactly +100 ms and +1 frame. Vehicle IDs are reused across
   the three 15-minute periods of each site (the column documentation says
   "REPEATS ARE NOT ASSOCIATED"). In the probe, these reuses show up as
   approximately 840 s time jumps with frame_id going backwards. Split reasons
   are counted in `filtered/<id>/build_stats.json`.
4. **Drop rule.** Passages shorter than **100 frames** (10 s), and passages with
   a constant X or Y, are dropped and counted. Probe passages (US-101, vehicles
   1-32) ran 280-848 frames, so the rule only removes fragments.
5. Write `float(global_x), float(global_y)` per row as `<d` pairs to
   `samples/<id>/ngsim_freeway_global_xy_f64/<site>_veh<vehicle_id>_t<first global_time>.bin`.
   Index rows carry site, vehicle_id, first frame and time, frame count, X/Y
   min/max computed from the stored doubles, and SHA-256.

`verify.sh` re-implements the grouping, dedup and segmentation in its own code.
It rebuilds every sample from integer milli-feet (`n/1000`) and requires:

- identical bytes and exact index fields;
- no extra or missing files, and no two identical payloads;
- the pinned duplicate counts;
- the floors, and manifest totals that match the realized output.

## Scope and homogeneity

- **Included:** both NGSIM *freeway* sites, all three periods each.
- **Excluded:**
  - Lankershim Blvd: a signalised urban arterial, with different dynamics.
  - Peachtree St: an arterial in the Georgia State Plane zone, whose
    `global_time` is not epoch milliseconds (values around 1.16e9).
- The two sites share the instrument and process (NGVIDEO video transcription at
  10 Hz), the unit (feet), the 0.001 ft print lattice and the freeway
  car-following and lane-change regime.
- They differ in absolute offset:
  - X is about 6.451-6.453e6 (US-101) vs 6.0426-6.0429e6 (I-80). Both lie in the
    same binary exponent, [2^22, 2^23).
  - Y is about 1.872-1.873e6 (US-101) vs 2.133-2.135e6 (I-80). US-101 Y lies in
    [2^20, 2^21); I-80 Y is just above 2^21 = 2,097,152, so its exponent is one
    higher and its float64 ulp is twice as large. The decimal lattice is the same.
- This is disclosed rather than hidden. If one offset regime is preferred, the
  US-101 subset alone (6,101 passages, 8.2 M values) clears all floors.

## Realized output (build 2026-11-30)

| site | rows fetched | exact dups dropped | passages | frames min / median / max | values |
|---|---|---|---|---|---|
| `us-101` | 4,802,933 | 704,000 | 6,101 | 160 / 650 / 1,328 | 8,197,866 |
| `i-80` | 4,566,387 | 0 | 5,678 | 203 / 728 / 2,434 | 9,132,774 |
| total | 9,369,320 | 704,000 | **11,779** | median 686 frames (1,372 values) | **17,330,640** |

- Primary bytes: **138,645,120** (17,330,640 × 8).
- Every split coincided with either a new vehicle_id (5,846) or a jump in
  *both* time and frame (5,931). No passage contained a time-only or frame-only
  discontinuity, so no internal gaps were bridged or cut.
- The 100-frame drop rule removed nothing (the shortest passage has 160 frames),
  and no passage had a constant axis. Every fetched non-duplicate row is in the
  output.

## Known source caveats

- NGSIM trajectories are transcribed from video. The literature (e.g.
  Coifman & Li 2017; Montanino & Punzo 2015) documents position jitter, and
  unrealistic speeds and accelerations derived from it. This recipe keeps the
  published positions unchanged; the jitter is part of the source material.
- Global_X/Y are an affine transform of Local_X/Y (lateral and longitudinal
  feet within the section, about 5-7 significant digits). The global field as
  published needs float64: 10 significant digits at 3 decimals, and float32
  round-trips only about 0.1 % of values. Part of the magnitude is datum offset.
  The recipe still emits the published global coordinates verbatim and does not
  re-centre them.
- Local_X/Y, v_Vel, v_Acc, headways, lane, class and IDs are not emitted.

## Files

- `download.sh`: metadata check, server counts, keyset paging, page validation.
- `scripts/ngsim_pages.py`: page, metadata and download-sequence validators.
- `build.sh` → `scripts/build_tracks.py`
- `verify.sh` → `scripts/verify_tracks.py`
