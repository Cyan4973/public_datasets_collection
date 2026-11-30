# NHTSA NCAP barrier load-cell force float32 development

## Outcome

Accepted `nhtsa_vehdb_ncap_barrier_loadcell_force_f32` from the official NHTSA Vehicle Crash Test Database static UDS distribution.

This is the corpus's first crash-test transducer family. The only other NHTSA family, `nhtsa_fars_2022_crash_tables_f64`, holds tabular fatal-accident investigation records from a different database. Force-transducer time series already exist locally (walking force plates, `figshare_fukuchi_forceplate_c3d_f32`; snow-micropen force, i16), so this is labelled `new_source`, not `new_modality`. The physical regime is different: ~100 ms impact pulses of 1-265 kN per cell on a rigid barrier wall, against quasi-static body-weight forces.

## Source and rights

- API: `https://nrd.api.nhtsa.dot.gov/nhtsa/vehicle/api/v1`
  - `by-search` listing, sharded 7000-8999 and 9000-11000;
  - `vehicle-documents/test-no/<n>` gives the `udsFiles` URL;
  - `get-barrier-info/<n>` gives the barrier description.
- Files: 38 per-test zips under `https://nrd-static.nhtsa.dot.gov/compress/uds/vehdb/v<NN000>/v<NNN00>/v<NNNNN>UDS.zip`, 128,453,840 bytes in total. Sizes and MD5 (single-part S3 ETag) are pinned in `sources.tsv`; SHA-256 is recorded in `download_plan.tsv` and re-checked by the build.
- Rights: U.S. federal NHTSA NCAP test data, public domain under 17 USC 105. The data.gov / DOT entry "Vehicle Crash Test Database" (DOT-1840, `data.transportation.gov/api/views/ubt8-8i5i`) lists rights `public` and publisher NHTSA, with an empty licence field. Same basis as `nhtsa_fars_2022_crash_tables_f64` and 12 other accepted recipes citing 17 USC 105. The payload is factual measurements.

## Shape and conversion

- Natural record: one load-cell channel curve of one crash test, which is one UDS-1992 file inside the test zip.
- Decoding: UDS-1992 is a stream of 512-byte records, each starting with a 12-byte tag (`UDS-1992`, `CURVE HDR`, `Y DATA`).
  - The parser strips every tag and concatenates the 125-float32 `Y DATA` payloads.
  - It takes exactly `last-first+1 = 3,300` values and requires zero padding after them.
  - Values are byte-swapped from big-endian `SUN` to little-endian float32 bit-exactly.
- Kept curves must be all of the following:
  - sensor `FORCE`, axis `XG`, units `NEWTONS`;
  - attachment `LOAD CELL ROW r COLUMN c`;
  - comment exactly `BARRIER FX` (a trailing comma is tolerated);
  - status `AS MEASURED`;
  - barrier comment `ADVANCED RESEARCH LOAD CELL BARRIER`;
  - window -300..2999 at float32 1e-4 s.
- Regime: KARCO-run tests only. MGA, Calspan (20 kHz), the 36-cell and TRC barriers, other KARCO windows (3,301 and 3,500 points), moment channels and ATD channels are excluded.
- Whole-curve exclusions:
  - 59 NHTSA-annotated (`NO DATA, DAQ ERROR`, `CHANNEL FAILED`, `EXCESSIVE NOISE SPIKES`, `QUESTIONABLE DATA`);
  - 2 with status `COMPUTED` (test 10168);
  - 1 with a different barrier comment (10681);
  - 1 with peak |F| below 500 N.
- No values inside a kept curve are imputed or altered.

## Accepted output

- Tests: 38 (8204-10681, model years 2013-2019)
- Primary samples: 6,614
- Primary values: 21,826,200
- Primary bytes: 87,304,800
- Sample size: 3,300 values (13,200 bytes), uniform
- Per-cell DAS step: 9.5-11.2 N (median 9.79 N)
- Distinct values per curve: min 69, median 230, max 1,188
- Mode share: median 0.104, max 0.716
- Peak |F|: min 721 N, median 4.94 kN, max 265.5 kN
- Aggregate SHA-256: `abe7ad01a9681461cecef655ce76177cb8b430a2d2229c96856c83c457d4b457`
- zlsim breadth: OK. Nearest is `open_meteo_dew_point_f32` at feature distance 0.049 with compression loss 0.075, so it is not compression-equivalent.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by the judge, ok. The independent struct-based decoder reproduces the sample bytes, index fields, exclusion tallies, aggregate SHA and manifest totals.
- Header layout: dumped the raw CURVE HDR of test 10000 r6c8 and confirmed the field offsets for axis, sensor, units, status, comment, barrier comment and point window.
- Own decode: a separate decode of that member's `Y DATA` records equals `v10000_r06c08.f32` byte for byte.
- Exclusions: tallied all 6,677 XG load-cell FORCE headers across the 38 zips (6,615 AS MEASURED, 59 CHANNEL FAILED, 2 COMPUTED, 1 QUESTIONABLE). Every annotated variant is excluded.
- Bytes:
  - curves show a pre-trigger baseline, then a crash pulse at ~9-52 ms;
  - the 150-215 kN peaks cluster on frame-rail cells (r7-9, c3/5/12);
  - the ~10 N per-channel lattice is identical across all 38 tests;
  - values are decimal-rounded engineering floats with full mantissas, not widened integer codes;
  - no duplicate sample hashes.
- Fill: zero share per curve has median 0.018 and p99 0.16. 22 quiet outer cells exceed 0.3; they mostly read exact zero with sporadic multi-count excursions. The driver raised no fill warning.
- Noted, not blocking: test 9757 r8c3 (Nissan Versa Note) is a multi-millisecond excursion to -265.5 kN, then zero-clamped with spikes. The README calls it "a single -265.5 kN sample", which understates it. NHTSA did not annotate it, so it is kept as published (1 of 6,614).
- Rights: checked the catalog.data.gov page and the DOT Socrata metadata JSON (rights `public`, licence empty) and the archived NHTSA Terms of Use page (disclaimer only). No credentials in any script.
- Novelty: `novelty.py` on the URL, terms, type, instrument and archive. No crash-test or barrier material exists locally, in the registry, in the ledger or downstream.
