# MAVEN LPW HSBM-HF E12 ADC int16 development

## Outcome

Accepted `pds_ppi_maven_lpw_l0b_hsbm_hf_waveform_adc_i16`: raw high-frequency electric-field burst waveforms from the Langmuir Probe and Waves (LPW) instrument on NASA's MAVEN orbiter at Mars. The output is one int16 series of native 14-bit signed E12 (probe 1 minus probe 2) ADC codes.

This is the first local family from MAVEN LPW and the first plasma-wave waveform family at 16 bits. The only existing `plasma_wave_waveform` families are 8-bit (Cassini RPWS WBR u8, Voyager 1 PWS u8). Other MAVEN recipes cover different instruments: STATIC event epochs (i64) and ROSE radio-science observables (f64).

## Source and rights

- Source: PDS PPI node, bundle `urn:nasa:pds:maven.lpw.raw` v4.8, collection `data.hsbmhf`, from `https://pds-ppi.igpp.ucla.edu/data/maven-lpw-raw/data/hsbmhf/YYYY/MM/mvn_lpw_l0b_hsbmhf_YYYYMMDD_v02_rNN.cdf`.
- Pin: 44 day files (v02, highest rNN), 996,591,628 bytes. Each file's size and MD5 come from its PDS4 label and are pinned in `sources.tsv` (SHA-256 `f89ed2468ea16d9a3b8200f6090a36392721e4c2f8b40bde5e1c4f01e2336ebd`).
- Selection: listed days 2015-01-15..2015-11-30, 4 evenly spaced listed days per calendar month (positions `floor((2i+1)n/8)`). Days before 2015-01-15 are excluded because the LPW SIS says the instrument was not at optimal settings. The daily-burst era ends in late 2015.
- License: CC0-1.0. The DataCite record of this exact collection (DOI 10.17189/808y-k296, identifier `urn:nasa:pds:maven.lpw.raw:data.hsbmhf::4.8`) lists `cc0-1.0` (SPDX) and US Government work. The NASA Science Data license page states that NASA-led mission data, including observations, engineering, calibration and auxiliary data, are CC0 unless marked with a restrictive notice. The in-file `Rules_of_use` is only a URL to the LASP MAVEN science page. `download.sh` re-checks both documents.

## Shape and conversion

- Natural record: one UTC-day L0b HSBM-HF CDF holding all HF bursts of that day. One sample = one day, with bursts in native record order.
- Decoding: zVariable `data` (CDF_FLOAT, network byte order, 4097 elements per record) is read through CDR, GDR, the zVDR chain and the VXR tree down to the VVR/CVVR leaves. All 44 files hold `data` in one uncompressed VVR. Records allocated past MaxRec are discarded.
- Element 4097 is the orbit-mode word: in-file `LABELS` are 4096 x `E12 DN` + `Orbit mode`, matching LPW SIS Tables 19/20. It is stripped, and its per-day histogram is kept in `samples.jsonl`.
- Elements 1-4096 must each be finite, integral and in [-8192, 8191], and are written as `<h`: no rounding, clipping, detrending or de-interleaving.
- Day policy, identical in build and verify: a day is dropped on any non-integral or out-of-range value, a bad orbit-mode word, or a `time_unix` outside the UTC day ±300 s. Layout or record-count deviations are fatal.

## Accepted output

- Pinned days: 44; emitted: 44; dropped: 0
- Bursts: 60,540 (7 to 5,745 per day)
- Primary values: 247,971,840
- Primary bytes: 495,943,680
- Smallest sample: 28,672 values (2015-09-20, 7 bursts)
- Median sample: 4,022,272 values (gate); 4,116,480 (verify upper median)
- Largest sample: 23,531,520 values (2015-01-29)
- Lattice use: 11 days use all 16,384 codes; 31 days use more than 10,000
- Strict v2: OK. Nearest family `local:aind_bci_2p_scanimage_trials_i16` (fdist 0.1088, d_bf 0.389, c_top3 0.062, gap -4.82% vs -6.72%), not a clone. Best depth-3 op `zl.range_pack`, best_bf 2.419, mode share 0.118.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: exit 0, 44/44 days re-derived byte-exactly by the independent walker. Index min/max and rail counts are recomputed from the stored int16. There are no constant bursts on any day and no byte-identical samples.
- Rights: the DataCite JSON and the NASA license HTML downloaded by `download.sh` were read directly. The CC0 identifier is attached to the exact `data.hsbmhf` collection. No credentials are in any script.
- Bytes (stdlib `array`, all 44 days):
  - The DC baseline is about +900 in quiet segments on every day.
  - April-June 2015 days (0417, 0421, 0425, 0510, 0529, 0602) have 12-19% rail values in every burst, at fixed in-burst positions. Rail masks of consecutive bursts overlap with Jaccard 0.994-0.999.
  - Consecutive-burst correlation reaches 0.98-0.998 on many days and -0.44..0.5 on others. Many bursts therefore carry periodic content locked to the burst start. Its physical origin (plasma wave or spacecraft/instrument interference) is not established; the README's "strong-signal" reading is an interpretation.
  - The lag-4096 residual is 23-880 codes, and xz on 2 MB chunks reaches only 1.49-2.27. The repetition is compressible structure, not near-duplication.
  - 2015-09-20 has one run of ~283 exact zeros at the same position in each of its 7 bursts (1,984 values, 0.0008% of the dataset). No other day has zero runs of 16 or more.
- Homogeneity: within a day, per-orbit-mode burst mean, std and rail fraction are identical (e.g. 20150421 modes 0/8/13: mean -1203/-1201/-1203, std ~3805, rail 0.175). Orbit mode does not change gain or regime. The unit, lattice, channel and capture process are the same on all days.
- Novelty: `novelty.py --terms` finds no LPW, HSBM or Langmuir family locally or downstream. `--type/--instrument/--archive` finds only 8-bit plasma-wave families and no same-instrument or same-archive match. `--url` crashes on a tool bug (`Invalid IPv6 URL`), so URL novelty was checked by grepping manifests: none references `maven-lpw-raw`.
