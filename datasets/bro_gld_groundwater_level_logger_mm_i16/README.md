# bro_gld_groundwater_level_logger_mm_i16

Fully assessed hourly groundwater heads from the Dutch Key Register of the
Subsurface (BRO), groundwater level dossiers (GLD). Each sample is one
dossier, meaning one monitoring-well filter tube, emitted as little-endian
int16 millimetres relative to NAP.

- **Licence:** CC0 1.0. Evidence: the data.overheid.nl record "BRO -
  Grondwaterstandonderzoek (GLD) as-is" has license_id
  `http://creativecommons.org/publicdomain/zero/1.0/deed.nl`, and the PDOK
  index record is also CC-0 (fetched 2026-12-20).
- **Source:** `https://publiek.broservices.nl/gm/gld/v1/seriesAsCsv/{broId}`.
  Each response is a pivoted CSV with an epoch-ms timestamp and a value
  column plus a comment column for each observation tier.
- **Kept field:** only column 4, `Beoordeelde Waarde [m]` (the
  regulier_beoordeeld, fully assessed tier). The preliminary, control and
  unknown tiers are different quality levels and are never mixed in.

## Discovery (`discover.sh`, run once, metadata only)

1. Walk the PDOK OGC API `gm_gld` collection by cursor: 120 pages, 120,000
   dossiers, snapshot taken 2026-12-20 at 15:35 UTC.
2. Build the pool: 63,959 dossiers that have at least 2 observations, are
   not under review and span at least 548 days. Order the pool by
   sha256(bro_id).
3. Probe each dossier in pool order:
   - fetch its `observationsSummary`; the `reguliereMeting`/`volledigBeoordeeld`
     observations must cover at least 365 days;
   - fetch a 2-day TVP window (`/objects/{id}/observations/{obs}?startTVPTime&endTVPTime`)
     in the middle of the longest such observation; it must hold at least 12
     points with a median spacing of 45 to 75 minutes;
   - accept at most 6 dossiers per delivering party.
4. Stop at 320 dossiers, from 108 parties. Of the 2,256 dossiers probed,
   320 were accepted, 1,310 had too little assessed data and 625 were not
   hourly.

The result is pinned as `sources.tsv` (sha256 `a0e6366d...e3f7`).
`download.sh` checks this hash and never re-runs discovery.

## Build rule (re-derived independently by `verify.sh`)

Each dossier goes through these steps:

1. Keep rows where the assessed value is non-empty and the assessed comment
   is not `afgekeurd`.
2. Convert the decimal string to millimetres exactly. A non-zero 4th
   decimal excludes the dossier.
3. Sort by timestamp (stable). When a timestamp repeats, keep the first row.
4. Keep a value only if the gap to its previous or its next assessed value
   is 45 to 75 minutes. This drops 1-minute campaigns (for example
   GLD000000000001 in May 2019), 15-minute stretches, and DINO-migrated
   daily or twice-monthly manual readings. A campaign's last point that sits
   exactly one hour before the hourly record resumes is kept.
5. Keep the dossier only if all of the following hold:
   - at least 8,000 values remain;
   - the hourly values are at least 50% of the assessed values;
   - every value lies within -32768..32767 mm (out-of-range dossiers are
     excluded, never clipped or rescaled);
   - no aligned block of 168 consecutive kept values (one week; blocks start
     at index 0, 168, 336, ...) consists only of multiples of 10 mm. Such a
     block marks a 1 cm resolution segment (older loggers or migrated
     history, typically a contiguous prefix before a mm logger). The whole
     dossier is excluded, so every sample is on the native 1 mm lattice;
   - the most frequent value covers less than 80% of the values;
   - there are at least 10 distinct values.
6. If two dossiers produce byte-identical samples (double registrations),
   keep only the one with the lower bro_id.

Exclusion counts per reason are written to
`filtered/<id>/build_stats.json`. Up to 16 dossiers withdrawn upstream
(HTTP 404) are tolerated; they are listed in `downloads/<id>/unavailable.tsv`.

## Files

| File | Purpose |
|------|---------|
| `discover.sh`, `scripts/discover.py` | Resolve `sources.tsv` (authoring only) |
| `download.sh` | Fetch the 320 seriesAsCsv files with curl and validate them structurally |
| `build.sh`, `scripts/bro_gld.py` | Emit the samples and `index/<id>/samples.jsonl` |
| `verify.sh`, `scripts/verify_gld.py` | Re-derive the output with an independent parser and compare |

Nearest local families:
- `ukceh_cosmos_uk_tdt_soil_vwc_30min_i16`
- `usgs_waterdata_iv_gage_height_centift_i16`
- `marine_ie_intgn_tide_gauge_water_level_mm_i16`

These are all slow lattice-quantised environmental series. Phreatic heads
are smoother and more persistent, with long runs of the same value.

## Realized build (2026-12-20)

- 320 pinned dossiers, all downloaded (482,166,242 bytes of CSV, 0 withdrawn).
- Outcomes: 244 kept; 53 excluded for a 1 cm resolution segment
  (24 entirely on the cm lattice, the rest with cm-lattice history blocks);
  10 out of int16 range; 9 where hourly values are not dominant; 4 with too few
  hourly values. No sub-mm, dominant-value or duplicate exclusions.
- 244 samples from 88 delivering parties, 9,520,942 values, 19,041,884 bytes;
  8,754 to 109,301 values per sample (median 33,850).
- Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict OK; best_bf
  4.31 (`zl.sparse_num`), gap -0.25%, mode_share 0.006. The nearest
  neighbour is `contact_engineering_nanoscope_afm_height_codes_i16`
  (fdist 0.427), followed by tr_train `appl_rh` (0.492) and JPL GIM VTEC
  (0.521). The CEH COSMOS, USGS gage height and tide-gauge families are not
  among the 8 nearest neighbours (fdist > 0.545).
