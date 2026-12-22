# IMAP CoDICE-Lo direct-event ESA energy-step uint8 development

## Outcome

Accepted `imap_codice_lo_direct_event_energy_step_u8`, the first CoDICE-Lo family in the corpus and the first ESA energy-step family at any width.

The single primary series holds the native 7-bit electrostatic-analyzer (ESA) energy-per-charge step index of each ion direct event recorded by CoDICE-Lo. CoDICE-Lo is the low-energy head (ESA + time-of-flight + avalanche photodiodes) of the Compact Dual Ion Composition Experiment on NASA's IMAP at Sun-Earth L1. The values come from the Level-1A `imap_codice_l1a_lo-direct-events` product. Each sample is one full UTC day, i.e. one natural daily CDF.

How it differs from the accepted `imap_codice_hi_direct_event_ssd_energy_u16`:
- different sensor head (Lo, not Hi);
- different file (`lo-direct-events`);
- different quantity: a sweep coordinate rather than solid-state-detector pulse heights;
- different width.

Strict v2 verdict is OK: the nearest family is DMSP OLS VIS DN u8 at fdist 0.1747, which is not a clone.

## Source and rights

- **Source:** IMAP Science Data Center query/download API, `https://api.imap-mission.com/query?instrument=codice&data_level=l1a&descriptor=lo-direct-events`. On 2026-12-22 it listed 270 released files, versions v001.0002..v001.0012, covering 181 days (2026-02-01..2026-07-31) with no missing day.
- **Access:** `/download/<file_path>` answers with a 302 to a fresh presigned public S3 URL. It is anonymous and resumable.
- **Pinned files:** 181 files, the highest version per day, 1,231,674,326 bytes in total.
- **Pinning:** `sources.tsv` records day, version, path, size, S3 MD5 ETag and Last-Modified, and is itself pinned by SHA-256 `db8d31a3a351402c1ea0027eeb0a636a404fbad4245d6512a71855fae09e689a`.
- **License:** CC0-1.0.
  - The NASA Science Data license page says: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." IMAP is a NASA Solar Terrestrial Probes mission; the in-file `Project` is checked.
  - The SPASE record for an IMAP product (MAG) lists CC0-1.0.
  - The in-file `Rules_of_use` is pinned and only asks for citation.
  - `download.sh` re-checks both pages.
- **Gaps in the rights trail:** there is no CoDICE-specific SPASE record or product DOI yet. The licence basis is the same as the accepted CoDICE-Hi recipe.

## Shape and conversion

- **Decoding:** a pure-stdlib CDF v3 reader walks the zVDR chain and the VXR tree, including the VXRnext chain and nested VXRs, down to GZIP CVVRs. The file is little-endian and row-major. The variable `energy_step` is CDF_UINT1 `[epoch, priority=8, event_num=10000]`.
- **Emission:** for each record (epoch order), priority bucket 0..7 (stored order) and slot below `num_events[r,p]`, the byte is emitted unchanged. Buckets are the onboard event classes (solar-wind triple coincidences, H+, He++, heavies, double coincidences; non-solar-wind heavies, H+/He++; bucket 7 always empty). All measure the same quantity on the same lattice, as in the accepted CoDICE-Hi layout.
- **Fill slots:** slots after `num_events` must be exactly 255, and kept values must be at most 127. Either violation is fatal; neither occurred.
- **Suspect buckets:** buckets with nonzero `data_quality` would be dropped whole; none occurred.
- **Full-day policy:** identical in build and verify, with these conditions:
  - monotonic epochs;
  - all epochs within the UTC day ± 600 s;
  - at least 342 records;
  - start by 00:30 and end at or after 23:30;
  - no gap longer than 900 s;
  - at least 1,000 events.
- **Not emitted:** spin_sector (a 0..23 spin-phase address), position, apd_id, gain, apd_energy, tof, multi_flag, type, the per-record mode variables, and CoDICE-Hi.

## Accepted output

- Pinned days: 181. Realized samples: 173.
- Dropped days, all `partial_day_records` with 215-339 records: 2026-02-08, 04-03, 04-07, 04-30, 05-22, 06-20, 07-10 and 07-13.
- Primary values: 352,063,788 uint8, i.e. 352,063,788 bytes.
- Per sample:
  - minimum 236,517 values (2026-07-20);
  - median 1,976,712;
  - maximum 4,002,200 (2026-04-02).
- Records per kept day: 349-363.
- Distinct values per sample: 86-104. Per-sample maximum: 85-103. Mode share: 0.029-0.139.
- Zero share: 0.19% overall (680,426 values). Zero is an ordinary low step.
- Event share by bucket 0..7: 0.8 / 12.0 / 23.1 / 2.0 / 12.7 / 13.1 / 36.3 / 0.0 %.
- Strict v2 (driver):
  - Verdict OK: best_bf 5.569, top op `zl.delta_int`, production gap +2.57%, mode_share 0.098.
  - Nearest family is `local:worldbank_len_dmsp_ols_night_vis_u8:dmsp_f18_2013_ols_vis_dn_u8` at fdist 0.1747.
  - No redundant series, sibling clones, fill warnings or interleave warnings.
- SHA-256 over the concatenated per-sample SHA-256 values, in day order: `1cd9648d94248c322117abe1119064ff9b93b2eace8f61edab1c905aade520c1`.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/imap_codice_lo_direct_event_energy_step_u8` gives PASS with no warnings.
- **Verify:** I ran `bash verify.sh` myself (31 s) and it passed. The independent MiniCDF walker shares no code with the build. It re-derived all 173 samples byte for byte, matched all 8 drop reasons, and confirmed the index fields and manifest totals.
- **build.sh:** it and its scripts make no network calls and read only the local downloads and the pinned `sources.tsv`. I confirmed the SHA-256 of `sources.tsv` (181 unique days).
- **Bytes:** stdlib checks over 6 samples (02-01, 03-31, 06-01, 07-31, 07-20 smallest, 04-02 largest):
  - Values are 0..103.
  - 48-75% of consecutive values are equal and 61-90% differ by at most 1, with staircase runs that reset at bucket boundaries.
  - The samples are not sorted, and all 173 SHA-256 values are distinct.
- **Per-bucket split:** I used the verifier's walker on 03-31 and 04-02. All buckets share the 0..103 lattice; on a typical day the bucket medians are 83-95. `spin_sector` (0..23) is distinct from `energy_step`, which confirms the right variable is emitted.
- **Homogeneity scan over all 173 kept days:**
  - `k_factor` is 5.76 on every day.
  - `sw_bias_gain_mode` and `st_bias_gain_mode` are 2 everywhere except 4 records on each of 5 monthly days (02-13, 03-15, 04-14, 05-14, 06-13), which are calibration toggles of the detector bias.
  - The 10-20% low-step days (04-01/02, 07-03/04, 02-04) show the low-energy population in every bucket. On 04-02 the NSO (no-scan) protection is active on every record, so this is physical variability under one sweep table, not a regime change.
- **Rights:** I read both downloaded license pages. The NASA CC0 sentence is present verbatim, and the SPASE IMAP record lists `spdx.org/licenses/CC0-1.0`. No credentials appear in any script.
- **Novelty:** `novelty.py --url` crashes on an unparseable URL in another recipe; this is unrelated to the candidate. Instead:
  - `--terms` matches only CoDICE-Hi u16 and Cassini CAPS ELS u16 counts (a different quantity).
  - `--type`, `--instrument` and `--archive` return 0 matches.
  - Grepping manifests, the registry and the ledger finds `lo-direct-events` only in this staging recipe and its ledger row.
  - The vocabulary has no 8-bit space-plasma ESA family.
- **Caveats carried forward:**
  - The data are young (per-day versions v001.0002..v001.0012). Reprocessing would fail the pinned size and ETag checks rather than slip in.
  - Bucket semantics come from imap_processing constants, not from L1A metadata.
  - This is a low-cardinality (about 100 values) index stream in a crowded 8-bit space, admitted on the Strict v2 OK measurement.
