# OOI RCA OptaSense QuantX DAS optical phase int32 development

## Outcome

Accepted `ooi_rca_optasense_quantx_das_unwrapped_phase_i32` from the OOI Regional Cabled Array (RCA) 2021 community distributed acoustic sensing (DAS) experiment.

- The family holds native int32 optical phase recorded by an OptaSense QuantX interrogator on the transmit fiber of the RCA North submarine cable, offshore Pacific City, Oregon.
- Configuration `North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz`: 1 kHz pulse rate, 51.05 m gauge, 2.04 m channel spacing, 200 Hz output, 32,600 loci.
- It is distinct from the accepted DAS families:
  - `gdr_egs_collab_exp2_silixa_idas_raw_i16`: 16-bit Silixa borehole "Differential" output.
  - `zenodo_spica_urban_das_f32`: nine float32 urban MiniSEED waveform traces.
- This recipe holds cumulative, interrogator-unwrapped optical phase in fixed-point int32 counts (2π/65536 rad per count), from a different instrument and archive.
- Novelty kind is `new_source`, not a new modality.

## Source and rights

- **Source:** OOI RCA DAS server, `http://piweb.ooirsn.uw.edu/das/` (University of Washington), run directory `data/Optasense/NorthCable/TransmitFiber/North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-03T15_06_51-0700/` (2,399 files of 60 s each).
- **Five HDF5 files**, at listing indices 239, 719, 1199, 1679 and 2159:
  - 2021-11-04 02:07, 10:07 and 18:07 UTC
  - 2021-11-05 02:07 and 10:07 UTC
- **Pinned bytes:** 4,113,866,799 in total, each file pinned by size and sha256.
- **Provenance files**, all sha-pinned:
  - the readme (`d7da6647…`)
  - the channel geometry table `north_DAS_latlondepth.txt` (`164b7765…`)
  - the OOI policy PDF (`52dc5db1…`)
- **License:** `LicenseRef-OOI-Data-Use-Policy`, the OOI Data Use Policy 1102-00010 v2-00 with User Terms 1102-00020 (attribution).
  - §3 covers "Project Specific – instruments that are attached to or use the OOI infrastructure ... Regardless of source, all data produced as a consequence of the OOI infrastructure are considered OOI data".
  - §4.1 grants the right to "create derivative works, publish, distribute, disseminate, transfer, or copy".
- **Public release:** the OOI 2022-02 news release is content-checked by download.sh. It states: "The U.S. Navy conducted a preliminary review of the data and subsequently released the data for public use."
- **Precedent:** the same basis backs 10 accepted OOI recipes.
- **Excluded material:**
  - The vendor "Proprietary" acquisition report is cited only, never downloaded.
  - The das24/das25 trees (CC BY-NC-SA) are not used.

## Shape and conversion

- **Natural record:** one fibre locus of one 60-s acquisition file, i.e. `/Acquisition/Raw[0]/RawData[locus, :]`.
  - 12,000 int32 values, written as 48,000 bytes little-endian.
  - Axes confirmed by the `Dimensions` attribute `['locus','time']` and by `Count` = 391,200,000.
- **Decode** (pure-stdlib HDF5):
  - superblock v0, symbol-table groups, v1 object headers
  - version-1 chunk B-tree with 6,016 chunks of 510 × 128, complete grid checked
  - zlib inflate, then inverse shuffle with element size 4
  - copy the values unchanged
- **Locus window:** 942..32459, the published channel table. Inside it every 32nd locus is kept (985 per file, 942..32430). At 65.3 m the stride exceeds the 51 m gauge, so kept channels share no fibre.
- **Drop rule:** traces with fewer than 16 distinct values are dropped. None were.
- **Validation only:** `RawDataTime` is decoded but not emitted: 12,000 × 5 ms, zero off-period steps in every file, one acquisition UUID `ca9a4692-…`.

## Accepted output

| Field | Value |
|---|---|
| Primary samples | 4,925 (5 files × 985 loci) |
| Primary values | 59,100,000 |
| Primary bytes | 236,400,000 |
| Sample size | 12,000 values / 48,000 bytes each (median 12,000 values) |
| Distinct values per trace | 11,620–12,000 (median 11,954) |
| Global min / max | -2,147,477,909 / 2,147,481,585 |
| Per-trace range | 323,207 – 4,294,959,494 (median 2,522,272) |
| int32 wrap-around | 10 steps in one surf-zone trace (2021-11-05T020702Z, locus 1550), kept as recorded |
| Dropped traces | 0 |
| Strict v2 | STRONG: best_bf 2.64, top op `zl.delta_int`, gap_pct -14.24, nearest NOAA drifter lon fdist 0.2529, not redundant |

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings. Manifest, index (4,925 rows), ingest_stats and the 4,925 files on disk agree.
- **Reproducibility:** I ran `verify.sh` myself: exit 0, 21 s, byte-exact.
  - It uses an independent HDF5 walk; only constants are shared with the build.
  - build.sh runs an 11-case synthetic self-test first.
  - No network code exists in build or verify.
- **Bytes:** inspected with stdlib `struct`.
  - Byte-plane entropies (LSB to MSB) are 8.0, 8.0, 7.96 and 4.47 bits, and 100% of sampled values lie outside int16. The 32-bit width is honest and matches the native header (`Data Width (Bits)=32`, `Phase Fractional Width=16`).
  - The gcd of steps is 1.
  - Large steps follow a smooth distribution with no peak at ±65536, so there are no unwrap artifacts.
  - The ratio of mean |step| at 128-sample chunk seams to elsewhere has median 0.993, so assembly is correct.
  - Adjacent kept loci have diff correlations between -0.41 and 0.77: a coherent wavefield, not duplicates.
  - All sha256 digests are unique.
- **Rights:** I read the policy PDF and the news release on disk. The experiment readme has no conflicting terms, and the HDF5 attributes (including both Custom groups) carry no copyright or proprietary marking.
- **Novelty:** I ran `novelty.py --terms` (the `--url` mode crashes on malformed URLs in two unrelated recipes, so I checked the host by grep), `--type`, `--instrument`, `--archive` and `--vocabulary`.
  - No prior piweb, ooirsn, OptaSense or QuantX family exists.
  - DAS exists at 16 bits and at 32 bits (spica urban f32). The builder's summary omitted the 32-bit family; the card mentions it.
- **Residual notes** (none blocking):
  - Time coverage is thin (5 × 60 s over a 40-h run). It is bounded by the 5 GB cap and the server's lack of Range support.
  - The manifest cites the repeater at 64,918 m, yet the window extends to locus 32459 (about 66.3 km). The roughly 20 loci per file beyond that point are live, noise-dominated far-field traces, statistically continuous with the 59–65 km loci.
  - The extraction ratio is about 1:17. That is acceptable given the absolute signal of 236 MB and the absence of a leaner source.
