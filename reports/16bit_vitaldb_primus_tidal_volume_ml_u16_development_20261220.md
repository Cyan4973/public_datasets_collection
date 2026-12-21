# VitalDB Draeger Primus measured tidal volume uint16 development

## Outcome

Accepted `vitaldb_primus_tidal_volume_ml_u16`. Each sample is one surgical case's complete `Primus/TV` numerics track: the measured tidal volume in integer mL that the Draeger Primus anaesthesia workstation ventilator reports through Vital Recorder about every 7 s. The data comes from the CC BY 4.0 VitalDB open dataset (Seoul National University Hospital, non-cardiac surgery).

This is the third VitalDB family and the first ventilation-volume quantity in the corpus. The other two VitalDB families are `vitaldb_solar8000_etco2_mmhg_u8` (capnometry) and `vitaldb_orchestra_rftn20_infusion_rate_f32` (infusion pump rate). Each uses different track objects and a different quantity. Only the `trks` metadata index is shared. The earlier rejected `physionet_vitaldb_primus_awp_u16` was a 62.5 Hz airway-pressure waveform and was a Strict v2 clone of FLIR counts. This breath-level volume series is a different quantity and process, and Strict v2 measured it OK.

One repair cycle was used. The first judge found that case 5617 (2,680 values) is a provider-side truncated duplicate of case 980: its values equal the first 2,680 of case 980, with the same timestamps. A prefix-duplicate rule now drops it, and verify implements that rule independently.

## Source and rights

- Source: VitalDB open dataset API, `https://api.vitaldb.net/` (static S3 objects behind CloudFront, last modified 2023-01-21).
- Track index: `https://api.vitaldb.net/trks`, 13,857,879 bytes, sha256 `6bfda7ac524f2f219673b893e7d62e526c45e8f2daa02c47fc4442e613efd0bd`. It holds 486,449 track rows; exactly 6,018 have `tname == "Primus/TV"`.
- Track objects: 6,018 objects at `https://api.vitaldb.net/<tid>`, totalling 45,925,441 bytes. `sources.tsv` (sha256 `70ddfe61…6244`) pins each object's caseid, tid, size and MD5 (the single-part S3 ETag). `download.sh` rejects any size, MD5, gzip-magic or header mismatch and writes a per-file sha256 ledger.
- License: CC BY 4.0. vitaldb.net/dataset says: "The dataset will be released to Users under a Creative Commons Attribution 4.0 International (CC BY 4.0) license." The data was de-identified by the provider (SNUH IRB H-1408-101-605), and re-identification is forbidden. Only the anonymous caseid and the TV values are used.

## Shape and conversion

- Natural record: one case's `Time,Primus/TV` gzip CSV. Each sample is that track's value column in stored row order, written as little-endian uint16. Time is not emitted.
- Width: Vital Recorder stores float32 holding integer values, so narrowing to uint16 is exact. 94% of values exceed 255, which makes uint16 the native width.
- Export duplicates: a row identical to the row just before it, in both the Time and value tokens, is collapsed (5,598 rows overall). This restores the ~7 s cadence in cases 3865 and 5595, which export every row twice after a certain point.
- Case drops:
  - cases with fewer than 1,000 values (2,128 short operations);
  - zero share or mode share above 0.5 (none dropped);
  - an exact duplicate payload (case 5327, which repeats case 1773 with shifted timestamps);
  - a proper-prefix duplicate (case 5617, contained in case 980).
- No blank or invalid tokens. No sentinel. Values below 20 mL and above 2,000 mL are native transients and are kept.

## Accepted output

- Source tracks decoded: 6,018
- Primary samples: 3,888
- Primary values: 7,742,624
- Primary bytes: 15,485,248
- Values per sample: minimum 1,000, median 1,797, maximum 8,703
- Range: 3 to 3,323 mL; no zeros; 2,029 distinct values; population mode share 0.48%
- Value tails: 7,041 values below 20 mL, 1,343 above 1,500, 310 above 2,000, 7 above 3,000
- Per-case mode share: median 0.038, p95 0.073, max 0.282
- Prefix pairs: `[[5617, 980]]`
- Aggregate sha256 of the per-sample sha256 values, in caseid order: `33fcf67e5a15cd4e4cbd73e145b034ec9dbeed364faf75ac6f40e28a882a7704`
- Strict v2: OK. best_bf 2.036 (top operation `zl.delta_int`), gap_pct -1.77. The nearest family is `ncnr_bt1_powder_diffraction_counts_u16` at fdist 0.2346 and d_bf 0.15. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`: run by the judge. It passes and reproduces the aggregate hash, the drop counts and the prefix pair. Its byte-lexicographic prefix check is logically sound: in sorted order, every extension of a payload P forms a contiguous run right after P. It also re-checks that no emitted file equals or is a prefix of another.
- Bytes: all 3,888 samples were read with `struct`; sizes, hashes and min/max match the index. Per-case medians run from 235 to 581 mL (p1 to p99), delta entropy is 6.45 bits, and the excerpts show the expected induction, plateau and emergence structure.
- Overlap scan: an independent 32-value window scan over all 6,018 source tracks finds only 874/2640 (both dropped as short), 980/5617 and 1773/5327. Only one case of each pair is kept, so the README's 48-value scan claim is confirmed.
- Rights: CC BY 4.0, read by the judge on vitaldb.net/dataset. No credentials in any script. `build.sh` and `verify.sh` use no network.
- Novelty: `novelty.py --url` crashes on a bracketed URL elsewhere in the corpus. The tolerant re-run matches only the two accepted VitalDB recipes, which use different tracks. Terms and breadth keys show no tidal-volume family locally, in the registry, the ledger or downstream.
