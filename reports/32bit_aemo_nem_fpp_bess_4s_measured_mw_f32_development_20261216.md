# AEMO NEM FPP 4-second BESS measured MW float32 development

## Outcome

Accepted `aemo_nem_fpp_bess_4s_measured_mw_f32`. It holds 4-second SCADA active-power traces of grid-scale battery energy storage systems in Australia's National Electricity Market. The source is AEMO's Frequency Performance Payments (FPP) next-day `UNIT_MW` reports, column `MEASURED_MW`.

The only other AEMO family in the corpus is `aemo_nem_dispatch_regional_rrp_f64`. That recipe holds 5-minute regional reference prices (AUD/MWh) from a different MMSDM table. This recipe holds signed per-unit dispatch telemetry (MW) at 4 s. No local or downstream family holds per-unit grid-scale battery SCADA power. The nearest local power families are household and appliance consumption and EIA-930 hourly balancing-authority totals.

## Source and rights

- Source: AEMO NEMweb `Reports/ARCHIVE/FPPDAILY`, reports `PUBLIC_NEXT_DAY_FPPMW` (h1, 04:00:04-16:00:00) and `PUBLIC_NEXT_DAY_FPPMW_2` (h2, 16:00:04-04:00:00), table `FPP.UNIT_MW`.
- Download:
  - 38 nested daily members range-fetched from 6 pinned weekly archive zips, 2,966,211,722 bytes. Each member is pinned by offset, range length, CRC32 and inner size in `scripts/members.tsv`.
  - 3 MMSDM 2026-11 registration tables (DUDETAILSUMMARY, DUALLOC, GENUNITS), 421,907 bytes, pinned by sha256.
- Validation: `download.sh` stream-inflates both zip layers, checks both CRC32s, the report name, the half-day window and the END OF REPORT line count. It also re-derives the BESS DUID list from the registration tables.
- License: AEMO Copyright Permissions. "AEMO Material" covers reports created by AEMO and made publicly available. AEMO grants "general permission for anyone to use AEMO Material for any purpose", with attribution. The only exclusions are confidential documents and reports commissioned by others. This is the same evidence as the accepted `aemo_nem_dispatch_regional_rrp_f64`.

## Shape and conversion

Each natural record is one half-trading-day FPPMW report CSV of about 690 MB, covering ~488 units. A sample is the BESS block of one report.

**BESS DUID list.** 72 DUIDs that are `BIDIRECTIONAL` throughout the window and whose gensets are all `Battery Storage`. Excluded: hybrid MVSES1, battery components registered as GENERATOR, and all other technologies.

**Sample layout.** Each surviving DUID contributes a contiguous 10,800-value trace on the 4 s grid. Traces are concatenated in sorted-DUID order. The source's per-interval interleaving across units is undone in the build.

**Conversion.** `float(MEASURED_MW text)` is rounded to nearest binary32. Most values are already float32 SCADA readings printed to 8 dp. The rest lose at most half an ulp.

**Drop policy.** No sentinels or NaN are written. A (DUID, file) trace is dropped whole if:
- any slot is missing;
- a value is non-numeric;
- equal-version duplicates conflict;
- any `MW_QUALITY_FLAG` is outside {1, 2};
- one value fills 80% or more of the trace.

Flag-2 (suspect) values are kept as published: 10.3% of kept values.

**Drops over 2,622 present traces:**
- 431 for flag 0;
- 139 for idle or held;
- 138 for missing slots, all on 2026-11-25. Both 2026-11-25 reports lack ~2,775 (h1) and ~2,925 (h2) of each unit's 10,800 slots in the source, so they yield no sample.

## Accepted output

- Trading days: 2026-11-14 .. 2026-12-02 (38 report files, 36 realized)
- Pinned DUIDs: 72. 69 present in every file, 68 contributing at least one trace.
- Primary samples: 36
- Unit traces: 1,914 (16-65 per sample)
- Primary values: 20,671,200
- Primary bytes: 82,684,800
- Sample sizes:
  - minimum 172,800 values (2026-11-26 h1);
  - median 637,200 values;
  - maximum 702,000 values (2026-11-28 h1).
- Value range: -829.377 to +587.562 MW
- Largest per-sample exact-zero fraction: 8.8%
- Aggregate SHA-256 of the samples concatenated in path order: `69b3b4bfe0df356f46814f1e0fa8c89636d405383009a134e6ecf14081751c1b`

## Judge checks

- **Gate.** `gate.py` passes with no warnings: 36 samples, median 637,200 values, widths [32].
- **Verify.** `verify.sh` run by the judge exits 0. Its independent decode path (zlib, zipfile, csv.reader, array('f')) re-derives and byte-compares all 36 samples, then checks index fields, sha256, domain, dominance and manifest totals.
- **Build is local-only.** `build.sh` reads only `.data/downloads`. There is no network code in the Python scripts and no credentials in any script.
- **Raw-text check.** A pure-zlib peek at the raw CSV of the 2026-11-15 h1 member confirmed the header and the row layout. BRDDBES1 slots 0-11 in the 2026-11-14 h1 sample are bit-exact `float32(MEASURED_MW)`, not the 5-dp DEVIATION_MW.
- **Bytes.** Inspected with struct across several samples:
  - daytime h1 traces have negative means (charging) and evening h2 traces positive (discharging);
  - about 46-50% consecutive repeats (SCADA sample-and-hold);
  - 111k-179k distinct float32 words per sample;
  - no -0.0;
  - the -829 MW extreme fits the ~850 MW Waratah Super Battery (WTAHB1).
- **Duplicates.** A pairwise scan of all 1,914 traces found no duplicates. NESBESS1/2 share a held floor value in early files but diverge later, and MREHA1/2 are correlated co-sited units. Both are natural, not clones.
- **Totals.** Drop counts reconcile: 2,622 - 431 - 139 - 138 = 1,914. The DUID absence claims check out: CABESSA1, MOORABS1 and WEBESS1 are absent from FPP, and HVWWBA1 is always flag-0.
- **License.** Read by the judge from the Wayback snapshot of the AEMO copyright page.
- **Novelty.** `novelty.py` matches the host only (the RRP recipe). Type, instrument and archive queries return 0. The downstream 32-bit power families are household and BA load only. Strict v2 verdict is OK (nearest fdist 0.358, gap -2.25%), with no redundant series, sibling clones, fill or interleave warnings.
