# usdot_dcm_portland_i205_loop_20s_volume_speed_u8

Raw 20-second **vehicle counts** and 20-second **speed-trap mean speeds**
(integer mph) from the ODOT ATMS dual-loop detectors in the mainline lanes of
I-205 NB/SB in Portland, Oregon. The source is the USDOT ITS JPO Data Capture &
Management "Portland, Oregon Test Data Set Freeway Loop Detector Data"
(data.transportation.gov Socrata view `6bhp-rgk2`, CC BY-SA 3.0,
doi:10.21949/1504472). It covers 61 Pacific days, 2011-09-15 to 2011-11-14.

Each recipe series has one sample per detector and America/Los_Angeles
calendar day, stored as `uint8` in time order:

| series | source column | kept rows |
|---|---|---|
| `i205_mainline_loop_20s_volume_u8` | `volume` (vehicles / 20 s / lane) | status 2, volume non-empty |
| `i205_mainline_loop_20s_speed_mph_u8` | `speed` (mph) | status 2, speed non-empty and > 0 |

## Source and licence

- View metadata: <https://data.transportation.gov/api/views/6bhp-rgk2.json>.
  It contains `"licenseId": "CC_30_BY_SA"` and `"license": {"name": "Creative
  Commons Attribution | Share Alike 3.0 Unported", "termsLink":
  "http://creativecommons.org/licenses/by-sa/3.0/legalcode"}`. The
  `metadata/v1/6bhp-rgk2` endpoint gives the same licence. download.sh checks
  it again on every run, along with `rowsUpdatedAt` 1506636310 (2017-09-28; the
  table is frozen).
- Citation: Portland State University (2012), Oregon Test Data Set Freeway
  Loop Detector Data, ITS DataHub via data.transportation.gov,
  doi:10.21949/1504472. Attribution: USDOT ITS JPO.
- Share-alike: redistributed adaptations must carry CC BY-SA 3.0 or a
  compatible licence.
- The attached 2013 metadata document (`Portland_Metadata_documentation_1_.doc`)
  still describes the retired RDE registration terms. The current ITS DataHub
  publication carries the CC BY-SA licence above. The accepted Seattle DCM
  recipe (`usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16`) relies on the
  same basis.
- Column semantics come from the view and the documentation. `starttime` is
  the start of the 20-s interval, in UTC on the API. `volume` is the 20-second
  count. `speed` is the 20-second average speed, measured by speed-trap
  (dual-loop) detectors, in mph. `status` is the ODOT ATMS failure-management
  status: 0 Inhibited, 1 Disabled, 2 OK, 3 Suspect, 4 Soft failed, 5 Hard
  failed.

## Scope

- The table holds 69 detectors with exactly 259,540 rows each (17.9 M rows),
  from 2011-09-15T07:00Z to 2011-11-15T07:59:40Z. A full grid would be 263,700
  rows. The 4,160 missing rows are system-wide outages that appear in every
  detector.
- **Kept detectors**: the 52 detectors whose speed is ever non-zero. These are
  the dual-loop speed traps, one per mainline lane. The other 17 never report
  speed. In the ID layout, each of them follows a station's group of 3-4
  speed-trap IDs (e.g. 1345-1348 then 1350), which matches the documented
  PORTAL convention of mainline stations plus one on-ramp loop each. The
  PORTAL Detectors file with `detectorclass` (1 mainline, 5 on-ramp) is not
  published on data.transportation.gov, so this classification is inferred,
  not read from a file. The on-ramp loops are a separate regime: metered ramp
  flow, status-2 rows with volume 0 (no mainline status-2 row in the probes
  had volume 0), no
  speed, and one loop (1952) that is dead for the whole period. They are not
  downloaded.
- **Excluded detector 1385** (I-205 mainline, downloaded and reported in
  build_stats but not emitted): the probe of its full export shows volume
  chatter of 25-82 vehicles per 20 s on 1,103 status-3 rows. It also shows a
  status-3 share of 5-67 % per day, 952 status-2 rows with speed 0, and about
  24,500 status-2 speeds below 15 mph, including on uncongested weekend days.
  This is where the table's volume maximum of 82 comes from. The generic QC
  would also reject 52 of its 61 days.
- The download is about 62 MB of gzip CSV, 52 detectors × about 1.2 MB.
  The expected output is up to 51 × 61 = 3,111 detector-days per series, with
  about 1,700-4,300 values per sample.

## Missing values and the status rule

The probe (detector 1346, 2011-10-04) shows the key fact. On mainline
detectors, every status-2 row has volume ≥ 1 and a speed. Every status-0
("Inhibited") row has volume 0 or empty and no speed. Status-0 rows cluster
at night, but they also alternate one-for-one with 8-10-vehicle OK intervals
during the 07:30 morning peak. So a status-0 volume of 0 is a missed-poll fill,
not a count, and true zero-traffic intervals cannot be told apart from it.
The recipe therefore keeps **only status-2 rows** for both series:

- volume: status 2 and a non-empty value. Zeros are rare in the kept stream,
  and gaps in time are not marked.
- speed: status 2, a non-empty value, and speed > 0. A speed of 0 with vehicles
  counted is a failed speed-trap pairing.
- Status 3 ("Suspect") rows are dropped. They hold the chatter on 1385 and
  isolated single-vehicle readings such as volume 1 with speed 94. Status
  1/4/5 rows are dropped as well.

**Detector-day QC** uses thresholds pinned in `scripts/pins.py`. A day is
dropped if rows with status 1/3/4/5 exceed 10 % of the day's rows, if fewer
than 1,000 values are kept, if the most common value covers 80 % or more, or if
there are fewer than 6 distinct values for volume (20 for speed). A speed
sample is written only for detector-days whose volume sample is kept. Every
rejection is listed in `filtered/<id>/build_stats.json`.

Days are split on the America/Los_Angeles calendar. PDT (UTC-7) applies before
2011-11-06 09:00 UTC and PST (UTC-8) from then on, so 2011-11-06 has 4,500
intervals.

## Pipeline

1. **download.sh** fetches the view JSON and checks the licence, the identity,
   `rowsUpdatedAt` and the columns. Then, for each of the 52 speed-trap
   detectors, it requests one projected SODA CSV query with
   `Accept-Encoding: gzip`:
   `resource/6bhp-rgk2.csv?$select=detectorid,starttime,volume,speed,status&$where=detectorid=N&$order=starttime&$limit=300000`.
   The response goes to `det_N.csv.gz`, with stall detection and no
   `--max-time`. Each export is accepted only if it has the exact header,
   exactly 259,540 rows (Socrata can truncate with HTTP 200), a single
   detector, strictly increasing starttimes on the 20-s grid within the
   period, and integer ranges. Otherwise it is retried up to 4 times. SHA-256
   values go to `SHA256SUMS`.
2. **build.sh** runs `scripts/selftest.py`. The self-test checks the local-day
   arithmetic against zoneinfo on all 263,700 stamps (with the 4,500-stamp DST
   day), checks the keep rules on a synthetic export, and checks that dlcheck
   rejects truncated and malformed files. build.sh then runs
   `scripts/build.py`, which writes `samples/<id>/<series>/<YYYYMMDD>_det<N>.bin`,
   `index/<id>/samples.jsonl` (min/max from the stored bytes, sha256) and
   `filtered/<id>/build_stats.json`.
3. **verify.sh** re-derives every sample independently with `csv`,
   `datetime` + `zoneinfo` and a re-written QC, and requires the identical kept
   set and bytes. It also checks the index schema, sizes, sha256, min/max,
   per-sample and per-series non-degeneracy, stray files and the manifest
   totals. `--quick` skips the re-derivation.

## Realized output (build of 2026-12-23)

- Download: 52 exports, 60.2 MB in total. Every export passed the exact
  259,540-row check.
- Each series has 2,014 detector-day samples out of a possible 3,111
  (51 detectors × 61 days):
  - volume: 6,702,104 bytes
  - speed: 6,701,217 bytes
  - sample lengths: 1,058-4,059 values, median about 3,472
- Rejected detector-days, from `build_stats.json`:
  - 827 had more than 10 % of rows with status 1/3/4/5. All of these were
    status 3; status 1/4/5 never occurs in the kept detectors.
  - 270 kept fewer than 1,000 values. Most of these come from detectors
    1949-1951, which are status 0 for about 97 % of the period, and from
    1730-1732.
  - Detectors 1348, 1361, 1369, 1371 and 1411 have more than 10 % status-3
    rows on every day, so they contribute nothing.
  - 2 speed-only rejections.
- Stored value ranges:
  - volume: 1..17, 17 distinct values, mode share 0.115. Detector 1809's
    source maximum of 54 is on non-OK rows and is not kept.
  - speed: 1..107 mph, 106 distinct values, mode share 0.070. Values of
    95 mph or more make up at most 0.22 % of any single detector's speeds,
    and they are spread across detectors. They are kept as published.
- The speed series is about as long as the volume series: nearly every
  status-2 row has a speed above 0.
- verify.sh re-derived all 4,028 samples byte-identically.
- `tools/autocollect/gate.py` passed with no warnings.

## Novelty and caveats

- Nearest local families:
  - `usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16` is a different DCM test
    set (Seattle I-5) and a different quantity: occupancy scan counts, u16.
  - `webtris_midas_motorway_15min_avg_speed_mph_u8` holds 15-minute UK site
    means.
  - `madrid_urb_traffic_detector_15min_intensity_u16` holds 15-minute urban
    flow in veh/h.
  - `digitraffic_tms_lamraw_vehicle_speed_u8` (per-vehicle spot speeds) was
    rejected as a Strict v2 clone.
- The speed series is the more likely Strict v2 clone. If the gate flags it as
  redundant, the recipe should ship volume alone.
- Occupancy is deliberately not fetched: it would be the sibling of the
  Seattle scan-count family. The Portland arterial table (`bagt-569v`) is a
  different regime and is not mixed in.
- The volume stream excludes zero-traffic intervals by construction (see
  above). It is the sequence of counts of OK intervals, not a gap-free
  20-second grid.
