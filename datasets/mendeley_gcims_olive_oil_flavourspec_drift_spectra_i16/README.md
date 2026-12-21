# Olive Oil Geography GC-IMS Runs: Native Int16 Drift Spectra

Raw gas-chromatography / ion-mobility-spectrometry (GC-IMS) runs from
Mendeley Data `fr9t5fkkvz` version 3, *Olive oil geography by GC-IMS
analysis* (Christmann, Rohn, Weller; Hochschule Mannheim; CC BY 4.0; data
article Data in Brief 45:108730, doi:10.1016/j.dib.2022.108730). 53
extra-virgin olive oils from Spain (20), Italy (20) and Greece (13), harvest
2014/2015, were measured in triplicate by headspace GC-IMS: an Agilent 6890N
GC coupled to a G.A.S. Dortmund drift-tube IMS (OEM module, serial
OEM-100005, positive mode). The deposit contains 157 G.A.S. `.mea` files.
Spain O-105 has only two runs.

## What is collected

- One series, `gcims_drift_spectra_i16` (primary, `int`, 16-bit,
  little-endian).
- One sample per measurement run (`.mea` file), shape `[6939, 3150]`,
  spectrum-major: row *i* is one averaged drift spectrum (6 triggers x
  21 ms = 126 ms of GC retention), column *j* is drift time j / 150 kHz
  (0-21 ms).
- 21 runs: 7 oils per country, first injection of each, giving 21 x
  43,715,700 = **918,029,700 bytes** (21,857,850 values per sample).
- The values are the instrument's stored int16 samples, written unchanged.
  There is no rescaling, baseline correction, RIP alignment or
  transposition.

### Selection rule

For each country, the oil folders are sorted lexically and the 7 folders at
indices `floor(k*(N-1)/6 + 1/2)`, k = 0..6, are taken (N = 13 for Greece,
20 for Italy and Spain). Within each folder the recipe takes the run with the
smallest `YYMMDD_HHMMSS` file name, i.e. the first injection. Replicates 2
and 3 of the same oil are near-duplicate material and are left out. The rule
is re-derived from the zip central directory by `download.sh`, `build.sh`
and `verify.sh`, and it must reproduce the pins in `scripts/gcims_pins.py`:

| Country | Oils (first run) |
|---|---|
| Greece | O-034, O-040, O-046, O-055, O-102, O-104a, O-109 |
| Italy | O-017, O-020, O-024, O-028, O-031, O-038, O-052 |
| Spain | O-002, O-016, O-042, O-049, O-105, O-110a, O-112 |

Scope rationale: each natural record is 43.7 MB, so the 1 GB primary cap
allows at most 22 runs. 21 keeps the three countries balanced. Records are
not tiled or split.

## Source resolution (probed 2026-12-21)

- `https://data.mendeley.com/public-api/datasets/fr9t5fkkvz?version=3` gives
  the name, version 3 (published 2022-10-20), DOI
  `10.17632/fr9t5fkkvz.3`, and `data_licence.short_name = "CC BY 4.0"`,
  url `http://creativecommons.org/licenses/by/4.0`.
- `https://data.mendeley.com/public-api/zip/fr9t5fkkvz/download/3` with a
  `Range` header answers 302 to a presigned S3 URL
  (`prod-dcd-datasets-cache-zipfiles`), then 206 with
  `Content-Range: .../3339745846`. It often answers **502** first. The
  per-file links are Cloudflare-blocked (403) for curl.
- The EOCD (classic, no zip64) points to a central directory of 157 entries
  at offset 3,339,724,110 (21,714 bytes). All entries are deflate with flags
  0x0808 (data descriptor + UTF-8 name), named
  `Olive oil geography by GC-IMS analysis/IMS_Olive_Oil_Geography/<Country>/<O-xxx>/<YYMMDD_HHMMSS>.mea`
  (note the spaces). Each is 43,716,175 or 43,716,176 bytes uncompressed and
  about 21.0-22.0 MB compressed.
- `.mea` layout, checked on two full members (one of each size): a cp1252
  text header of 13 `key = value` lines (`Chunks count = 0000006939`,
  `Chunk averages = 6`, `Chunk sample count = 3150`,
  `Chunk sample rate = 150 [kHz]`, `Chunk trigger duration = 150 [µs]`,
  `Chunk trigger repetition = 21 [ms]`, `Chunk voltrange = 10 [V]`,
  `Class = "manual/pos"`, `Machine serial`, `Timestamp`,
  `OEM Software Version`, `Machine type = "OEM Module"`, `Sample = N`),
  then one NUL byte, then exactly 6939 x 3150 x 2 = 43,715,700 bytes of
  little-endian int16. This matches `gc-ims-tools`' reader. The 1-byte
  member-size difference is only the 1- vs 2-digit `Sample` number, so the
  payload offset is taken from the NUL position, never from a constant.
- The header `Timestamp` can lag the `YYMMDD_HHMMSS` file name by a second
  (`Italy/O-024/151205_183600.mea` says `"2015-12-05T18:36:01"`): the file is
  named at run start. Both decoders accept a header timestamp within 10 s of
  the file name. A different run is at least about 20 minutes away, so this
  still ties each header to its file. The index `run_timestamp` is the
  file-name time.

## Scripts

- `download.sh` fetches the metadata record (licence check), the
  central-directory tail (sha256 pinned; the selection is re-derived from it
  and compared with the pins), and the 21 member spans
  `[local header offset, next local header offset)`, 447,274,106 bytes in
  total. Every request goes back to the API URL, so each gets a fresh
  presigned redirect, inside a retry loop with 15-30 s backoff. Only 206
  responses whose `Content-Range` names exactly the requested start and the
  pinned zip size are kept. Interrupted transfers resume from the bytes
  already held, with stall limits (`--speed-limit 1024 --speed-time 120`)
  and no `--max-time` on the large transfers. Each span is fully validated
  (local header, exact deflate end, data descriptor, CRC-32, `.mea` header,
  geometry, timestamp) before it is accepted.
- `build.sh` runs `scripts/selftest.py`, then `scripts/gcims_build.py`
  (reader A + decoder A in `scripts/gcims_mea.py`). It writes the samples,
  `index/<id>/samples.jsonl` (with shape, min/max from the stored int16,
  sha256, country, oil id, run timestamp, `.mea` sample number and source
  member) and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs the self-test, then `scripts/gcims_verify.py`. Reader B is
  the stdlib `zipfile` on a sparse view of the original zip offsets (it
  parses the central directory itself, re-derives the selection and checks
  the CRC). Decoder B parses the header with a regex and takes the payload
  offset from the header length. Verify byte-compares every sample,
  recomputes every statistic with different formulations, and checks the
  sample directory and the manifest totals.
- Degenerate or misaligned runs are fatal in both build and verify:
  - a constant run, or fewer than 1,000 distinct values
  - a mode share above 25 %
  - fewer than 95 % of spectra with their maximum in drift index 900-1200 (the
    RIP; a 1-byte misalignment of the payload would break this)
  - a median spectrum maximum below 1,500
  - duplicate runs

## Width honesty

int16 is the native stored type, and every spectrum needs more than 8 bits:
the RIP reaches about 2,900-3,080, and the amplifier undershoot reaches about
-180. Most values sit on the baseline, though (the mode is 23-28 in every
run). Realized statistics for all 21 runs, from the build of 2026-12-21
(`ingest_stats.json`):

| run | min | max | distinct | \|v\| > 255 | v < 0 | mode share |
|---|---|---|---|---|---|---|
| Greece_O-034_151207_144657 | -180 | 3057 | 3183 | 0.724 % | 2.470 % | 3.0 % |
| Greece_O-040_151207_222501 | -185 | 3077 | 3192 | 0.724 % | 2.176 % | 3.1 % |
| Greece_O-046_151209_211154 | -1171 | 3053 | 3174 | 0.740 % | 2.181 % | 3.2 % |
| Greece_O-055_151210_192049 | -182 | 3087 | 3182 | 0.723 % | 3.283 % | 2.8 % |
| Greece_O-102_151210_235154 | -183 | 3086 | 3185 | 0.717 % | 2.745 % | 3.0 % |
| Greece_O-104a_151211_023435 | -190 | 3106 | 3202 | 0.708 % | 2.811 % | 2.9 % |
| Greece_O-109_151211_225401 | -182 | 3097 | 3189 | 0.726 % | 2.154 % | 3.2 % |
| Italy_O-017_151204_224012 | -183 | 3081 | 3176 | 0.740 % | 1.758 % | 3.1 % |
| Italy_O-020_151205_031140 | -175 | 3109 | 3208 | 0.738 % | 1.461 % | 3.2 % |
| Italy_O-024_151205_183600 | -177 | 3092 | 3221 | 0.779 % | 1.520 % | 3.1 % |
| Italy_O-028_151206_002507 | -192 | 3153 | 3252 | 0.741 % | 1.373 % | 3.2 % |
| Italy_O-031_151206_045353 | -182 | 3166 | 3258 | 0.744 % | 1.321 % | 3.2 % |
| Italy_O-038_151207_210409 | -185 | 3053 | 3185 | 0.740 % | 2.116 % | 3.1 % |
| Italy_O-052_151210_144931 | -176 | 3108 | 3210 | 0.741 % | 2.157 % | 3.1 % |
| Spain_O-002_151204_165119 | -178 | 3085 | 3193 | 0.749 % | 1.653 % | 3.0 % |
| Spain_O-016_151204_211947 | -188 | 3091 | 3176 | 0.747 % | 1.826 % | 3.1 % |
| Spain_O-042_151209_152032 | -192 | 3070 | 3198 | 0.798 % | 1.621 % | 3.2 % |
| Spain_O-049_151209_223255 | -180 | 3037 | 3156 | 0.736 % | 3.554 % | 2.7 % |
| Spain_O-105_151211_172925 | -192 | 3102 | 3204 | 0.720 % | 3.462 % | 2.7 % |
| Spain_O-110a_151212_001459 | -179 | 3096 | 3195 | 0.739 % | 2.132 % | 3.2 % |
| Spain_O-112_151212_044506 | -182 | 3091 | 3216 | 0.720 % | 2.012 % | 3.3 % |
| **all 21** | -1171 | 3166 | | 0.738 % | 2.180 % | |

Greece O-046 is the only run below -192. It has 23 isolated
single-sample negative spikes (-319 to -1171), scattered over rows
2877-6847 and over drift indices. The member's CRC-32 checks out and the
neighbouring samples are normal, so these are instrument glitches in the
source data, not decode errors. They are kept unchanged.

So about 97 % of values fall in 0..255, and the high byte is mostly 0x00
(0xFF for the undershoot). The values above 255 are the RIP and strong
analyte peaks, about 22-33 samples per spectrum. Every run's realized
fractions are written to `ingest_stats.json` and printed by build and
verify. zlib level 6 compresses a run about 11.5x. The material has strong
cross-spectrum structure: the RIP sits at a fixed drift index in every row,
and compounds eluting from the GC drift slowly along the retention axis.

## Novelty

- New modality for the corpus: ambient-pressure drift-tube ion-mobility
  spectra, 2-D GC x IMS.
- The closest existing vocabulary entry is
  `ion_mobility_tof_mass_spectrum_events` (timsTOF TOF indices, u32), which
  is a different instrument and quantity.
- `novelty.py --terms 'GC-IMS' 'ion mobility' 'fr9t5fkkvz'` found no
  matches, per the scout.
- Breadth keys: measurement_type `ion_mobility_spectrum`, instrument_line
  G.A.S. Dortmund GC-IMS OEM module, archive_collection `mendeley_data`.

## Caveats

- The values are uncalibrated detector units. Header metadata (timestamps,
  serial, sample number) is index-only, not primary.
- The Mendeley endpoints are flaky (502s, and intermittent 404s on the
  metadata API). A failed `download.sh` can simply be re-run: it resumes.
