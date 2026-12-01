# NGSIM freeway vehicle trajectory Global X/Y float64: development report

## Outcome

I accepted `dot_ngsim_freeway_vehicle_trajectory_xy_f64`. It covers the whole freeway part of the FHWA Next Generation Simulation (NGSIM) vehicle trajectory table. Each vehicle passage on southbound US-101 (Los Angeles, 2005-06-15) and eastbound I-80 (Emeryville, 2005-04-13) becomes one interleaved `Global_X, Global_Y` float64 track: California State Plane coordinates in US survey feet, at 10 Hz.

Novelty is `new_source`. NGSIM and data.transportation.gov were absent from the local corpus, the registry, the ledger and downstream. However, the 64-bit `trajectory_positions` modality already holds vehicle ECEF poses (`comma2k19_global_pose_ecef_positions_f64`), vessel GNSS tracks (`noaa_dcdb_csb_vessel_track_lonlat_f64`) and bike-trip coordinates. The card's `new_modality` label was an overclaim. What this family adds:
- microscopic freeway traffic transcribed from video;
- projected feet on a 0.001 ft decimal lattice, with large datum offsets;
- car-following and lane-change kinematics.

Measured breadth (zlsim) is OK; the nearest family is downstream `natural_earth_10m_geometry_f64` at distance 0.1054.

## Source and rights

- Source: US DOT ITS DataHub, Socrata view `8ect-6jqj` on data.transportation.gov, *Next Generation Simulation (NGSIM) Vehicle Trajectories and Supporting Data*, DOI 10.21949/1504477.
- Access: anonymous SODA 2.1 CSV endpoint with source-side projection `:id, vehicle_id, frame_id, global_time, global_x, global_y`. Paging is keyset on `(vehicle_id, global_time, :id)`, 50,000 rows per page.
- Pinning:
  - view `rowsUpdatedAt` 1535394233 (2018-08-27);
  - server row counts: us-101 4,802,933, i-80 4,566,387;
  - exact-duplicate counts: us-101 704,000, i-80 0;
  - per-site X/Y ranges;
  - per-page SHA-256 values recorded in `download_manifest.tsv` after download.
- License: CC BY-SA 3.0 Unported. The view metadata declares `"licenseId": "CC_30_BY_SA"`, provenance `official` and Common Core Rights `public`. The license is declared on the exact view the rows come from. `download.sh` fails if the license id or the update stamp changes. Attribution and share-alike terms are recorded in the manifest and README.
- Privacy: vehicles are anonymous numeric transcription IDs. No plates, images or personal attributes are fetched.

## Shape and conversion

- Natural record: one continuous vehicle passage. That is a maximal run of one `vehicle_id` in which `global_time` advances by exactly 100 ms and `frame_id` by exactly 1.
  - IDs are reused across the three 15-minute periods of each site; the source documents this as "REPEATS ARE NOT ASSOCIATED".
  - Splits: 5,846 were new vehicle IDs and 5,931 were joint jumps in time and frame. There were no time-only or frame-only gaps.
- Values: `float()` of the published decimal text (correctly rounded binary64), written as little-endian `<d` pairs `x0, y0, x1, y1, ...`. There is no re-centring, offset, unit change or reprojection.
- Duplicates: the Socrata copy of US-101 holds one block of 704,000 rows that are exact duplicates in the projected columns (vehicles 341-1656). Build drops them against the pinned count. A conflicting duplicate key is fatal.
- Drop rules: passages under 100 frames and passages with a constant axis are dropped. Neither rule removed anything; the shortest passage has 160 frames.
- Exclusions: the arterial sites Lankershim and Peachtree are not fetched. Peachtree also has a non-epoch `global_time` and a Georgia state-plane zone.
- Width: published values have about 10 significant digits. Only 0.45% round-trip through float32, and as milli-foot integers they exceed the int32 range. float64 is therefore the honest width.

## Accepted output

| site | rows fetched | exact dups dropped | passages | frames min / median / max | values |
|---|---|---|---|---|---|
| us-101 | 4,802,933 | 704,000 | 6,101 | 160 / 650 / 1,328 | 8,197,866 |
| i-80 | 4,566,387 | 0 | 5,678 | 203 / 728 / 2,434 | 9,132,774 |
| total | 9,369,320 | 704,000 | **11,779** | median 1,372 values per sample | **17,330,640** |

- Primary bytes: 138,645,120. The download was 734,264,423 bytes of CSV across 189 pages.
- Sample sizes run from 320 to 4,868 values.
- Value ranges:
  - US-101: X 6,451,063.948 to 6,452,740.916; Y 1,871,874.94 to 1,873,411.659.
  - I-80: X 6,042,586.985 to 6,042,910.873; Y 2,133,039.613 to 2,134,845.191.
- Build took 16 s; independent verify took 31 s.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/dot_ngsim_freeway_vehicle_trajectory_xy_f64` passed with no warnings.
- **verify.sh:** I re-ran it; `verify ok` with the same per-site counts.
- **Locality:** a grep of `build.sh`, `verify.sh`, `build_tracks.py` and `verify_tracks.py` found no network access.
- **Bytes:** I read 300+ random samples with `struct`.
  - Of 420,474 values, 0 are off the 0.001 ft lattice and 1,872 round-trip float32.
  - X exponent field is 1045 in both sites.
  - Per-step speeds have medians of 18-56 ft/s and maxima of about 45-75 ft/s, with stop-and-go zero-speed runs in congestion.
  - About 49% of second differences are within ±1 mft. This matches the known NGVIDEO piecewise-constant-velocity signature, which is a source property.
- **Near-duplicates:** I indexed all 8,665,320 (x, y) pairs.
  - 3.9% of distinct positions recur across samples. The cause is different vehicles at different speeds hitting the same quantized lane-path positions at about 5 ft/s.
  - No sample pair shares more than 140 points, and no shared consecutive run is longer than 28 frames. There are no duplicated trajectories; verify also rejects identical payloads.
- **Segmentation:** every gap between same-ID passages is at least 3 min. The gaps cluster at the period offsets (about 13-17, 31-34, 57-61 and 72-77 min), confirming ID reuse rather than tracking gaps.
- **Scope:** start times span 07:49-08:35 PDT for US-101, and 16:00-16:15 plus 17:00-17:30 for I-80, matching the claimed periods.
- **Rights:** I read the local view metadata and re-probed it live. Both give `CC_30_BY_SA` with `rowsUpdatedAt` 1535394233. No credentials appear in any script.
- **Novelty:** I ran `novelty.py --url`, `--terms` (NGSIM, NGVIDEO, 8ect-6jqj, state plane, trajectory), `--type trajectory_positions` and `--vocabulary`. The only hits are this staging recipe and the existing trajectory families named above.
- **Homogeneity:** both sites share the instrument and process, the unit (ft), the 0.001 ft lattice and the freeway regime. They differ only in datum offset: X is in the same binade, I-80 Y is one binade higher, and the magnitude ratio is at most 1.14. The README discloses this.
  - The Socrata column text says "CA State Plane III" for both sites, although the US-101 magnitudes suggest zone V. The manifest quotes the source verbatim and discloses the magnitude difference; this does not affect the unit or the lattice.
