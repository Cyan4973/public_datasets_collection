# DANDI:002010 VanderHorst mouse hindlimb intramuscular EMG voltage float64 development

## Outcome

`dandi_002010_vanderhorst_mouse_gait_emg_voltage_f64` is accepted.

- **Source:** the CC BY 4.0 DANDI:002010 draft, "VanderHorst Contrasting Walking Styles" (Kirby / VanderHorst lab, BIDMC).
- **Primary series:** two native little-endian float64 series:
  - `tibialis_anterior_left` (electrode location TA_L, ankle flexor);
  - `gastrocnemius_left` (GCN_L, ankle extensor).
- **Samples:** each is the leading 250.0 s (1,250,000 rows at 5 kHz) of one subject's `/acquisition/ElectricalSeries/data` column.
- **Novelty:** this is the first electromyography family at 64 bits. EMG already exists locally at 8 bits (`uci_emg_gestures_i8`) and 16 bits (`physionet_grabmyo_semg_i16`, surface EMG), so the label is `new_content_same_modality` (intramuscular rather than surface, mouse rather than human).

## Source and rights

- **Dandiset:** https://dandiarchive.org/dandiset/002010/draft. It is draft-only, with no published DOI version; the draft was modified 2026-12-18 and lists 47 assets totalling 7.48 GB.
- **License:** the draft metadata, fetched live by the judge, gives `"license": ["spdx:CC-BY-4.0"]`, access `dandi:OpenAccess` and embargo status `OPEN`. Every pinned asset is also `dandi:OpenAccess`.
- **Citation:** Kirby, Alana (2026) VanderHorst Contrasting Walking Styles (Version draft) [Data set]. DANDI Archive.
- **Related paper:** doi:10.1101/2023.04.19.537568.
- **Pinning:** the 11 assets are pinned in `sessions.tsv` by asset id, path, size, blob id, DANDI etag and sha2-256. The 33 leading chunks are pinned in `chunks.tsv` by address, stored size and SHA-256.
  - Every range must come back as a 206 with the pinned `Content-Range .../<size>` and ETag.
  - A changed or missing asset is fatal.
- **Safety:** the subjects are laboratory mice under an IACUC protocol. There is no personal data. A contributor email appears only in the cached API JSON, not in the outputs.

## Shape and conversion

**Natural record.** One subject's NWB recording, 19.3M–48.9M rows (64–163 min) of shape (N, 3). A sample is the bounded leading prefix of one electrode column: 3 whole (416667, 3) chunks, clipped at 1,250,000 rows. Whole files would decode to 0.46–1.17 GB per column, which is over the 1 GB cap for 22 columns.

**Decode.** Pure-stdlib HDF5 walk over cached 64 KiB blocks, then:

1. Validate the dataset. `data` must be H5T_IEEE_F64LE with filter pipeline exactly [deflate 3, shuffle 8], unit `volts`, conversion 1.0, offset 0.0. The rate must be 5000 Hz and the chunk grid complete with filter mask 0.
2. Fetch one contiguous byte range per file.
3. Per chunk, unshuffle with element size 8 (the trailing `len % 8` bytes stay in place), then inflate to exactly 416667×3×8 bytes.
4. Read row-major `<d`, clip, and take the column whose electrodes-table `location` is TA_L or GCN_L. Column order is file-specific.

The bytes are written unchanged: no rescale, no re-rounding, no code recovery.

**Cohort.** These are the 11 3-electrode 05xx subjects: sub-0577, 0579, 0580, 0581, 0582, 0586, 0589, 0590, 0591, 0593, 0594. Excluded:

- sub-0576: 6-significant-digit rounding, about 98% off the lattice.
- sub-0587 and sub-0588: 2-column exports.
- All 07xx, 11xx, 18xx and 19xx files: float32-widened, 100% float32-exact.

**Width.** The underlying information is a 16-bit ±10 V ADC code, k. The publisher rendered it as float32 shortest decimal and stored it as a double. Only 2.5–6.2% of the stored doubles are float32-exact; the rest carry decimal-rendering residue in the low mantissa. This is the published representation, comparable to accepted decimal- and affine-lattice float64 families (dandi_001211, dandi_000217, the NOE 0.01 Å lattice, the uOttawa encoder). It is not a local widening.

**Sibling handling.** TA_R is decoded only for statistics. It is a Strict v2 sibling clone of TA_L in the probe (fdist 0.085, d_bf 0.049).

## Accepted output

| series | samples | values | bytes | min / max (V) | f32-exact | distinct per sample |
|---|---|---|---|---|---|---|
| `tibialis_anterior_left` | 11 | 13,750,000 | 110,000,000 | −4.3133545 / 4.2279053 | 0.0253–0.0623 | 3,045–6,522 |
| `gastrocnemius_left` | 11 | 13,750,000 | 110,000,000 | −4.3118286 / 4.228821 | 0.0331–0.0610 | 2,609–3,847 |

- **Totals:** 22 samples, 27,500,000 values, 220,000,000 bytes, 1,250,000 values per sample.
- **Download:** about 86 MB: 82,312,456 bytes of leading-chunk runs, 3.67 MB of metadata blocks and about 140 KB of API JSON.
- **Aggregate SHA-256** (TA_L files then GCN_L files, each in subject order): `dca849da87f3f12ceb2f0caa3723fdf76f98cc79460909c2525ae00a628bc073`.
- **Strict v2:** verdict OK.

| series | best_bf | production gap | nearest family | fdist | d_bf | c_top3 |
|---|---|---|---|---|---|---|
| TA_L | 9.05 | −0.04% | local nyc_tlc `fare_amount_usd_f64` | 0.179 | 0.148 | 0.171 |
| GCN_L | 7.37 | −0.6% | tr_ood `fare_amount_usd_f64` | 0.296 | 0.315 | — |

There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself (about 14 s).
  - The self-test passes.
  - `verify_emg.py` re-decodes all 22 samples with independent code and byte-compares them.
  - It reports 0 off-lattice values.
- **Local build:** `build.sh` uses cached files only. Grep finds no network calls in the Python scripts; curl appears only in `download.sh` and `range_lib.sh`.
- **Byte inspection** (own stdlib script, all 22 samples):
  - 0 non-finite values.
  - 0 distinct values off `float64(shortest_decimal(float32(k·10/32768)))`.
  - ADC codes are evenly split mod 2 (0.50) and mod 8 (0.127): the 16-bit resolution is real, not a hollow code.
  - Codes beyond ±12,000 (amplifier rails, about ±4.2 V) are ≤0.034% of any sample.
  - Median |V| is 3.1–58.6 mV and p99 |V| 0.067–0.312 V.
  - Lag-1 autocorrelation is 0.59–0.82: real burst-like EMG on per-channel DC offsets.
  - All 22 sample hashes are unique.
- **Independent decode:** for sub-0593, sub-0577 and sub-0590, my own byte-plane unshuffle, `zlib.decompress` and `struct` decode of the cached leading runs matches the emitted samples byte for byte. I read the electrode `location` strings myself from the HDF5 global heap: GCN_L,TA_R,TA_L for sub-0593, GCN_L,TA_L,TA_R for sub-0577 and TA_L,GCN_L,TA_R for sub-0590. They agree with the pins and the column picks.
- **Cohort claim:** the scout probed only 0725, 0778 and 1888. I range-probed one chunk each of sub-0727, sub-1131, sub-1900 and sub-1933, about 11 MB in total. All four are 100% float32-exact (widened), so every subject-range group is now sampled, and the 05xx decimal-lattice cohort is the full homogeneous population.
- **Rights:** I fetched the live draft metadata: CC-BY-4.0, OpenAccess, embargo OPEN. All pinned assets are OpenAccess.
- **Novelty:**
  - `--terms` finds no prior recipe, registry or downstream hit; the aemo "002010" hit is a date.
  - `--type`, `--instrument` and `--archive` return 0 entries.
  - `--vocabulary` shows EMG only at 8 and 16 bits.
  - `novelty.py --url` crashes on a malformed corpus URL ("Invalid IPv6 URL", a tool bug), so I grepped instead: no other recipe references dandiset 002010.

## Caveats

- 11 samples per series is below the ~20 guideline, but it is the whole homogeneous population. The TA_L columns of the 2-column sub-0587 and sub-0588 exports pass the lattice and could add 2 TA_L samples in a later revision.
- The README "Open items" still says the chunk SHA-256 pins "will be filled after the first download". That line is stale: the pins are filled and enforced.
- The dandiset is a mutable draft. The pins make drift fail loudly rather than silently.
- The stored "volts" are DAQ input voltage. The amplifier gain is not stated in the source.
