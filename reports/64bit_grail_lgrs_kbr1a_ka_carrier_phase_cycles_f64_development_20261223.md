# GRAIL LGRS KBR1A one-way Ka-band carrier phase float64 development

## Outcome

Accepted `grail_lgrs_kbr1a_ka_carrier_phase_cycles_f64` from the GRAIL LGRS Level-1A KBR1A release-04 daily products on NASA PDS Geosciences volume GRAIL_0101 (GRAIL-L-LGRS-3-CDR-V1.0).

This family is distinct from the accepted `grail_lgrs_kbr1c_ka_band_ranging_f64`:

- **KBR1C:** reads the Level-1B `level_1b/kbr1c_*` files. These hold the processed, filtered dual-one-way biased range, range rate and range acceleration at a 2 s cadence, extended mission only.
- **This recipe:** reads the Level-1A `level_1a/kbr1a_*` files. These hold the raw per-spacecraft received-minus-transmitted Ka-band carrier phase, in cycles, at 10 Hz. Both mission phases are covered, and the modular 1e8-cycle wraps are kept as published.

Novelty is labelled `new_content_same_modality`. Inter-satellite carrier phase already exists at 64 bits through the GRACE-FO LRI phasemeter family. Strict v2 measured the family STRONG.

## Source and rights

- Source: https://pds-geosciences.wustl.edu/grail/grail-l-lgrs-3-cdr-v1/grail_0101/level_1a/
- Format: DPSIS Table 18 "KBR1A Record Format". PDS3 STREAM ASCII, CRLF, 21-line header ending `END OF HEADER`.
- Integrity: the volume MD5 manifest `grail_0101_230316.md5` (2,948,426 bytes) is pinned by SHA-256 (`66193455...85ae`). Each product's served size and published MD5 are pinned in `sources.tsv`. Each label MD5 is pinned and checked against the manifest.
- License: CC0. https://science.data.nasa.gov/about/license says: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero."
  - GRAIL is a NASA Discovery mission (JPL), and its labels carry no restrictive notice.
  - The accepted KBR1C recipe uses the same volume on the same basis.

## Shape and conversion

- **Natural record:** one published KBR1A daily product for one spacecraft. A full day is about 857,100..865,900 records.
- **Scope:** `discover.sh` lists the 197 KBR1A dates in the volume manifest and picks 30 at indices round(i·196/29). It takes GRAIL-A for even i and GRAIL-B for odd i. Because only one spacecraft is taken per date, no epoch is duplicated.
- **Conversion:** a record is kept when its 16-digit product flags are exactly `0010000000000000` or `1010000000000000`. `float(field 7)` is then packed as `'<d'` in source order.
  - The optional SNR field is ignored; it appears on exactly 1% of records.
  - Nothing is unwrapped, detrended, differenced or filled.
- **Exclusions:** other flag patterns would be excluded and counted, and more than 1% per product is fatal. None occurred.
- **Quality flags:** records with quality flags set are kept, and their counts are indexed.

## Accepted output

| Item | Value |
|---|---|
| Products / primary samples | 30 (15 GRAIL-A, 15 GRAIL-B; 14 primary-mission, 16 extended-mission days) |
| Primary values | 25,223,300 |
| Primary bytes | 201,786,400 |
| Values per sample | min 271,500 (2012-03-01 A, partial day), median 865,800, max 865,900 |
| Downloaded bytes | 2,000,986,954 (.asc) + labels + 2.9 MB manifest |
| Records excluded | 0 |
| SNR-carrying records (field ignored) | 252,233 |
| Records with quality digit 7 (kept) | 27 |
| Published gaps (indexed, not filled) | 10 in 8 products: five of 10–100 s (Mar/Apr), five of 810–870 s (Sep/Oct, Dec) |
| Phase wraps | 16,888 |
| Concatenated primary SHA-256 | `7957fc2093f5370d140b53291ff8de5dc8578575a898063a319bb6e1c8e0a7ae` |

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/grail_lgrs_kbr1a_ka_carrier_phase_cycles_f64` reports PASS with no warnings.
- **verify.sh:** the judge's own run exited 0 in 40.7 s. Its separate reader re-derived all 30 samples byte for byte and re-checked every product's size and MD5.
- **Totals:** the judge recomputed the concatenated SHA-256, which matches `build_stats.json`. The wrap, SNR and gap totals and the median also match the manifest and README.
- **Bytes:** 5 samples were inspected with `struct`.
  - Non-wrap steps are −66,967..−66,939 (A) and +66,942..+66,967 (B).
  - Wrap jumps are 99,933,033..99,933,057, i.e. exactly 1e8 + step.
  - Second-difference stdev is about 0.001 cycles, which is genuine phase noise.
  - All 256 low-byte values occur with flat counts, and 100% of values are distinct.
  - No value is float32-representable, so float64 is native, not widened.
- **Source text:** 200k-line mid-file scans of 3 products (A/B, primary/extended mission) show uniform %.16g formatting, at most 16 significant digits. Quality flags are 00000000 and channel/antenna are always 50/11.
- **Homogeneity:** one unit, one 10 Hz lattice and one wrap convention. A and B differ only by sign, which is constant within each sample, and are measured on different dates.
- **Rights:** the judge opened the NASA license page and confirmed the CC0 statement. A PDS3 label was checked for restrictive notices and had none. No credentials appear in any script, and `build.sh` uses local files only.
- **Novelty:** checked with `novelty.py` URL and term matching (run through a /tmp wrapper because `--url` crashes on a malformed URL elsewhere in the corpus), plus `--type`/`--instrument`/`--archive` and `--vocabulary`. The only same-path recipe is KBR1C (`level_1b`); no use of `level_1a` exists locally, in the registry, in the ledger or downstream.
- **Strict v2 (driver):** STRONG. The nearest family is `tr_train:sao_sra0` (fdist 0.081, d_bf 2.7%), but c_top3 is 45.7% and the gaps are −15.76 vs −5.06, so it is not a clone. Redundant, sibling, fill and interleave lists are empty.
