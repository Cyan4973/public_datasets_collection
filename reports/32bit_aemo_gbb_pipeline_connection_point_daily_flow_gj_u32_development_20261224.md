# AEMO GBB pipeline connection-point daily gas flow uint32 development

## Outcome

Accepted `aemo_gbb_pipeline_connection_point_daily_flow_gj_u32` after one repair cycle.

This is the first gas-network family in the corpus. It holds the daily metered natural-gas quantity at every transmission-pipeline connection point on Australia's east-coast and NT grids, as reported to AEMO's Natural Gas Services Bulletin Board (GBB). The five accepted AEMO recipes are all NEM electricity (dispatch RRP, DISPATCHLOAD, DispatchIS constraints, FPP BESS MW, next-day offers), and none uses the GBB.

The cycle-1 judge found that the source reports some physical flows more than once:
- At pipeline-to-pipeline interconnects, both adjoining operators report the same metered quantity.
- The Forbes, Parkes, Narromine and West Dubbo delivery streams share one figure.

The repair added a pinned, independently verified mirror-duplicate exclusion. It drops exactly the 37 predicted series.

## Source and rights

- Source: AEMO NEMweb `Reports/CURRENT/GBB/`, report `GasBBPipelineConnectionFlow`:
  - `GasBBPipelineConnectionFlow_2018_2023.zip`: 16,601,435 B, SHA-256 `d6640474af1bd756c1184696384f53a0cfbedfb7c70c39ae8c4f3c27640770ca`, Last-Modified 2026-11-29.
  - `GasBBPipelineConnectionFlow_2023_2028.zip`: 11,601,725 B, SHA-256 `79db6985d0f27f8cd7ed6850557bb5672557bab824efc036b57d996295628ec5`, Last-Modified 2026-12-24.
- Pinning: AEMO republishes both zips in place and publishes no checksum. Content is pinned by the gas-date cutoff of 2026-11-30, and fetched hashes are recorded in `fetch_provenance_*.json` and `SHA256SUMS`, not enforced.
- License: AEMO Copyright Permissions. "AEMO confirms its general permission for anyone to use AEMO Material for any purpose, but only with accurate and appropriate attribution". The only exclusions are confidential documents and reports commissioned by others. The text was re-read via Wayback snapshot 20251228101817, the same evidence as the accepted `aemo_nem_*` recipes.
- Downloads are anonymous HTTPS. There is no personal data.

## Shape and conversion

- **Natural record:** one `(ConnectionPointId, FlowDirection)` key, holding its complete gas-day-ordered history of `Quality = OK` days. One gas day has only about 580 rows across all points, so the point history is the natural boundary.
- **Conversion:** `ActualQuantity` is a TJ string with exactly 3 decimals. It is stored exactly as `uint32` GJ = `int(whole)*1000 + int(frac)`, with no float step, packed `<I`.
- **Missing data:** NIL and absent days are skipped and recorded per sample and in `gaps.jsonl`, never filled.
- **Exclusions:**
  - 12 constant (all-zero) keys.
  - 37 mirror duplicates under the pinned rule. Samples are visited by (value_count desc, id asc, direction asc). A candidate is dropped against the first kept series when all three hold:
    - shared OK days ≥ 0.90 × its value count;
    - at least 30 informative days (either series non-zero);
    - exact equality on at least 99% of the informative days.
- **Rows read:** 999,946 + 692,853. 13,799 rows after the cutoff were dropped and 1,358 NIL days skipped. There are 0 duplicate rows.

## Accepted output

- Keys: 614. Samples: 565 (412 DELIVERY, 153 RECEIPT).
- Primary values: 1,564,286. Primary bytes: 6,257,144.
- Sample length: median 2,985 (the full span), min 30, max 2,985. 32 samples have fewer than 1,000 values.
- Values: 0 to 1,720,002 GJ. 9.5% of values and 166 samples exceed 65,535, and none reaches 2^24.
- Zero fraction: 22.5%. 50 samples are more than 90% zeros and 10 more than 99%; they are kept as genuine, rarely used points.
- Missing days: 3,744 inside spans, in 579 gap runs over 61 samples. No gas day is missing globally.
- Mirror duplicates excluded: 37 series, 92,728 values. Equal fractions range from 0.993 to 1.0.
- Strict v2: OK.
  - Best depth-3 ratio 2.80 (`zl.range_pack`), mode share 0.56, production gap -4.4%.
  - Nearest neighbour is `tr_ood:scryfall_card_metrics_u32` (fdist 0.239, d_bf 0.012, c_top3 0.047, not a clone).

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I re-ran `verify.sh`; it passed (about 4 minutes). It uses an independent decode path (raw deflate with CRC check, DictReader, digit-wise parser). It re-implements the mirror rule and matches all 37 records. It checks every kept pair in both directions for (a) to (c), finds no byte-identical files, and byte-compares all 565 samples. `build.sh` uses only local files.
- **Bytes:** I decoded all samples with `struct`. Ranges and quantiles fit daily GJ flows, and the last-digit distribution shows a genuine 1-GJ lattice. A raw-CSV spot-check (1303047 DELIVERY, 1404018 DELIVERY, first 6 days) matches the stored values exactly. The README counters (zero fractions, gap runs, short samples, the multi-FacilityId key 1404260) match the index.
- **Residual near-mirrors:** I scanned with an inverted index.
  - No kept pair meets the 99% rule.
  - About 15 series (2.1% of values) agree with another kept series on 95–99% of informative days, and about 36 (~6%) agree within 1% on 95% or more.
  - These are interconnects metered by both operators whose readings genuinely diverge on some days. The cycle-1 judge evaluated T=0.95 and T=0.90 and pinned 0.99 deliberately, so this is accepted as a documented limitation, not a defect.
- **Rights:** I fetched the Wayback snapshot of the AEMO copyright page myself and confirmed the quoted grant and its exclusions.
- **Novelty:** `novelty.py` type/instrument/archive return 0 families. `--url` crashes on a stored URL (a tool bug), so I grepped `datasets/`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` by hand: no GBB anywhere. Labelled `new_source`, since daily per-station metered series exist elsewhere.
- **Breadth:** Strict v2 OK. The earlier STRONG verdict (fdist 0.52) came from a different evenly spaced file subset, before 37 files were removed. Both runs are clear of every clone threshold.
