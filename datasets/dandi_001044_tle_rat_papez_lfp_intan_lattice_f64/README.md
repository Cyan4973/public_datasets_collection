# DANDI:001044: TLE rat Papez-circuit LFP, right CA1 electrode (Intan 0.195 µV lattice, float64)

The raw local field potential (µV, 1 kHz) of the **right CA1 depth electrode** of chronically implanted
pilocarpine temporal-lobe-epilepsy rats. Source: the published version **0.240905.0159** of
[DANDI:001044](https://dandiarchive.org/dandiset/001044/0.240905.0159), "Dataset of long-term multi-site
LFP activity with spontaneous chronic seizures recorded in temporal lobe epilepsy rats" (Zhejiang
University; CC BY 4.0).

One series, `r_ca1_lfp_microvolts`: 72 samples of 600,000 float64 values (4.8 MB each, 345.6 MB in total).
They cover all 15 rats: 39 seizure ('ictal') and 33 interictal ('non') fragments. 74 files are pinned; the
value policy drops two, both recorded in `ingest_stats.json`:
- `sub-RatI7_ses-20200904-non` (`I7_2020_9_4-non1`): only 881 distinct values (codes −788..747), a
  low-amplitude interictal fragment;
- `sub-RatE2_ses-20190707-ictal2` (`E2_2019_7_7-ictal1`): a time-shifted duplicate. Its values [0:540000] are
  bit-identical to values [60000:600000] of the kept `sub-RatE2_ses-20190703-ictal1` (`E2_2019_7_3-ictal1`).
  The upstream holds the same content in two differently dated files.

Rats C13 (one pinned file excluded, see below), E2 and I7 have 4 samples each; the other 12 rats have 5.

## Source structure

- 162 NWB files (17.9 GB), one per rat × recording day, 16.8–783 MB each.
- Each file's `/acquisition` holds 600 s ElectricalSeries segments named
  `<rat>_<y>_<m>_<d>-<kind><n>`:
  - `non1`, `non2` in interictal files;
  - `ictal1..ictalN` in seizure files, sometimes plus undocumented `small1..smallM` segments.
- Every segment's `data` is a `(600000, 12)` `H5T_IEEE_F64LE` dataset, unit `microvolts`, conversion 1.0,
  rate 1000.0 Hz. It is chunked `(600000, 1)` with deflate level 4 only, so **each electrode column is
  exactly one compressed chunk** (1.4–2.0 MB).
- The 12 columns are the Papez-circuit sites (electrodes-table `group_name`): R_SUB, R_DG, **R_CA1**,
  R_CA3, R_AMD, R_ANT, L_SUB, L_DG, L_CA1, L_CA3, L_AMD, L_ANT.

## Selection (pinned in `sessions.tsv`)

- **Files**: for each rat folder (sorted), its files are sorted by path (n files), and the files at indices
  `floor(i·(n−1)/4 + 1/2)`, i = 0..4, are taken. That gives 5 evenly spaced recording days per rat, 75 files.
  - `sub-RatC13_ses-20231219-ictal1` is **excluded**: its acquisition holds only `C13_2023_12_19-small1`,
    with no `ictal1` segment. The authors do not document what `small` segments are, so they are never
    used and the file is not replaced. 74 files remain.
  - `check-metadata` re-applies this rule to the live listing and requires it to reproduce `sessions.tsv`.
- **Segment**: the file's own `<kind>1` segment, i.e. the first seizure fragment of an ictal file or the
  first interictal fragment of a non file, by the file's own numbering. Other segments are not taken, so
  each file contributes one natural record.
- **Electrode**: column 2 only, R_CA1. This is confirmed per file:
  - the electrodes-table `group_name` must equal the 12-site list above;
  - `label[2]` must be `R_CA1-electrode3`;
  - the `R_CA1` ElectrodeGroup must have location `R_CA1`;
  - the segment's `electrodes` region must be `0..11`.

  Only one electrode is emitted: the 12 sites are one sibling group (same amplifier, same lattice, same
  signal type), so this is one representative series and not 12 clones.

## Download (`download.sh`)

Network I/O uses curl only (`scripts/range_lib.sh`). Python only parses what curl fetched.

1. It fetches the version metadata and the one-page asset listing. Then `lfp.py check-metadata` checks:
   - license `spdx:CC-BY-4.0`, OpenAccess, the version and the name;
   - 162 assets;
   - every pinned asset's path, size, blob, dandi-etag, sha2-256, contentUrls, participant and species;
   - that the selection rule still reproduces `sessions.tsv`.
2. `lfp.py meta-plan` walks the HDF5 metadata over cached 64 KiB blocks, using the strict reader
   `scripts/nwb_hdf5.py` copied from the accepted DANDI recipes. Each missing block is fetched and the walk
   is repeated. The authoring walk needed 2–11 blocks per file, about 19.3 MB in total. The walk validates
   the whole layout listed in the manifest's `deterministic_notes`. It also requires the re-derived segment
   name, segment count, chunk B-tree address and R_CA1 chunk address and size to equal the pins.
3. It range-fetches the 74 R_CA1 chunks: 123,999,645 bytes.
4. `lfp.py inventory` decodes every chunk, applies the value policy and writes `inventory.json` and
   `range_sha256.tsv`.

All ranges go through the **DANDI API download endpoint**, `https://api.dandiarchive.org/api/assets/<asset_id>/download/`:
- curl `-L` follows its 302 to the S3 object on every request, so no signed URL is ever stored.
- Every 206 response must carry `Content-Range: bytes FROM-END/<pinned file size>` and the pinned ETag
  (= DANDI etag of the whole blob).
- Transfers go to `.part` files, are resumed with a follow-up range after an interruption, and are limited
  by stalls (`--speed-limit 1024 --speed-time 120`), never by `--max-time`.

Expected transfer: about 124 MB of chunks, about 19.3 MB of metadata blocks and about 0.5 MB of JSON,
roughly 144 MB in total.

After the first download, the builder runs
`python3 scripts/lfp.py pin-sha --download-dir .data/downloads/<id> --recipe-dir .` once. This copies the
chunk SHA-256s into `sessions.tsv`; build and verify then require them.

## Conversion (`build.sh`)

For each session, the stored chunk is zlib-inflated to exactly 4,800,000 bytes and written **unchanged**
as `r_ca1_lfp_microvolts/sub-<rat>_ses-<session>.bin`: 600,000 little-endian float64 values in µV, in
time order. There is no rescaling, filtering, offset removal or re-rounding. `samples.jsonl` adds
bookkeeping per row: rat, session, state, segment, asset id, column, code range, the min/max of the stored
doubles, distinct count, float32-exact fraction, mode share and sha256.

Value policy (shared by build and verify):
- **Fatal**: any non-finite value; fewer than 60 kept samples.
- **Dropped and recorded**: a sample with
  - any value ≠ `round(v/0.195)·0.195` (IEEE double product);
  - fewer than 1000 distinct values;
  - more than 5% float32-exact values;
  - one value covering more than 80% of the sample (flat or disconnected);
  - bytes identical to an earlier kept sample;
  - content overlapping an earlier kept sample at any time offset (shifted duplicate, see below).

Overlap rule (`lfp.py`): the values are mapped to codes `k = round(v/0.195)`. Every position `i` with
`(k[i]·2654435761 + k[i+1]·40503 + k[i+2]) & 127 == 0` starts a content-defined anchor: the 24-code window
`k[i:i+24]`, skipped when `max − min < 15`, keyed by its blake2b digest. A candidate that shares at least 1%
of its anchors with an earlier kept sample is dropped, and the drop records the shared-anchor count and the
dominant offset. On the current pins only the RatE2 pair above shares any anchor (4179 of 4621, all at
offset −60000).

## Verification (`verify.sh`)

`scripts/selftest.py` writes synthetic HDF5 files byte by byte and checks both decode paths bit-exact,
including that `ictal1` is selected over `small1`. It rejects 14 corrupted layouts (wrong unit, rate,
deflate level, extra shuffle, float32 dtype, chunk shape, swapped group names, wrong label, missing chunk,
filter mask, permuted region, file with only small segments, wrong date, bad numbering). It also checks
lattice verdicts: the correctly rounded decimal `k·195/1000` and float32-widened values are rejected. A
synthetic shifted copy (`B[:m] == A[off:off+m]`, different remainder) must be dropped by both overlap
implementations, and an unrelated sample must be kept.

`scripts/verify_lfp.py` then works independently of `lfp.py`:
- re-walks each file;
- decodes with `zlib.decompress` + `struct.unpack`;
- derives each code exactly with `fractions.Fraction`;
- recomputes float32 exactness through `array('f')`;
- re-applies every rule, including an independent overlap implementation: a crc32 selector on the raw stored
  bytes, 32-double windows keyed by their raw bytes, and windows with fewer than 4 distinct doubles skipped.
  Every flagged pair must be confirmed by a bit-exact run of at least 50% of the sample at the dominant
  offset;
- byte-compares every sample;
- checks the index fields and min/max, the file set, the 15-rat coverage and the manifest counts.

## Signal quality

These are raw, unfiltered recordings, and some kept samples are not clean LFP:
- 12 kept samples are dominated by 50 Hz mains interference: all RatC13 and RatC16 samples, and RatE5
  20190405-non, 20190530-ictal1 and 20190603-non.
- RatR3 20220118-non is essentially white amplifier noise.

They pass every value rule and are kept on purpose as authentic raw recordings, not as clean examples of
hippocampal LFP.

## Width honesty and lattice

The stored doubles are Intan ADC codes multiplied by 0.195 µV in IEEE double precision. In the authoring
probe, all 600,000 values of the B6 0522 non1 R_CA1 column were exactly `k * 0.195`. Only 464,899 of them
equalled the correctly rounded decimal, so the files hold the double product and not decimal text. About
96% of the values are not float32-exact. Float64 is therefore the native published width; recovering the
int16 code would be a local remap.

This is the exact non-dyadic lattice regime of the accepted dandi_001752, dandi_001261, dandi_000168 and
dandi_002010 families. The physical signal (intracranial LFP at 1 kHz with seizure dynamics) and the
lattice step (0.195 µV, codes about ±7,500) differ from each of them.

## Novelty and scope notes

- Local field potential is new at 64 bits in the local corpus. The local extracellular families are 16-bit
  raw ADC (MaxOne, IBL Neuropixels, Open Ephys). The only 64-bit intracranial attempt (dandi_000574 macro
  iEEG) was a full-mantissa float that was rejected.
- 001212 (same lab) and 001336 also use the 0.195 lattice. They were deliberately left out as likely byte
  siblings.
- If Strict v2 classifies this series as a clone of 001752, 001261, 000168 or 002010, the recipe should be
  rejected. Switching to another electrode is not an acceptable rescue.
- Taking all 162 files would give about 0.78 GB. Five per rat (345.6 MB realized) is well above the ~100 MB
  downstream sub-sample while staying well below the 1 GB cap.
