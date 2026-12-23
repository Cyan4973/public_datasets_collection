# JMA Unified Hypocenter Catalog: JMA Magnitude (Mj) in Tenths, int8

One primary series, `jma_mj_tenths_i8`: the JMA magnitude of every event that
JMA located in and around Japan, taken from the Seismological Bulletin of
Japan hypocenter catalog. Each value is stored as an exact signed integer
number of tenths of a magnitude unit (Mj 2.3 -> 23, Mj -0.4 -> -4,
Mj -1.2 -> -12). There is one sample per yearly catalog file (`hYYYY.zip`),
in the order the records are stored, which is origin-time order.

Source: Japan Meteorological Agency (Seismological Bulletin of Japan,
hypocenter data, <https://www.data.jma.go.jp/eqev/data/bulletin/hypo.html>),
edited: magnitude column extracted.

## Source and format

- Download page: `https://www.data.jma.go.jp/eqev/data/bulletin/hypo.html`.
  The legacy `/svd/eqev/...` path answers with a 301 to `/eqev/...`, and the
  recipe uses the final URLs.
- Record format: `data/format/fmthyp_j.html` points to `hypfmt_j.html`. Each
  record is a fixed 96-byte ASCII line, one event per line. In the zip member
  each line ends with LF, so a line takes 97 bytes, and every pinned member
  length is an exact multiple of 97.
- The fields this recipe uses (1-based columns):
  - col 1: record header. `J` = JMA hypocenter, `U` = USGS, `I` = other
    international agency.
  - cols 2-7: origin year and month. They are checked against the file's
    period.
  - cols 53-54: magnitude 1, format F2.1. Negative values use codes:
    `-1`..`-9` = -0.1..-0.9, `A0`..`A9` = -1.0..-1.9, `B0`..`B9` = -2.x,
    `C0`..`C9` = -3.x. Two blanks mean no magnitude. The undocumented code
    `-0` (negative zero, -0.0) occurs exactly once in the whole scope: a
    `J`/`V` record on 2016-04-23 07:14 in the Amakusa region, during the
    Kumamoto sequence. It is decoded as 0, as the sign of a value that rounds
    to 0.0. Each file counts these records as `neg_zero_fields` in
    `ingest_stats.json`.
  - col 55: magnitude-1 type. `J` = Tsuboi displacement magnitude on the old
    network. `D` = displacement magnitude following the Tsuboi formula. `d` =
    the same, from 2 stations. `V` = velocity magnitude consistent with D. `v`
    = the same, from 2-3 stations. `W` = moment magnitude (JMA CMT or another
    agency). `B` and `S` = USGS-type body-wave and surface-wave magnitudes. A
    blank means no magnitude.
- Files: `h199710.zip` (Oct-Dec 1997) and `h1998.zip` .. `h2024.zip`, 28
  files and 133,409,354 bytes in total. Each zip holds one deflated member
  named `hYYYY`. The members contain 4,962,227 records in total, from 16,284
  (Oct-Dec 1997) to 313,487 (2016).

`sources.tsv` pins the following for every file: zip size, member name,
member CRC-32, uncompressed size, record count, and Last-Modified. The member
values were read from each zip's central directory with 4 KiB tail range
requests on 2026-12-23. Full SHA-256 values are pinned for the two files that
were fetched during authoring. `download.sh` writes every file's SHA-256 to
`downloads/<id>/download_plan.tsv`. JMA sometimes revises recent years
(`h2024.zip` was last modified 2026-09-03), and a revision makes the size and
CRC pins fail loudly.

## Selection and conversion

- **Kept:** records with header `J` and magnitude-1 type `D`, `d`, `V` or
  `v`. Together these are the JMA magnitude Mj.
- **Dropped and counted per file** (`filtered/<id>/ingest_stats.json`,
  key `header:type`): blank magnitudes, `W` moment magnitudes, `B`/`S`
  magnitudes from foreign agencies (almost all of them on `U` records),
  `J`-type magnitudes if any appear, and every non-`J` header. The second
  magnitude field (cols 56-58) is never mixed in.
  - Realized over the full scope (4,962,227 records): 4,789,911 kept
    (J:V 3,699,844, J:v 1,068,003, J:D 21,774, J:d 290) and 172,316 dropped
    (J:blank 158,780, U:B 13,498, U:blank 21, J:J 11, U:W 4, U:S 1, J:W 1).
    The per-year drop share ranges from 1.6% (2019) to 7.5% (2002), and the
    per-file figures are in `ingest_stats.json`.
  - Moment magnitudes are excluded on purpose. In practice only one `J`
    record in the scope has a `W` magnitude 1, so this exclusion removes
    almost nothing.
- **Decoding:** digit pairs become `10*d1+d2`. `-n` becomes `-n`. `A n`,
  `B n`, `C n` become `-(10+n)`, `-(20+n)`, `-(30+n)`. `-0` becomes 0. Each value is written
  as one int8.
- **Fatal errors** (in `download.sh` validation, `build.sh` and `verify.sh`):
  - an undecodable magnitude field, such as ` 0`, ` 5` or `X9`
  - an unknown type letter
  - a blank value with a non-blank type, or the reverse
  - a record that is not a 96-char line ending in LF
  - an unknown header
  - an origin year or month outside the file's period
- The decoder is tested on synthetic records before every build and verify.
  The tests cover:
  - every code family, blanks, and foreign or `W` types, which must be
    dropped
  - the fatal cases
  - exact agreement between the build decoder (arithmetic) and the verify
    decoder (lookup table) on all 9,025 printable 2-byte fields

## Scope and homogeneity

- **One quantity.** Every value is a JMA magnitude, Mj of displacement or
  velocity type, in one unit on one 0.1 lattice. Mw and foreign-agency
  magnitudes are excluded.
- **Era.** On 1 October 1997 JMA started processing the unified national
  seismic network data, with waveforms from NIED, universities and others,
  together with MEXT (bulletin notes, `readme_j.html` / `readme_e.html`). Our
  scope starts exactly there. `h199710` (Oct-Dec 1997) is JMA's own release
  unit for the first quarter of that regime, so it is included. `h199701`
  (Jan-Sep 1997) and earlier files come from the older, sparser network and
  are excluded.
- **Within the era.**
  - From April 2016 the catalog also contains simplified and automatic
    hypocenters (flags k/s/A/a), so 2016+ files hold about twice as many
    events, more of them small. This shifts the Gutenberg-Richter
    completeness level, but the magnitude scale and lattice do not change.
  - 2011 is kept whole, Tohoku aftershock surge included.
  - The catalog also flags artificial events (blasts) and low-frequency
    events in column 61. These rows are kept, because their magnitude is the
    same Mj quantity.
- **Natural record.** One yearly catalog file is the agency's release unit.
  The 28 samples hold 15,536 (h199710) to 307,522 (h2016) values each,
  median about 136k. The total is 4,789,911 values = 4,789,911 bytes.
- **Stream character.** This is a low-cardinality, near-iid
  Gutenberg-Richter stream.
  - Range is -16..82 (Mj -1.6..8.2), with 98 distinct values over the whole
    scope and 66-90 per year.
  - Empirical order-0 entropy is 4.93-5.31 bits per year.
  - The most common value fills 4.0-6.0% of each file (5.8% in h2016) and
    4.8% of the whole scope (value 5 = Mj 0.5).
  - 7.1% of the values are negative.

## Novelty

There is no JMA or hypocenter recipe in `datasets/`, `staging/`, or
`attempts/dataset_status.tsv`. The nearest local family is
`earthquake_usgs`, which holds USGS ComCat magnitude, depth and related
fields as f64/u16 from a different agency and network, at a different width.
The card's Strict v2 probe on 4 prefixes returned STRONG (nearest family is
an EM302 water-column i8 set, fdist 0.231).

`tools/autocollect/zlsim.py gate` on the full build (2026-12-23) returned
verdict OK, with no redundant series, fill warnings or interleave warnings.
- best_bf is 1.558 (top op `zl.fse`), and the production gap is -6.7%.
- The nearest neighbour by features is EM302 water-column i8 (fdist 0.265,
  d_bf 0.19).
- The IDEAM Munchique SIGMET SQI u8 set compresses almost identically (d_bf
  0.006, c_top3 0.007), but its features are far apart (fdist 0.318 against
  the 0.15 threshold), so it is not a clone.

## License and residual risk

The JMA Legal Notice (<https://www.jma.go.jp/jma/en/copyright.html>) says
website Content "may be used in accordance with the terms and conditions of
use stipulated in Public Data License (Version 1.0)", and "The Terms of Use
are compatible with the Creative Commons Attribution License 4.0 ... Content
based on the Terms of Use may be used under the CC License in lieu of the
Terms of Use." The terms require a source citation and a statement that the
content was edited.

Residual risk: clause 2 ("No infringement of third party rights") warns that
third parties may hold rights to parts of the Content. The catalog is
computed from waveforms provided by NIED, universities and other bodies. No
third-party notice is attached to the hypocenter files, and the emitted
values are JMA's published catalog magnitudes, not the providers' data.

## Scripts

- `download.sh`: curl only. It resumes `.part` files, checks size, ZIP magic
  and SHA-256 (when pinned), then validates every file semantically with
  `scripts/jma_hypo.py validate`.
- `build.sh`: works from local files only. It runs the self-test, then
  writes `samples/<id>/jma_mj_tenths_i8/<file_id>.bin`,
  `index/<id>/samples.jsonl`, and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: re-derives every sample with the independent decoder and
  compares byte-exactly. It also checks the index fields, SHA-256 and
  min/max, the manifest's `sample_count` and `total_size_bytes`, and rejects
  constant or degenerate samples (fewer than 1,000 values or fewer than 20
  distinct values).

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/jma_hypocenter_catalog_magnitude_tenths_i8/`.
