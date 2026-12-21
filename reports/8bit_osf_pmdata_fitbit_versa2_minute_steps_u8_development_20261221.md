# PMData Fitbit Versa 2 per-minute step counts uint8 development

## Outcome

Accepted `osf_pmdata_fitbit_versa2_minute_steps_u8`. The recipe stores per-minute step counts from the Fitbit Versa 2 wrist trackers of all 16 participants in PMData: A Sports Logging Dataset (Simula Research Laboratory, OSF project `vx4bk`). Values are native integers stored as uint8, one sample per participant, in published record order.

This is the first wearable step-count family in the corpus. It differs from the accepted `zenodo_mturk_fitbit_heartrate_u8` recipe, which is heart rate in bpm from a different study. It also differs from the motion-rate families `goldencheetah_opendata_cycling_cadence_u8` (cycling cadence) and `movebank_lotek_collar_activity_xy_u8` (animal collar activity counts).

## Source and rights

- Source: OSF node `vx4bk` (DOI 10.17605/OSF.IO/VX4BK), folder `/pmdata/` (`5e99d05ef135350590d5316d`) → `pNN/fitbit/steps.json`
- Files: 16, all OSF version 1, modified 2020-04-18, 78,809,287 bytes in total. Each file's size and sha256 are pinned in both `scripts/pmdata_steps.py` and `manifest.toml`, and are checked against the live OSF metadata at download time.
- License: the OSF node links license `563c1cf88c5e4a3877f9e96a`, "CC-By Attribution 4.0 International" (https://creativecommons.org/licenses/by/4.0/legalcode). The files sit in that node's osfstorage.
- Citation: Thambawita et al., "PMData: A Sports Logging Dataset", MMSys '20, 231-236, https://doi.org/10.1145/3339825.3394926
- Safety: participants appear only as pseudonymous ordinals (p01-p16). The data is flagged personal/sensitive, the same treatment as the accepted Fitbit heart-rate recipe. Only the step value is emitted. The recipe never fetches heart rate, sleep, exercise, food images, Google Forms or PMSys data.

## Shape and conversion

Each natural record is one participant's complete `fitbit/steps.json`, a JSON list of `{dateTime, value}` minute records.

- Each value must be an ASCII digit string no larger than 255; anything else fails the build.
- Values are written one byte per record in file order. Nothing is sorted, resampled or zero-filled, and timestamps are not emitted.
- Only exact duplicate `(dateTime, value)` records are removed: 559 in total (p01 159, p06 183, p13 217). Each set comes from a short doubled-write burst on one or two days.
- p01 has 67 timestamps with two different values. Both records are kept and reported.
- p01's export is a full minute grid. The other participants' exports leave out minutes (gaps of 2 minutes up to several days); these gaps are reported in the index and never filled.

## Accepted output

- Primary series: `fitbit_steps_per_minute_u8` (uint8, native_numeric)
- Samples: 16, the whole PMData population
- Primary values and bytes: 1,534,146
- Smallest sample: 48,412 values (p13)
- Median sample: 89,719.5 values (gate median; 92,982 by verify's upper-median)
- Largest sample: 218,677 values (p01)
- Value range: 0-219. The maximum 219 is in p01; every other participant is at or below 186.
- Zero share: 0.621 overall, 0.491 (p06) to 0.835 (p16) per sample
- Distinct values: 188 overall
- Per-sample H0: 1.55 to 4.27 bits; zlib-9 ratio 0.217 to 0.554
- Strict v2: verdict OK. Nearest neighbour is local `zenodo_livox_mid360_driving_reflectivity_u8` at fdist 0.389 (d_bf 0.30, c_top3 0.41). Own depth-3 best_bf is 2.35 (`zl.sparse_num`) and the production gap is -0.07%. No redundant series, no sibling clones and no interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/osf_pmdata_fitbit_versa2_minute_steps_u8` → PASS with no warnings.
- **Verify:** ran `bash staging/.../verify.sh` myself and it passed. The independent regex tokenizer matched every `{` in all 16 files, and bytes, index fields, hashes, pins and manifest totals all agree.
- **Local-only build:** `build.sh` only parses the local, pinned downloads.
- **Bytes:** compared p01, p02, p06, p13 and p16 with their source JSON using stdlib Python.
  - Stored bytes equal `int(value)` in file order.
  - The distributions look like real step data: zero-inflated, with walking bouts around 100-120 and a clean running bout at 150-165 steps/min in p13.
  - All samples are distinct, and none is degenerate.
  - Gap analysis: the records next to 2-4 minute gaps are mostly zeros, and zeros are never synthesized.
- **Duplicates:** located all removed duplicates and the conflicting pairs. They come from localized double-write bursts, and removing the 559 exact duplicates is a sound deterministic cleanup.
- **Rights:** queried `api.osf.io/v2/nodes/vx4bk/` and its license endpoint myself and got CC BY 4.0. The p01 `steps.json` listing entry points back to node `vx4bk`.
- **Novelty:** term and breadth-key checks found no step-count family locally, in the registry, in the ledger or downstream.
  - `novelty.py --url` crashes on osf.io URLs (an `Invalid IPv6 URL` tool bug), so I grepped manifests instead. osf.io appears only in `goldencheetah_opendata_cycling_cadence_u8` and `osf_preprints`, which are different OSF projects.
- **Fill warning:** justified. p16's 83.5% zero share is device-reported sedentary or sleep minutes, not fill.
- **Sample count:** 16 is below the soft ~20 guidance but is the entire source population.
