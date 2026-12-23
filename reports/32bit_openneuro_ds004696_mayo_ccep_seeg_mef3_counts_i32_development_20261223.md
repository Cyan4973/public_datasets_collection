# OpenNeuro ds004696 Mayo CCEP stereo-EEG MEF 3.0 si4 counts int32 development

## Outcome

Accepted `openneuro_ds004696_mayo_ccep_seeg_mef3_counts_i32` from the CC0 Mayo Clinic HAPwave dataset (OpenNeuro ds004696 v1.0.1).

It is the first intracranial EEG family in the corpus. The 32-bit electrophysiology already accepted is scalp BioSemi EEG counts (`openneuro_ds002778_biosemi_rest_eeg_counts_i32`) and CTF MEG (`openneuro_ds004212_things_meg_ctf_i32`). The only earlier iEEG attempt, `dandi_000574_human_mtl_macro_ieeg_f64`, held processed float64 epochs and was rejected as a Strict v2 clone. This recipe takes the native integer storage of a clinical SEEG system instead. Strict v2 rates it STRONG: nearest family at fdist 0.4645, production gap -2.51%.

The first build passed every check but misdescribed the +131071 value, so it went through one repair cycle. The repair changed only the documentation and the index/verify fields. The 24 payloads stayed byte-identical.

## Source and rights

- Source: the anonymous public OpenNeuro S3 bucket `s3://openneuro.org/ds004696/`. Every object is requested with `?versionId=` and pinned by key, size and MD5 in `files.tsv`.
- Download: 81 objects, 217,082,327 bytes:
  - `dataset_description.json`;
  - 8 `channels.tsv` files;
  - the `.tmet`, `.tidx` and `.tdat` files of the 24 selected channels.
- License: CC0. The pinned `dataset_description.json` (MD5 `f03d87f056f93b3df14c91bdfe4d422b`) reads `"License": "CC0"`, Name `HAPwave_bids`, DatasetDOI `doi:10.18112/openneuro.ds004696.v1.0.1`. The dataset README states the Public Domain Dedication (CC0 1.0). Citation of Ojeda Valencia et al. 2023 (J Neurosci) is requested but "not legally required".
- Safety: de-identified clinical recordings. The MEF subject and session fields read `not_entered`. Only voltage codes are emitted.

## Shape and conversion

- Natural record: one whole SEEG contact channel of one subject's single CCEP run, i.e. one `.timd` directory with a single `.segd` segment. One record becomes one sample, with no tiling.
- Selection (`scripts/discover.py select`, reproducible from metadata only):
  1. Per subject, take the `channels.tsv` rows with type SEEG and status good (1,389 in total).
  2. Natural-sort them.
  3. Keep the channels whose tmet range exceeds int16 (813).
  4. Take 3 channels at ranks floor((2k+1)n/6).
- Excluded: scalp EEG, ECG, bad channels and the sibling ds004624.
- Decode: a pure-stdlib port of meflib `RED_decode`, which range-decodes difference bytes with -128 keysample escapes into si4. For every block the build checks:
  - the CRC-32 Koopman checksum;
  - no encryption, scale 1.0 and no detrend;
  - exact consumption of difference_bytes;
  - a match with its `.tidx` entry (offset, start sample, count, bytes, flags, max and min).
  Channel totals are checked against `.tmet`: fs 2048, ucf 0.2658386864277569 uV, one discontinuity, and the native extrema under a per-subject sign convention (inverted for sub-01..07, direct for sub-08).
- Output: si4 codes unchanged as little-endian int32, with no scaling, flipping, re-referencing or clipping. Stimulation artifacts are kept.
- Value semantics: every value other than +131071 lies within -37,026..+37,025, a symmetric 17-bit signal of about ±9.84 mV. +131071 is a discrete saturation/overflow code; it is retained and counted. Build and verify fail on any other |v| > 65535.

## Accepted output

- Series: `seeg_ccep_adc_counts_i32` (primary, int32 LE)
- Samples: 24 (8 subjects × 3 channels)
- Primary values: 201,772,461
- Primary bytes: 807,089,844
- Values per sample: 6,320,000 to 10,844,571, median 8,008,950.5 (51.4-88.3 min)
- Per-sample std: 842.5 to 7,545.3 counts
- Distinct values per sample: 11,990 to 51,401
- Mode share: at most 0.29%
- Values beyond ±32,767: 94,752 (0.047%):
  - 77,255 are the overflow code (in 23 of 24 channels, runs up to 5,225 samples);
  - 17,497 (0.0087%) are real signal values, present in all 24 channels (from 6 in sub-04 LJ17 to 5,845 in sub-04 LX11).
- RED blocks decoded: 62,595
- Strict v2: STRONG. best_bf 4.68, top op `zl.tokenize_numeric_sorted`, gap -2.51%. Nearest is `tr_train:cms__collection1._0.Electron_genPartIdx` (fdist 0.4645, d_bf 0.60, c_top3 0.90). No redundant series, sibling clones, fill warnings or interleave warnings.

## Width caveat (accepted)

The upper 16 bits are almost always sign extension. Byte 3 is only 0x00 or 0xFF, and byte 2 is 0x00, 0xFF or 0x01. Even so, int32 is the honest width:

1. The native MEF 3.0 container is si4.
2. The realized signal reaches ±37,026, and int16 can hold neither those values nor the overflow code losslessly.
3. Every channel has real signal values beyond int16.

This matches the accepted `cloudnet_cl51_ceilometer_backscatter_codes_i32` (0.005% beyond int16) and `openneuro_ds006812_slaser_mrs_twix_fid_f32`. The README states the share plainly.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/openneuro_ds004696_mayo_ccep_seeg_mef3_counts_i32`: PASS, no warnings.
- **verify.sh.** I ran it myself: exit 0 in 3 min 04 s.
  - All 62,595 blocks re-decoded and matched value for value.
  - Every `.tidx` block max/min was checked on the stored slices.
  - SHA-256 and all index fields were recomputed, including the overflow fields.
  - The totals match `ingest_stats.json` (77,255 / 17,497 / 37,026).
- **Local-only build.** build.sh, verify.sh and the scripts make no network calls and contain no credentials. All 81 files are MD5-checked. discover.sh uses the network for metadata only and is not part of acquisition.
- **Independent decode check.** On 600 random blocks (25 per channel), I recomputed two things from the stored int32 deltas without the recipe decoder: the RED difference-stream length and the set of difference symbols. Both match the raw `.tdat` block headers in 600 of 600 blocks. difference_bytes is the recomputed count + 1, the implicit first keysample flag. The `.tidx` count, bytes and min/max also match.
- **Bytes.**
  - The overflow runs sit next to ±32k-37k clipping values, so they are a saturation code.
  - There are 24 distinct SHA-256 values.
  - Within each subject the channels are distinct recordings. sub-05's contacts share common-mode reference noise (first-difference r up to 0.999), but their residual has std 390-930 counts and only 0.11% of values are exactly equal. That is natural to the recording, not duplication.
- **Rights.** I read the local pinned `dataset_description.json` (CC0) myself. The tmet subject fields read `not_entered`.
- **Novelty.** I ran `novelty.py` through a /tmp wrapper because it crashes on an unrelated malformed URL. The URL, terms, type, instrument and archive queries find no intracranial-EEG family locally or downstream. The scalp EEG and MEG vocabularies exist, so this is `new_source`.
- **Repair compliance.** All six instructions from the previous judge are in place:
  - the +131071 semantics, the tmet polarity text and the 51-88 min durations are corrected;
  - the new index and ingest fields exist;
  - verify fails on any |v| > 65535 other than the code;
  - the payload total is unchanged at 807,089,844 bytes.

  A grep finds no stale "18-bit", "asymmetric", "both probed" or "52-88" wording.
