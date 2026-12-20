# BC840 Digisonde MMM ionogram 4-bit amplitude uint8 development

## Outcome

`ncei_digisonde_bc840_mmm_ionogram_amplitude_u8` is accepted after one repair cycle.

The first build emitted `byte >> 3` as a "5-bit amplitude". The first judge showed that bit 3 belongs to the per-height status code, not to the amplitude. The repaired recipe emits the high nibble (`byte >> 4`), which is the 4-bit echo amplitude code. No re-download was needed: the SHA-256 pins, `sources.tsv`, `download.sh` and `discover.sh` are unchanged.

This family sits in a known modality, ionogram amplitudes, and differs from the accepted ionosonde recipes:
- `ncei_digisonde_au930_16c_channel_amplitude_u8` holds raw 8-bit log amplitudes for 16 Doppler/polarisation channels, from another station.
- `spdf_isis2_topside_ionogram_amplitude_u8` comes from a satellite topside sounder.
- This recipe holds the DPS on-board "modified maximum method" reduced product, quantised to 16 levels, from station BC840.

## Source and rights

- **Source:** NOAA NCEI ionosonde raw archive, `https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/data/BC840/2023/individual/<DOY>/ionogram/BC840_2023<DOY><HH>0005.MMM`.
- **Files:** 3,125 files of 49,152 bytes each, 153,600,000 bytes in total. The download directory measures 154.6 MB including the license XML and bookkeeping files.
- **Pinning:** every selected file has a SHA-256 pin in `sources.tsv`. A mismatch is fatal in `download.sh`, `build.sh` and `verify.sh`.
- **Rights:** NCEI ISO 19115-2 record `gov.noaa.ngdc.stp.ionosonde:G10145` ("Ionosonde Stations"). It lists the distributed file types as "SAO, EDP GIF, PNG, MMM, 16C, RSF, SDF, GRM, DFT and SKY" and states "Use Constraints: None" and "Access Constraints: None". `download.sh` re-fetches the record and checks these phrases on every run.

## Shape and conversion

Each natural record is one 5-minute sounding (one `.MMM` file) of the pinned 1.00-18.95 MHz program.

**Program pin.** Every file must have this layout:
- 12 blocks of 4,096 bytes.
- Each block starts with a 60-byte digit preface. Byte 0 is 9 in block 0 and 8 in later blocks, and byte 1 is 0x3C. The date must match the file name, the time must lie within 15 minutes of it and never decrease, and about 40 constant program digits are pinned, including the upper-frequency digits `1 9`.
- 30 frequency groups follow: a 6-byte header `01 <BCD freq> s1 s2 00`, then 128 height bytes. The frequency rises by exactly 0.05 MHz across all 360 groups.
- Each block ends with a 16-byte tail `0E 00..00`.

**Emitted value.** The high nibble of each height byte: the 4-bit amplitude code, in instrument-defined logarithmic levels. DPS System Manual Section 4 describes the amplitude as 16 levels. The low nibble is the 4-bit X/O Doppler-line status code of Section 4 Table 4-2. It is categorical and is not emitted. Headers, prefaces and tails are not emitted either.

**Exclusions.** These slots are skipped and listed in `sources.tsv` with their reason:
- 703 slots from the 40K 15 MHz program;
- 1 slot from a 16K file;
- 314 slots from the 17.95 MHz program (DOY 063-090);
- 124 missing slots;
- 41 slots whose preface date is corrupted (DOY 304-306 and 321-323).

## Accepted output

- **Samples:** 3,125 on 267 days, DOY 091-365, every even UT hour.
- **Size:** 46,080 values per sample (360 x 128, frequency-major, height fastest); 144,000,000 primary values and bytes.
- **Code histogram, codes 0-15:** 0, 0, 1, 905, 66113, 2882341, 19961117, 34432185, 39498103, 32753676, 11025345, 2998710, 298724, 73109, 8912, 759. The range is 2-15, and codes 5-11 hold 99.7%.
- **Per sample:**
  - at least 6 distinct codes, median 10;
  - modal code 6-10 (7: 1,240 samples, 9: 1,128, 8: 570, 6: 174, 10: 13);
  - mode share median 0.393, 90th percentile 0.439, maximum 0.538;
  - 1,342 samples flagged above 0.40; none dropped.
- **Aggregate decoded SHA-256** (samples concatenated in index order): `623c94333c528fb98adab14cff1f3f4f580e5861023beb1e53ad9c4af8d3b4f0`.
- **Strict v2:** STRONG, with best_bf 7.02 (top operation `zl.delta_int`), production geomean 5.95 and production gap -16.2%.
  - The nearest family is `tr_ood:nfp_2020_return_number_u8` at fdist 0.130, d_bf 0.19 and c_top3 0.31, so it is not a clone.
  - There are no redundant, sibling, fill or interleave warnings.

## Judge checks

- **gate.py:** I ran `python3 tools/autocollect/gate.py staging/<id>` myself. It passed with no warnings.
- **verify.sh:** I ran it myself and it passed. Every sample is re-derived byte for byte by an independent parser, and the totals match the manifest.
- **Field semantics**, checked on raw `.MMM` bytes from 60 files spread over the year:
  - 4-bit height transitions are ordinal. From code 8 the next height is 8 at 0.680, 9 at 0.168 and 7 at 0.143.
  - The superseded 5-bit code pairs up. From 12 the next height is 13 at 0.312, 14 at 0.138 and 15 at 0.128; from 13 it is 12 at 0.262 and 14 at 0.109.
  - In strong cells (column mode + 2), the height-neighbour phi is 0.126 for bit 4, the noisy amplitude LSB. Bits 3, 2, 1 and 0 score 0.735, 0.619, 0.600 and 0.784, which is how coherent status fields behave.
  - This reproduces the first judge's ordering. With a median floor + 2, I get bit 3 at 0.68 and bit 4 at 0.12.
  - The README footnote saying a median-floor version "gave the reverse" is wrong. The builder's figures (bit 3 phi 0.15 overall, 0.20 at amplitude ≥ 9) reproduce only under its "upper bits held equal" conditioning. The footnote is documentation only. The README explicitly does not rely on it, and the field definition stands on the transition, bias and Table 4-2 evidence.
- **Low nibble:** the shares (0: 11.6%, 1: 15.4%, 8: 17.6%, 9: 22.3%, other codes 2-4%) fit Table 4-2, with zero Doppler at 8/9 and odd (O) above even (X) in each pair.
- **No interleave:** height lag-1 correlation is 0.891 against 0.860 at lag 2, and even/odd height means are 7.883 and 7.885.
- **Echo content:** an ASCII map of the 90th-percentile echo sounding (BC840_2023364080005) shows a curved F-layer trace (codes 11-13) at 1-3 MHz, frequency-localised interference and a noise floor. This is genuine ionogram structure.
- **Per-sample statistics:** recomputed on all 3,125 samples. They match the README and `ingest_stats.json` exactly.
- **Pins:** 3,125 of 3,125 selected `sources.tsv` rows carry SHA-256 pins.
- **Rights:** I opened the downloaded G10145 XML. MMM is listed, and the record says "Use Constraints: None" and "Access Constraints: None". The scripts contain no credentials.
- **Novelty:**
  - The `novelty.py` URL mode crashes on another recipe's malformed URL, a known issue.
  - Terms mode and a manifest grep find no other use of BC840 or of the MMM product. The au930 manifest only quotes the G10145 file-type list and excludes BC840.
  - The breadth-key queries return 0/0/0 matches.
  - The label is `new_content_same_modality`, because ionogram amplitudes already exist in the corpus via au930 .16C and ISIS-2.
