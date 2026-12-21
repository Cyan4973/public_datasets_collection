# Fiskeridirektoratet ERS DCA catch round weight (kg), uint32

Norwegian fishing vessels of 15 m and over (12 m in Skagerrak) must report every
fishing operation in the electronic logbook (ERS). The daily DCA message
(Detailed Catch and Activity) carries, for each haul/set and species, the
skipper's at-sea estimate of the catch in kilograms of round (live) weight:
the `Rundvekt` field. This recipe collects that single field.

Unlike weighed landings (sales notes) or scientific survey catches, these are
human estimates: integer kg with strong round-number modes (10, 20, 50, 100,
200 ... kg; about 15% of values are multiples of 100) and a heavy tail up to
about 1.5 million kg for pelagic hauls, so the upper 16 bits of uint32 are used.

## Source and license

- Page: <https://www.fiskeridir.no/statistikk-tall-og-analyse/data-og-statistikk-om-yrkesfiske/apne-data-elektronisk-rapportering-ers>
- Files: `https://register.fiskeridir.no/vms-ers/ERS/elektronisk-rapportering-ers-YYYY.zip`,
  one per calendar year. 2011-2025 are used (15 closed years); 2026 is still
  being appended and is excluded. The 2025 file was last modified 2026-01-31
  (one-month publication delay) and is pinned like the others.
- License: the page states "All bruk av data fra Fiskeridirektoratet er
  underlagt Norsk lisens for offentlige data (NLOD)". `download.sh` checks that
  sentence on every run.
- Field documentation: `datadokumentasjon-ers-rapport-varnivaa-5-140121.pdf`
  (pinned by SHA-256).

Each zip holds four CSV members (POR, DEP, DCA, TRA). Only
`elektronisk-rapportering-ers-YYYY-fangstmelding-dca.csv` is read. It is
semicolon-separated UTF-8 with BOM and CRLF, with 114 columns (same header in
2011, 2016, 2020, 2025). One row is one catch line (or one activity row
without catch), denormalised with message, haul and vessel attributes.

## Message versions

The documentation says a new `Meldingsversjon` "fully replaces the previous
version". The published files already contain almost only final versions: in
2025, 69,510 message lineages have one Melding ID each, except 4 that still
also hold an earlier version (e.g. v1 and v3 of the same hauls). The rule used:

- lineage = (`Radiokallesignal (ERS)`, `Meldingsår`, `Meldingsnummer`)
- the Melding ID with the highest (`Meldingsversjon`, `Melding ID`) wins
- rows of other Melding IDs in the lineage are dropped and counted
  (`rows_superseded_dropped` in `filtered/<id>/ingest_stats.json`; 17 rows in
  2025)

Rows that differ only by attributes such as individual whale numbers or
separate bluefin-tuna lines are distinct catch lines in the source and are
kept. No join is performed, so there are no join duplicates.

## Output

- One series, `ers_dca_catch_round_weight_kg_u32`: one little-endian uint32 per
  kept catch line with a non-empty `Rundvekt`, in published row order (no
  sorting or aggregation), one sample per year:
  `samples/<id>/ers_dca_catch_round_weight_kg_u32/ers_dca_YYYY_rundvekt_kg_u32.bin`.
- Empty `Rundvekt` (no-catch activity rows) is skipped. Reported zeros are kept.
  A non-integer value in a kept row is fatal.
- Not emitted: positions, times, durations, distances, depths, gear, IDs, or
  vessel attributes.

Probe on 2025: 360,666 rows, 334,236 values, 15,839 distinct, median 192 kg,
max 1,489,205 kg, 4,305 values > 65,535, 1,452 zeros, 409 harpoon (whale)
lines.

Realized build (2026-12-21): 15 samples, 4,703,735 values, 18,814,940 bytes.
Per year 273,671-359,959 values, 15,839-18,823 distinct, median 192-405 kg,
4,305-6,807 values > 65,535, 15-26% nonzero multiples of 100. Superseded-version rows
dropped per year: 1-104 (total 512). The year maxima are 1.1-3.2 million kg,
except 2012, which holds 4,000,000 and 8,000,000. Those are almost certainly
skipper entry errors, but they are published values and are kept unchanged.

## Run

```bash
bash staging/fiskeridir_ers_dca_haul_catch_round_weight_kg_u32/download.sh   # ~404 MB
bash staging/fiskeridir_ers_dca_haul_catch_round_weight_kg_u32/build.sh
bash staging/fiskeridir_ers_dca_haul_catch_round_weight_kg_u32/verify.sh
```

`zip_sha256.txt` pins each zip's SHA-256 (recorded after the first full download).
`years.tsv` pins each zip's size and the DCA member's name, sizes, CRC32 and
offset (read from the zip central directories by range requests on
2026-12-21). If the publisher revises a closed year, `download.sh` fails on the
size check, and `years.tsv` must be re-pinned deliberately.
`verify.sh` re-derives every sample through a separate code path and checks
bytes, index fields, manifest totals and degeneracy.

## Redundancy check

`tools/autocollect/strict_v2.py gate` (2026-12-21) gave the verdict STRONG,
with no redundant series and no fill or interleave warnings. The nearest
neighbour is tr_ood `kepler_ffi_orig_raw_counts_i32` (fdist 0.488, d_bf 0.127),
then `imdb_num_votes_u32` (fdist 0.493). Best bruteforce ratio is 3.04
(top op `zl.tokenize_numeric_sorted`); the production gap is -1.12%.
