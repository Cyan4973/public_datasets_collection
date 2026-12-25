# AEMO Gas Bulletin Board: daily gas flow at pipeline connection points (uint32 GJ)

This recipe collects the daily actual gas quantity at every transmission-pipeline
connection point on Australia's east-coast gas grid. The data comes from AEMO's
Natural Gas Services Bulletin Board (GBB), report `GasBBPipelineConnectionFlow`,
column `ActualQuantity`. AEMO publishes it in TJ with exactly 3 decimals; the
recipe stores it exactly as integer GJ.

Pipeline operators report one figure per connection point, flow direction and
gas day to AEMO, under National Gas Rules Part 24. Connection points include
town offtakes, gas-fired power stations, LNG plants, processing plants, storage
facilities and pipeline interconnects. The direction is either `DELIVERY` (gas
leaves the pipeline) or `RECEIPT` (gas enters it).

## Scope

- **Sources:** two bulk files from `https://nemweb.com.au/Reports/CURRENT/GBB/`:
  - `GasBBPipelineConnectionFlow_2018_2023.zip`, gas days 2018-09-29 .. 2023-09-28;
  - `GasBBPipelineConnectionFlow_2023_2028.zip`, gas days 2023-09-29 .. today.

  The reformed GBB started reporting on gas day 2018-09-29.
- **Cutoff:** gas day 2026-11-30, inclusive. Later rows are dropped.
- **Sample:** one sample per `(ConnectionPointId, FlowDirection)`. It holds the
  point's whole history in gas-day order: every `Quality = OK` day as one
  `<I` value. The file is named `<ConnectionPointId>_<delivery|receipt>.bin`.
  - The two bulk CSVs only bundle these independent per-point series for
    publication. A single gas day has only ~580 rows across all points, which
    is below the median floor. So the point history is the natural record.
  - DELIVERY and RECEIPT measure the same quantity from opposite ends of the
    point. They are separate samples and are never interleaved. A few
    bidirectional points (storage, interconnects) produce one sample per
    direction.
  - Grouping uses the numeric `ConnectionPointId`, which stays the same when a
    facility or point is renamed. Names, facility ids and state are index
    metadata only. Any key that appears under more than one `FacilityId` is
    listed in `ingest_stats.json` (`keys_with_multiple_facility_ids`).
- **Realized scale** (build of 2026-12-24, download fetched the same day):
  565 samples (412 DELIVERY, 153 RECEIPT) out of 614 (point, direction)
  keys, 1,564,286 values, 6,257,144 bytes.
  - Sample length: median 2,985 (the full span), min 30, max 2,985. 32 samples
    have fewer than 1,000 values.
  - 12 keys were excluded as constant; all of them are all-zero.
  - 37 keys (92,728 values) were excluded as mirror duplicates (see below).
    The rule compared 172,233 pairs; 1,131 more were skipped by the span
    pre-filter.
  - Rows read: 999,946 (2018_2023) and 692,853 (2023_2028). 13,799 rows
    after the cutoff were dropped. 1,358 NIL days were skipped.
  - Duplicate (point, direction, gas day) rows: 0, both within and across
    files.
  - Missing days: 3,744 inside the per-sample spans, in 579 gap runs over 61
    samples. No gas day is missing globally.
  - Values: max 1,720,002 GJ; 166 samples exceed 65,535 GJ. Overall zero
    fraction is 22.5 %; 50 samples are more than 90 % zeros and 10 are more
    than 99 % zeros (rarely used points, kept because they are not constant
    and not duplicates).
  - Only one key spans two FacilityIds: 1404260 RECEIPT, "Darling Downs
    Pipeline to WCS Receipt Point", in QLD. It has a single isolated row on
    2018-11-27 under SWQP (540060). Every other row runs continuously from
    2021-04-01 to the cutoff under CRWP (540098). Grouping keys on the ID
    as designed, so the sample has one 855-day gap run, which is recorded in
    `gaps.jsonl`; the missing days are not filled.
  - Long-lived points carry up to 2,985 daily values.
  - Points commissioned or retired during the span are shorter, but they are
    kept: no length filter.
  - The median length is computed by `build.py` and checked by `verify.py`
    (it must be >= 1,000).
- **Excluded:**
  - point series whose kept values are all identical (e.g. a never-used point
    reporting `0.000` every day), which are degenerate; they are listed in
    `filtered/<id>/ingest_stats.json`;
  - **mirror duplicates**, i.e. series that repeat a physical flow already
    collected. The GBB reports some flows more than once: at
    pipeline-to-pipeline interconnects both adjoining operators report the same
    metered quantity (one as DELIVERY, one as RECEIPT), and the Forbes, Parkes,
    Narromine and West Dubbo delivery streams carry one shared figure. The rule
    is pinned and deterministic:
    - visit the surviving series by (value_count desc, ConnectionPointId asc,
      FlowDirection asc), keeping a list of already-kept series;
    - drop candidate C as a duplicate of the first kept K (in kept order) for
      which (a) the shared OK gas days number at least 0.90 × C.value_count,
      (b) at least 30 of them are informative (C or K non-zero), and (c) C
      equals K exactly on at least 99 % of the informative days;
    - days where both are zero are ignored, so two different rarely used
      points do not falsely match because both are mostly zero.

    Every drop is listed in `ingest_stats.json` → `excluded_mirror_duplicates`
    (with `duplicate_of`, `shared_days`, `informative_days`, `equal_days`,
    `equal_fraction`). The 37 dropped keys on this download, grouped:
    - shared delivery figure: Parkes, Narromine and West Dubbo DELIVERY
      (copies of Forbes 1202058);
    - NSW/VIC interconnects and meters: 1202071 Marsden RECEIPT, 1290103
      Bomaderry, 1305069/1305070 MIJ-001 MPL, 1307016 Pakenham (= BassGas
      M138), 1390013/1390014 VTS (= EGP), 1390036 LYB Pipe (= M134 Loy Yang);
    - QLD interconnects: 1404125 and 1404133 SWQP entries, 1404162/1404163 Mt
      Larcom, 1404174/1404175 CRWP, 1404216/1404217 SWQP–RCWP, 1404221 Silver
      Springs, 1404248/1404249 Kenya (= Windibri), 1404256/1404257
      Braemar–RBP (= Condamine), 1404263/1404264 Wambo, 1404291 SWQP gate
      station, 1404307, 1490032/1490107 Atlas, 1490103 Roma North;
    - SA: 1505090 MSP to MAP;
    - NT: 1808020 Ban Ban Springs, 1808022 Darwin City Gate, 1808026 Daly
      Waters, 1808030 Palm Valley, 1808047 Amadeus.

    Equal fractions of the drops range from 0.993 to 1.0.
  - other GBB reports: ActualFlowStorage facility totals, nominations,
    forecasts, nameplate ratings;
  - the annual `GBB_PIPELINE_CONNECTION_FLOW/` zips and the pre-reform
    `PipelineConnectionFlow_History.csv`. Not used, because the two bulk files
    already cover the reformed-GBB span in one consistent schema.

## Author probes (2026-12-24, small requests only)

These come from the listing, HEAD/range requests, the 2 MB `Last31` CSV, and
inflating the first 2 MB of each bulk zip.

- **Bulk zip sizes:** 2018_2023 is 16,601,435 B (Last-Modified 2026-11-29). It
  has one deflate member of 113,792,386 B, CRC32 0x5F109B10. 2023_2028 is
  11,601,725 B (Last-Modified 2026-12-24) with one member of 79,363,855 B.
- **Header** (identical in both files and in `Last31`):
  `GasDate,FacilityName,FacilityId,ConnectionPointName,ConnectionPointId,ActualQuantity,FlowDirection,State,LocationName,LocationId,Quality,LastUpdated`.
  Lines end in CRLF. Rows are not in date order inside a file.
- **Rows checked:** 259,934 rows (Last31 plus both zip prefixes).
  - `Quality` is only `OK` or `NIL`.
  - Every `OK` quantity has exactly 3 decimals (patterns `9.999` to
    `9999.999`); none is negative.
  - `NIL` rows carry an empty quantity or `0.000`.
  - No (point, direction, gas day) is duplicated inside a file.
  - No (point, direction) spans more than one FacilityId; 2 changed their name
    under the same id.
- **Last31 file:** 600 series, max 1,645.111 TJ, 7.9 % of values above
  65.535 TJ, 27 % exact zeros.

## Download

`download.sh` handles each bulk zip in turn:
1. Reads the size and `Last-Modified` from a one-byte range GET and rejects
   anything under 5 MB.
2. Fetches with `curl -C -` into a `.part` file, using
   `--speed-limit 1024 --speed-time 120` and no `--max-time`. A partial file
   left over from an upstream version that has since changed is discarded.
3. Checks that the fetched size matches the announced size, then runs
   `scripts/validate_zip.py`:
   - the zip has a single named member with a valid CRC;
   - every row passes the strict row checks (below);
   - the row count is >= 500 k (2018_2023) or >= 400 k (2023_2028);
   - at least 95 % of rows are `OK`;
   - gas-date coverage: 2018_2023 starts by 2018-10-01 and reaches
     2023-09-01; 2023_2028 starts by 2023-10-31 and reaches the cutoff
     2026-11-30.
4. Writes `downloads/<id>/fetch_provenance_<kind>.json` (URL, size, SHA-256,
   Last-Modified, row and date statistics) and `SHA256SUMS`.

AEMO republishes both files in place and publishes no checksum, so the bytes
cannot be pinned. The content is pinned by the gas-date cutoff instead, and the
fetched hashes are recorded rather than enforced. Late revisions to gas days
before the cutoff can still change a few values between runs. `verify.sh`
checks structure and agreement with the local files, not fixed bytes.

The expected download is ~28.2 MB (both zips). Nothing is extracted to disk.

## Build

`build.sh` → `scripts/build.py`. It uses only local files and stream-decodes
the CSV members with `zipfile` + `csv.reader`.

1. **Row checks**, in `scripts/gbb_common.py` and shared with the download
   validator. Anything else is fatal:
   - an exact 12-column header and 12 fields per row;
   - numeric `ConnectionPointId` and `FacilityId`;
   - `GasDate` in `YYYY/MM/DD` and `LastUpdated` in `YYYY/MM/DD HH:MM:SS`;
   - `FlowDirection` ∈ {DELIVERY, RECEIPT} and `Quality` ∈ {OK, NIL};
   - `OK` quantities match `^[0-9]+\.[0-9]{3}$` and are <= 2^32-1 GJ.
2. **Cutoff:** rows with `GasDate > 2026/11/30` are dropped and counted.
3. **Duplicates:** when several rows share (ConnectionPointId, FlowDirection,
   GasDate), the row with the greatest `LastUpdated` wins; ties go to the later
   bulk file. This covers republished revisions and any overlap between the
   two files. `ingest_stats.json` logs how many rows were removed, how many
   came from across files or from the same file, and how many had a differing
   value.
4. **Missing days:** `NIL` days (after duplicate resolution) and absent days
   are skipped, never filled. Each index row records `span_days`,
   `missing_days`, `nil_days_in_span` and `gap_runs`; every gap run is listed
   in `filtered/<id>/gaps.jsonl`. Gas days with no row for any point are
   listed in `global_missing_gas_days`.
5. **Conversion:** `GJ = int(whole) * 1000 + int(frac)`, exact, with no
   `float()`. Values are packed as `<I` in ascending gas-day order.
6. **Index:** `index/<id>/samples.jsonl` holds the standard fields plus
   `connection_point_id`, `flow_direction`, `facility_ids`,
   `connection_point_name` (latest), `state`, `first_gas_date`,
   `last_gas_date`, the gap fields, `min`, `max`, `distinct_values` and
   `zero_fraction`. min, max and distinct are computed from the stored
   integers.

## Verify

`verify.sh` → `scripts/verify.py`. It does not import the build code; it
re-derives everything through an independent path:
1. Locates the member through the zip central directory (zip64-aware), inflates
   it with one-shot raw-deflate `zlib`, and checks the CRC32 and size.
2. Parses with `csv.DictReader` and a digit-wise exact TJ→GJ parser, then
   applies the same cutoff, duplicate rule, OK-only rule and constant-series
   exclusion as the build.
3. Re-implements the mirror-duplicate rule on its own date-keyed dicts and
   requires the dropped set (and each record's `duplicate_of`, shared,
   informative and equal day counts) to match `ingest_stats.json` exactly.
4. Checks the output:
   - the set of sample files matches the re-derivation exactly, and every
     sample is byte-identical to it;
   - no two output samples meet conditions (a)–(c) in either direction, and no
     two sample files are byte-identical;
   - the index fields (including min/max/distinct) and
     `span_days - value_count == missing_days` hold;
   - no sample is constant;
   - total values >= 10,000, median length >= 1,000 and >= 50 samples;
   - at least one value exceeds 65,535, so uint32 is not a gratuitous
     widening;
   - output stays under 1 GB, and the manifest `sample_count` and
     `total_size_bytes` match.

Self-tests done at authoring, under `/tmp`:
- On synthetic bulk zips (70 points, shuffled rows, quoted names with commas,
  NIL rows, a gap run, boundary revisions with later `LastUpdated` in the
  2023 file), build and verify agree byte for byte and the later revision
  wins.
- A one-byte tamper of a sample is caught.
- The row checker rejects negative, 2- and 4-decimal, exponent and empty `OK`
  quantities, values above uint32, unknown Quality and FlowDirection, bad
  dates and extra fields.

## License

AEMO Copyright Permissions (`LicenseRef-AEMO-Copyright-Permissions`). This is
the same evidence as the accepted AEMO NEM recipes. aemo.com.au answers 403 to
scripts, so the page was re-read on 2026-12-24 through Wayback snapshot
20251228101817:

> "AEMO Material comprises documents, reports, sound and video recordings and
> any other material created by or on behalf of AEMO and made publicly
> available by AEMO. [...] In addition to the uses permitted under copyright
> laws, AEMO confirms its general permission for anyone to use AEMO Material
> for any purpose, but only with accurate and appropriate attribution of the
> relevant AEMO Material and AEMO as its author."

The page excludes only confidential documents and reports commissioned by
others. The GBB reports are compiled and published by AEMO from operator
submissions. Attribution: Australian Energy Market Operator (AEMO), Natural Gas
Services Bulletin Board, GasBBPipelineConnectionFlow.

## Novelty and caveats

- **Novelty:** this is the first gas-network family. The card's
  `novelty.py --terms` search found no recipe, registry, ledger or downstream
  match for gas bulletin, GasBB, pipeline connection or gas flow. The accepted
  AEMO families are all NEM electricity: dispatch RRP, DISPATCHLOAD, FPP
  battery MW and next-day offers.
- **Strict v2 result** (`zlsim.py gate` on the realized build after the
  mirror-duplicate repair, 565 samples): verdict OK, with no redundant series,
  no sibling clones, no fill warning and no interleave warning.
  - Mode share 0.56 (zeros); best depth-3 ratio 2.80 with top op
    `zl.range_pack`; production gap -4.4 %.
  - The nearest family is `tr_ood:scryfall_card_metrics_u32` (fdist 0.239,
    d_bf 0.012, c_top3 0.047, not a clone). Next are
    `local:nasa_pds_mer_mb_edr_moessbauer_spectra_i32` (0.278), the hf_kpoc
    gcode x toolpath (0.323), `tr_ood:mb_reference_counts_i32` (0.335) and
    enwiki revision sizes (0.373).
  - The pre-repair run (602 samples) said STRONG: nearest fdist 0.52, ratio
    5.74, mode share 0.41. Strict v2 computes features and mode share on an
    evenly spaced subset of the sample files (`pick_spaced`), so removing 37
    files changed which samples were profiled. The shift reflects that
    sampling, not a change in the data, which lost only 5.6 % of its values.
  - Neither hubeau nor usbr, the daily-station families the screener flagged
    as risks, appears in the top 5 in either run.
- **Magnitude spread:** a town offtake moves a few hundred to a few thousand
  GJ/day, while LNG and trunk points move up to ~1.6 M GJ/day. Each sample is
  one point, and all points share one quantity, unit, 1-GJ lattice and
  reporting process.
- **Reproducibility:** the bytes are not exactly reproducible over time,
  because of upstream republication (see Download).
