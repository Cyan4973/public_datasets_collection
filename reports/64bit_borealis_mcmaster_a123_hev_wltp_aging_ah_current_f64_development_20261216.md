# A123 LFP HEV WLTP aging: Ah counter and cell current float64 development

## Outcome

Accepted `borealis_mcmaster_a123_hev_wltp_aging_ah_current_f64` from the Borealis Dataverse record doi:10.5683/SP3/23MFNE, version 1.1. The record is "Battery Aging Dataset for HEV Drive Cycles applied to 2.5Ah A123 LFP Cells" by Anselma, Kollmeyer, Lempert and Zhao (McMaster University / Politecnico di Torino).

The recipe emits two float64 primary series. Each sample is one WLTP drive-cycle test file:
- `ah_counter_f64` is the Digatron cycler amp-hour counter `meas.Ah`, which resets at each test file.
- `cell_current_f64` is the measured cell current `meas.Current`.

This family is distinct from `kollmeyer_panasonic18650pf_drive_cycle_voltage_f64`. That recipe has the same PI and cycler, but a different cell and dataset, and it emits terminal voltage only. No battery current or charge-counter series exists in the local or downstream corpus at any width.

## Source and rights

- Dataverse record: version 1.1, released 2023-09-11, 5 datafiles, all `restricted=false`.
- `2-95k km case.zip`: datafile 652693, 855,456,121 B, md5 `a2703a445983e3579f34e0a7378e01e5`.
- `3-206k km case.zip`: datafile 652694, 1,235,991,595 B, md5 `fbafcafcc44a5fa6ad97d6063b94b3fd`.
- Central-directory blobs, sha256-pinned:
  - 652693: 65,166 B, `835b2859…0a07`
  - 652694: 96,967 B, `7981c26d…2b1439`
- README: datafile 652728, 7,746 B, md5 `3895be39f028e7d77c4833db4fa8a5c2`.
- License: the Dataverse field `latestVersion.license.name` is **CC BY-SA 4.0**; I re-checked it live on 2026-12-16. The bundled README states CC BY 4.0. Both are permissive, and the manifest records the stricter one.
- Access is anonymous. Datafile URLs redirect to presigned `olrc2.scholarsportal.info` URLs that honour Range.

## Shape and conversion

The natural record is one WLTP test file: 20 consecutive HEV WLTP power-profile repetitions, each followed by an SOC re-adjust charge, logged at about 1 s.

`download.sh` range-fetches only the 351 selected `.mat` members, 1,016,216,799 B in total, as slices of the form `[local header offset, next local header offset)`. Each slice must return HTTP 206 with the exact length, a matching local header and a CRC32-valid raw-deflate payload. The 300k km case zip is not used.

Each member is inflated and its MAT v5 `miCOMPRESSED` struct `meas` is walked with the repository's `kollmeyer_mat`, imported rather than forked. The walker requires:
- an `IM` little-endian header;
- the exact eight-field list;
- `Ah`, `Current` and `Time` stored as N×1 `miDOUBLE` of equal length.

The 8-byte words are written unchanged as little-endian float64.

Rows removed and files excluded:
- **Blank rows:** rows where Ah and Current are both NaN (cycler event rows) are dropped from both series. That is 946 rows in 24 files, at most 0.39% of any file. A lone NaN, an infinite value or an out-of-window value is fatal.
- **Time-rewound files:** six members whose Time column runs backwards are dropped whole. Three have light 3-row re-logs and three have heavy re-interleaving. They are pinned in `EXCLUDED`, and preflight re-confirms on every run that each still fails exactly the Time-order check.

Not emitted: Voltage, Power, Wh (stored as uint8), temperature, Time and TimeStamp.

## Accepted output

- Kept files: 345 per series (140 from 95k, 205 from 206k), out of 351 selected.
- Primary samples: 690.
- Primary values: 76,259,974 (38,129,987 per series).
- Primary bytes: 610,079,792 (305,039,896 per series).
- Sample length: minimum 14,606 values, median 109,032, maximum 125,787.
- Ah range: -0.3794..0.5448 Ah.
  - 95k median file range: -0.1335..0.5321.
  - 206k median file range: -0.1062..0.3747.
- Current range: -45.9301..19.9941 A, of which 20,946,608 values are negative.
- Lattice: 100% of values are exact at 4 decimals. Current's underlying ADC step is about 2.5 mA.
- Strict v2: **STRONG**.
  - `ah_counter_f64`: best_bf 18.76, gap -13.0%. Nearest is `tr_ood:gia_vertical_displacement_f64` at fdist 0.164 and d_bf 0.080, so not a clone.
  - `cell_current_f64`: best_bf 23.90, gap +4.0%. Nearest is `beijing_air_quality_uci:air_temp` at fdist 0.43.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I ran `gate.py` myself. It passed with no warnings: 690 samples, 76,259,974 values, median 109,032, width 64.
- **verify.sh:** I ran it myself. It exited 0 in 82 s with byte-exact re-decode of all 345 members, matching index rows, stored-word min/max and manifest totals. `build.sh` reads only `.data/downloads`.
- **Bytes:** I inspected 6 samples per series and then ran a full pass over all 690 with `struct`.
  - Ah behaves as a signed sawtooth accumulator that resets to 0.0 at the start of each file.
  - Current shows the motif-repetitive WLTP profile.
  - Only 0.48% (Ah) and 0.60% (Current) of values are float32-representable, so nothing was widened.
  - The 61,443 negative zeros in Ah are verbatim MATLAB rounding artifacts.
  - Per-sample mode share is at most 1.4% (Ah) and 12.5% (Current).
  - Distinct values per sample: 4,508–7,097 (Ah) and 1,945–10,172 (Current).
- **Near-duplicates:** with lzma conditional compression, a second file costs 64–96% of its standalone size after its neighbour has been seen, against 0.2% for an identical file. Samples are distinct natural logs.
- **Ah vs Current:** Ah tracks the trapezoid integral of the 1 s Current. The median one-step residual is under one 0.1 mAh step, and the p99 is about 15–25 steps. Ah is a cycler-integrated source column, not a local derivation. Strict v2 measures the two series as distinct regimes and not siblings, and Ah has the larger production gap. Each series alone clears every floor, so Ah does not inflate volume. Both are kept.
- **Width honesty:** these are publisher-stored MATLAB doubles on a decimal print lattice. That is the same situation as the accepted `kollmeyer_panasonic18650pf_drive_cycle_voltage_f64` (5-decimal) and `hamsci_grape1_wwv10_doppler_frequency_f64` (1 mHz lattice).
- **Rights:** the live Dataverse API shows CC BY-SA 4.0 with all files unrestricted. No credentials appear in any script, and no personal data is emitted.
- **Novelty:** `novelty.py` with the URLs and the distinctive terms (A123, WLTP, amp-hour, 23MFNE, ANR26650) found no prior recipe, registry row or downstream entry for this source. The `--type`, `--instrument` and `--archive` lookups each returned 0. Labelled `new_quantity` because the Digatron instrument line is already in the corpus.
