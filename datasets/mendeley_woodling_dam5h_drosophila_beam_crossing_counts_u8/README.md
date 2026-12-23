# TriKinetics DAM5H Drosophila per-minute beam-crossing counts (uint8)

Source: Mendeley Data `8633hm46p5` version 1, *Sex- and strain-dependent
effects of ageing on sleep and activity patterns in Drosophila* (Nathan
Woodling, University of Glasgow, published 2024-01-02,
doi:10.17632/8633hm46p5.1). License: CC BY 4.0. The licence is declared in
the public API record, which `download.sh` re-checks on every run.

## Material

Fruit flies (Canton-S, w1118, Dahomey; mated females and males aged 2, 4, 6
and 8 weeks) are housed one per 65 mm glass tube in TriKinetics DAM5H
multibeam activity monitors: 32 tubes per monitor, 4 infrared beams per tube.
They run at 25 C on a 12:12 h light:dark cycle. DAMSystem3 writes one row per
minute per data type. `CT` is the total number of beam interruptions over the
4 beams, and `C1`-`C4` are the per-beam counts. `CBOE` rows give beam-position
occupancy. The R script `AnalysisScript1_DAM5H_CT_Woodling.R` in the deposit
names the 42 fields and confirms that CT holds the total counts.

There are 24 monitor files (`<strain>_Monitor<N>.txt`, about 12.4 MB each).
Each covers one strain, age and sex cohort, as listed in `All_Monitor_Info.csv`:

| strain | monitors | dates (2023) |
|---|---|---|
| Canton-S (CS) | 2-9 | 6-10 Jul |
| w1118 | 2-9 | June |
| Dahomey (Dah) | 5-12 | June |

## Output

One primary series, `dam5h_ct_beam_crossings_per_minute_u8`. Each sample is
one tube channel, which means one fly: the CT counts for every minute of the
recorded run, kept in stored order. The probed monitor CS_Monitor6 has 5,540
gap-free minutes (3.85 days), a maximum of 149 and 67% zeros. Samples are
named `<monitor_id>_chNN.bin`. The index rows carry auxiliary metadata:
genotype, age, sex, first and last minute, gap count, missing minutes,
min/max, distinct values, zero fraction and sha256. The light state and the
2-day analysis windows are not used as sample boundaries.

Exclusions:
- The `C1`-`C4` rows. They are symmetric single-beam siblings of CT, and CT
  equals their sum. `verify.sh` checks that identity for every minute.
- The `CBOE` rows (a different, derived quantity) and the leading `Ct`
  status-24 header row.
- Channels with fewer than 10 non-zero minutes over the whole run, which are
  empty tubes or flies dead at loading. Their number and identity are listed
  in `filtered/<id>/ingest_stats.json` and in the build log. No sample was
  padded or duplicated. Flies that die during the run are kept whole, with
  their zero tail.
- The 8 w1118 files open mid-record. Their first CT minute (index 2) has
  no `C1`-`C4` rows, so `verify.sh` cannot cross-check CT = C1+C2+C3+C4 for
  that one minute. It tolerates the case only at a file's first CT minute and
  only if all four rows are absent, then logs it. Every other minute of all
  24 files passes the identity. The CT value itself is native and is kept.
- Gaps: none in any of the 24 monitors. Any gap would be counted per sample,
  never interpolated.

Realized build: all 24 monitors, 768 samples (24 x 32 channels),
4,255,616 bytes in total. Run lengths are 5,540 minutes for the Canton-S
monitors, 5,507 for w1118, and 5,576 or 5,577 for Dahomey. No monitor has a
timestamp gap. No channel fell below the 10-non-zero-minute rule, so none was
dropped: every tube held a living fly at loading. Per-sample zero fraction
ranges from 0.04 to 0.98 (median 0.40). Four samples are more than 95% zero;
these flies most likely died during the run and are kept whole. The fewest
distinct values in any sample is 11, and the overall maximum is 149.

## Pipeline

- `download.sh`: fetches and validates the metadata JSON. It then fetches
  the 36,008,716-byte bulk zip, which is resumable and re-resolves the 302 to
  a 300-second presigned S3 URL on every attempt. The zip is checked against
  `scripts/dam_pins.py`: exact size, sha256 of the central directory tail,
  and CRC/size/offset of all 29 members. Each monitor file must inflate with
  a matching CRC, and its 42-field shape and monitor number are checked.
- `build.sh`: runs `selftest.py`, then `dam_build.py`, which uses stdlib
  `zipfile` and parser A.
- `verify.sh`: runs `selftest.py`, then `dam_verify.py`. That script uses
  its own raw-zlib member reader and parser B, which also checks
  CT = C1+C2+C3+C4. It byte-compares every sample, recomputes every index
  field and the degeneracy rules, and checks the manifest totals.

## Novelty and breadth

The corpus has no other insect locomotor or beam-break activity family. The
closest vocabulary entry is a mammal collar accelerometer activity count
(`movebank_lotek_collar_activity_xy_u8`). An early Strict v2 run of
`zlsim.py gate` on the 32 channels of CS_Monitor6 gave the verdict **OK**.
The nearest family was `tr_ood:phastcons100way_wib_code_u8` at fdist 0.357
(d_bf 0.25, c_top3 0.41), with no clone. The mode share was 0.75. The
production gap was -1.98%, and the top operation was `zl.sparse_num`.

On the full realized output (768 samples), `zlsim.py gate` (Strict v2)
returned the verdict **STRONG**. It found no redundant series and no sibling
clones. The nearest neighbour was
`local:usda_fia_p2veg_subplot_structure_cover_pct_u8` at fdist 0.42; the
threshold is 0.15. Next came GoldenCheetah cycling cadence at 0.43 and
`tr_ood:fbes_0p1mhz_u8` at 0.48. Best ratio 2.09, top operation
`zl.sparse_num`, production gap -0.91%, mode share 0.69.
