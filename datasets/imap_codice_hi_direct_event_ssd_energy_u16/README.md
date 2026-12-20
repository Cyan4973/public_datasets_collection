# IMAP CoDICE-Hi L1A direct events: per-event SSD energy codes (uint16)

Native 11-bit solid-state-detector (SSD) energy codes of individual
suprathermal ions recorded by CoDICE-Hi. CoDICE-Hi is the time-of-flight x
energy telescope of the Compact Dual Ion Composition Experiment on NASA's IMAP
(Sun-Earth L1, launched 2025-09-24). The values come from the Level-1A
direct-event (pulse-height) product `imap_codice_l1a_hi-direct-events` of the
IMAP Science Data Center (SDC). Each sample holds all valid events of one UTC
day.

| | |
|---|---|
| Series | `ssd_energy_u16` (primary, `native_numeric`, uint16 LE) |
| Natural record | one daily L1A hi-direct-events CDF |
| Pinned days | 46 (every 4th of the 181 released days, 2026-02-01..2026-07-31) |
| Realized samples | 45 (partial days are dropped; 2026-04-30 has only 229 of ~360 records) |
| Events per full day | ~3.59 M (the onboard budget is ~10,000 events per 4-minute record) |
| Download | 492,397,285 bytes (46 files) plus two license pages |
| Realized primary output | 321,030,824 bytes (160,515,412 events) |

## Source and access

- Query: `https://api.imap-mission.com/query?instrument=codice&data_level=l1a&descriptor=hi-direct-events`.
  On 2026-12-20 it listed 270 released files (`v001.0002`..`v001.0011`)
  covering 181 days.
- Download: `https://api.imap-mission.com/download/<file_path>` returns a 302 to
  a presigned public S3 URL that expires after 24 h. `download.sh` always
  requests the API path with `curl -L`, so resumed runs get a fresh URL. The S3
  object has a single-part MD5 ETag, and `sources.tsv` pins that ETag with the
  size.
- `discover.sh` + `scripts/discover.py` regenerate `sources.tsv`. They keep
  released `.cdf` files, take the highest (major, minor) version per day, and
  keep every 4th day starting with 2026-02-01; the file sizes and ETags come
  from one-byte range GETs. `download.sh` does not run discovery. It checks the
  SHA-256 of `sources.tsv` (`bb41cc95...`).

## License

The license is CC0-1.0, under the NASA Science Data license
(<https://science.data.nasa.gov/about/license>): "Unless the data file is
marked with a restrictive notice or license, data that is provided from a
NASA-led mission including observations, engineering, calibration, and
auxiliary data are licensed as Creative Commons Zero. There are no
restrictions on the usage of these data."

- IMAP is a NASA Solar Terrestrial Probes mission (in-file
  `Project = STP>Solar Terrestrial Probes`).
- The SPASE record of an IMAP MAG product lists `CC0-1.0`. This is supporting
  evidence only: no SPASE record for CoDICE exists yet.
- The in-file `Rules_of_use` ("All IMAP data products are publicly released and
  citable for use in publications...") is not a restrictive notice.
  `codice_hi.py` pins its exact text.
- `Acknowledgement` asks users to credit the IMAP PI (D. J. McComas, Princeton)
  and the data sources; the manifest citation records this.
- There is no product DOI yet.
- `download.sh` fetches the license page and the SPASE page and checks the key
  text.

## Decode

The files are CDF v3 with the little-endian IBMPC encoding, row-major, and
per-variable GZIP compression (CPR type 5, one CVVR per record block).
`scripts/cdf3.py` is the CDF reader of accepted recipes (MAVEN STATIC d6, MSL
RAD, ...), unchanged in logic. It walks the zVDR chain and the VXR tree
(VXRnext chain plus nested VXRs) down to VVR/CVVR leaves, and enforces
contiguous records up to MaxRec+1.

Variables used (per record = one ~240 s acquisition, ~360 per day):

| variable | type / dims | role |
|---|---|---|
| `ssd_energy` | CDF_UINT2 [priority=6, event_num=10000] | emitted |
| `num_events` | CDF_UINT2 [6] | number of valid slots per priority bucket |
| `data_quality` | CDF_UINT2 [6] | packet `suspect` flag per bucket |
| `epoch` | CDF_TIME_TT2000 | full-day policy |

Output order is native. For each record (epoch order), priority bucket 0..5,
and slot 0..num_events-1, the recipe emits `ssd_energy[r, p, slot]`. It writes
the values as `<H` to `samples/<id>/ssd_energy_u16/<YYYYMMDD>.u16`.

### Fill and special values (measured on 5 probe days)

- **65535**: unused slots. In all 10,800 buckets checked, the valid events
  were exactly the `num_events` prefix and every slot after it was 65535.
  build and verify treat any violation as fatal. The variable's `FILLVAL`
  attribute reads 0; that is a template value. The SDC code
  (`imap_processing/codice/codice_l1a_de.py`) initialises the arrays with uint16
  max.
- **0**: TOF-only events. Of the events with `ssd_energy = 0`,
  99.5-99.99% per day are `type = 1`, `gain = 0`, `ssd_id = 0` events that carry
  only a TOF value. They fill priority bucket 1. The L2 algorithm
  (`codice_l2.py`) treats gain 0 as invalid and sets their energy to NaN.
  These zeros are native codes ("no SSD energy recorded"): they are **kept**,
  and the index counts them per sample (`zero_count`). The share varies with
  conditions: 18.4% (2026-02-15), 12.1% (04-09), 0.8% (06-15), 0.2% (07-22).
- **2047**: the top 11-bit code, which L2 also excludes. It is kept and counted
  (`code_2047_count`, ~700-1,200 per day).
- Buckets with `data_quality != 0` are dropped whole and counted. None were
  seen on the probe days.

### Full-day policy (identical in build and verify)

A day yields a sample only if all of these hold:

- the epochs strictly increase and stay within the UTC day ± 600 s
  (TT2000, TAI-UTC = 37 s);
- there are at least 342 records;
- the first record starts by 00:30 UTC and the last is at or after 23:30 UTC;
- no gap between records is longer than 900 s;
- at least 1,000 events remain.

Otherwise the day is dropped and the reason is recorded in
`filtered/<id>/ingest_stats.json`. Structural surprises are fatal: a layout
change, a changed `Logical_file_id`, `Rules_of_use` or `Data_version`, a value
above 2047, or a break in the fill structure.

## Verification

`verify.sh` runs `scripts/verify_samples.py`. That script has its own CDF
walker, uses the `gzip` module, and shares no code with the build. It:

- re-derives every day and checks it byte for byte against the sample;
- checks that its drop reasons match the build's;
- checks every index field, with min/max/zero/2047 counts taken from the stored
  uint16;
- rejects degenerate samples (fewer than 500 distinct values, one value above
  50%, or fewer than 1,000 values);
- checks the floors and the manifest totals.

`scripts/selftest.py` runs first in all three scripts. It builds synthetic
little-endian CDFs with the real [6, 10000] shape, where records span 4 GZIP
CVVRs under a nested VXR and a VXRnext chain. It checks byte-exact output on
both paths and 12 rejection cases.

## Novelty and nearest families

- This is a new mission and source. Nothing from IMAP is in `datasets/`, the
  registry, the ledger or the downstream corpus (`novelty.py --terms imap codice`).
- Same measurement type (particle-detector pulse heights):
  `nasa_pds_lro_crater_pha_events_u16` (LRO CRaTER) and the MESSENGER/NICER
  pulse-height families.
- Strict v2 probe of full-day samples (`strict_v2.evaluate_candidate_series`):
  - 2026-04-09: best_bf 1.83, gap +0.04%. Nearest is
    `falcon_flim_fast_lifetime_u16` at fdist 0.436, then bts_crs_arr_minute at
    0.58.
  - 4 other days (02-15, 04-30, 06-15, 07-22): best_bf 1.73, gap -0.12%.
    Nearest is bts_crs_arr_minute at fdist 0.47.
  - No family was a clone; CRaTER was not in the top 15.
  - The scout's earlier estimate (fdist 0.22 vs ghcn) came from only 16 records.
- Strict v2 gate on the realized 45-sample build
  (`tools/autocollect/strict_v2.py gate`, 2026-12-20): verdict STRONG,
  best_bf 1.687 (top op `zl.sparse_num`), production gap -0.49%, mode_share
  0.177 (the zero code on the day with the most zeros), no fill or interleave
  warnings. Nearest families by fdist: bts_crs_arr_minute 0.481,
  tcia/sbu chest CR pixels 0.497-0.503, esacci biomass AGB 0.548, citibike
  station ids 0.589 (d_bf 0.116). None is a clone.
- `tof` was not emitted as a second primary. On the probe days 81-99% of its
  values are 0 (the SSD-only events of priority bucket 2), which is a
  degenerate fill regime. CoDICE-Lo is a different sensor and is not mixed in.

## Caveats

- The data are young (one ground-software version, `1.0.36.post30`, in all
  probe files). Newer file versions may appear; the recipe pins the versions
  listed on 2026-12-20, which stay downloadable.
- The SDC query API gives no file sizes or checksums. They come from the S3
  object headers (Content-Range, ETag) captured at discovery.
- Interpreting 0 as "TOF-only event" is the recipe's measurement (type, gain and
  ssd_id cross-tab) plus the L2 masking. The L1A CDF metadata does not document
  it explicitly.
