# nasa_pds_msl_sam_tls_laser_scans_i16

Raw Level-0 scans of the Tunable Laser Spectrometer (TLS) in the Sample
Analysis at Mars (SAM) suite on the MSL Curiosity rover, from the NASA PDS
Geosciences Node. Each value is a native signed 16-bit ADC count.

## Material

TLS is a two-channel tunable-diode-laser absorption spectrometer with a
Herriott multipass science cell (Mars gas) and a sealed reference cell:

- channel 2, a 2.78 um laser. It is scanned over a **CO2** window and an
  **H2O** window (carbon, oxygen and hydrogen isotopologue lines).
- channel 1, a 3.27 um interband cascade laser, scanned over the **CH4**
  R(3) window.

One Level-0 product (`*_<mode>_tls_<gas>_<nnn>_<n>.tab` plus PDS4 `.xml`) is
one laser current sweep of 1024 points. It records six ADC channels: direct
absorption, plus the low-gain and high-gain wavelength-modulation 2f harmonic,
each for the science cell and for the reference cell. A `SCAN INDEX` column
(0..1023) is also present. SAM modes covered:

- `adir`: direct atmospheric ingest
- `spyr`: solid-sample pyrolysis evolved gas
- `amet`: atmospheric methane enrichment

## Scope (realized by `sources.tsv`)

The recipe takes every TLS science scan in the level-0 collection inventory
dated 2026-07-22. There is no sub-sampling. That is 4,793 products from 114
SAM experiments, sols 27-4725:

| window | adir | spyr | amet | total |
|---|---|---|---|---|
| CO2 | 1425 | 914 | 41 | 2380 |
| H2O | 52 | 958 | 0 | 1010 |
| CH4 | 386 | 359 | 658 | 1403 |

The TLS housekeeping products (`*_hk__tlshkxx`) are excluded. Download size:
4,793 x 288,025-byte tables plus labels = 1,441,364,765 bytes. Primary output,
if nothing is dropped: 25,952 samples x 2,048 bytes = 53,149,696 bytes.

Realized build: 4,673 unique products and **25,232 samples, 51,675,136
bytes, 25,837,568 values** (CO2 series 2,260 samples each: adir 1,305, spyr
914, amet 41; H2O 1,010 and CH4 1,403 per series). No channel sample failed
the quality rule.

- **One content reject:** `sm25800f4607rdr0__adir_tls_co2_001` (eid25800,
  sol 4607). Its table holds fractional values (multiples of 1/60, i.e.
  averaged), and its columns look shifted by one (direct column all 1,
  low-gain all 0).
- **119 upstream duplicate products, all adir CO2.** The build hashes every
  `.tab` (sha256) in `sources.tsv` order and drops a product whose table bytes
  equal an earlier product's, keeping the first occurrence. Drops are listed
  under `duplicate_products` in `filtered/<id>/build_summary.json`, and the
  build is fatal unless exactly 119 are found, so an upstream change is noticed.
  - eid25574 (sol 2740) stores every CO2 scan twice: `adir_tls_co2_002` =
    `_001`, `_004` = `_003`, ... `_120` = `_119` (60 drops).
  - All 59 CO2 tables of eid25698 (labels: sol 3542) are byte copies of the
    same-numbered eid25692 tables (labels: sol 3508). Keeping them would add
    copies carrying wrong sol/date metadata (59 drops).
  - `verify.sh` re-derives the duplicate set on its own and also fails if two
    emitted samples in one series have identical bytes.

Realized clipping (fraction of points at +-32767): CO2 science high-gain
9.2%, H2O science high-gain 8.1%, CH4 science high-gain 2.1%, science
low-gain 0.5-1.9%, direct and reference channels 0% except H2O reference
low-gain (max reaches 32767 on a few points).

## Series (16, all int16 little-endian, 1024 values per sample)

Series are `tls_<gas>_<channel>_i16`:

- `<gas>` is one of `co2`, `h2o`, `ch4`.
- `<channel>` is one of `science_direct`, `science_harm_lowgain`,
  `science_harm_highgain`, `reference_direct`, `reference_harm_lowgain`,
  `reference_harm_highgain`.

How the series are split:

- **Scan window and laser.** Baselines differ a lot between windows. CO2
  direct runs about -30k..3.7k, H2O direct about -24k..3k, CH4 direct about
  12k..21k. Mixing windows would mix regimes, so each window gets its own
  series.
- **Channel.** Each channel has its own semantics, gain and offset.
- **CH4 reference harmonics are not emitted.** In all 11 probed CH4 scans,
  across every mode and from sol 27 to 3,282, the CH4 reference low-gain and
  high-gain harmonics stay on a flat ADC floor of about 156-176 counts, with
  6-12 distinct values per scan.
- **SCAN INDEX is not emitted.** It is a row counter.

## Pipeline

- `discover.sh` (metadata only; already run, output pinned in `sources.tsv`):
  1. Reads the inventory CSV.
  2. Keeps LIDs matching
     `sm<eid>f<sol>rdr0__<adir|spyr|amet>_tls_<co2|h2o|ch4>_<nnn>`.
  3. Resolves each file name and byte size from the IIS listing of
     `data/eid<eid>/level0/`. The `_<n>` suffix is the SAM
     `product_version_id` and does not always match the PDS `version_id`:
     eid25762 is `::2.0` in the inventory but stored as `_1`.
- `download.sh`:
  1. Checks the `sources.tsv` sha256 and the plan.
  2. Re-fetches the inventory and requires every pinned LIDVID to still be
     listed.
  3. Fetches the `.tab` and `.xml` files, 8 in parallel, resumable, with
     stall limits.
  4. Requires the exact pinned sizes and rejects HTML error pages.
  5. Validates every label with `scripts/tls.py`. Fatal on any mismatch in:
     LID, version_id, file_name, header and table geometry, 1024 records, or
     the 7 fields named exactly as upstream (including the label's
     `ABSOPRTION` spelling) as ASCII_Real. The table header row must equal
     the label field list.
  6. Parses every body: 1024 CRLF rows of 7 integer tokens, SCAN INDEX equal
     to the row number, values within int16. A failing body is a content
     reject; more than 1% of products rejected is fatal.
  7. Writes `download_inventory.json`, including each table's sha256.
- `build.sh` (`scripts/build_tls.py`):
  - Applies the same checks. Content rejects are dropped whole.
  - Writes one sample per emitted channel per scan:
    `samples/<id>/<series>/<product>.bin`.
  - A channel sample with fewer than 16 distinct values, or with one value
    covering more than 50% of its points, is dropped.
  - Everything dropped is listed in `filtered/<id>/build_summary.json`.
  - Writes `index/<id>/samples.jsonl`. Each row carries the standard fields
    plus source LIDVID, source field, experiment id and mode, gas window,
    laser wavelength, sol, scan number, and min/max/distinct computed from
    the stored values.
- `verify.sh` (`scripts/verify_tls.py`, which does not import `tls.py`):
  1. Re-parses labels with regexes and tables with a full-row regex.
  2. Re-applies the same reject and quality rules.
  3. Re-encodes every sample with `struct.pack('<1024h')` and byte-compares
     it with the stored file.
  4. Checks the index fields, the drop sets against `build_summary.json`,
     and the manifest totals per series.
  5. Rejects series with fewer than 20 samples or that are degenerate.

Missing values: the tables have no fill values. ADC clipping values (+-32767,
common in the harmonic channels on strong lines) are real readings and are
kept unchanged.

## License

NASA SMD open scientific data policy, applied to NASA PDS archive products.
The data are served anonymously, and the labels and readme state no use
restriction. There is no explicit CC/PD text in the volume. This is the same
rights basis as the other accepted NASA PDS recipes.

## Self-test

Before writing `download.sh`, the parser and verifier were run on 25 real
scans covering every mode and window:

- The output re-derived byte-exact.
- An injected decimal token was correctly rejected as content.
- An injected flat channel was dropped, and verify agreed.
- A changed header was fatal.
- A 2-product dry run of the `download.sh` logic passed, and its re-run hit
  the cache.
