# BARREL campaign-4 USPC 10 ms bremsstrahlung X-ray counts uint8 development

## Outcome

Accepted `barrel_uspc_10ms_bremsstrahlung_xray_spectrum_counts_u8`. It holds the native 8-bit `Counts` zVariable of the BARREL balloon NaI(Tl) X-ray spectrometer in Level-2 USPC ("Ultra Fast Spectra") mode: 30 raw energy channels (~57-340 keV) per 10 ms accumulation. The source is 13 of the 16 campaign-4 daily CDFs (payloads 4A-4H, Esrange, August 2016).

It is the first BARREL, balloon X-ray or bremsstrahlung-spectrum family in the corpus at any width. X-ray and gamma channel-count spectra already exist from other instruments (Fermi GBM NaI u16, NIST EDX u8, Swift BAT DPH u8), so the novelty is a new source, not a new modality.

## Source and rights

- Source: NASA SPDF CDAWeb `barrel/l2/<4a..4h>/uspc/bar_4X_l2_uspc_YYYYMMDD_v10.cdf`, fetched anonymously from SPDF's public HDRL S3 mirror (`gov-nasa-hdrl-data1/spdf/cdaweb/data/...`). File sizes are identical to the cdaweb.gsfc.nasa.gov copies.
- Download: 336,915,026 bytes in 13 files, each pinned by S3 key, size, ETag (single-part or 8 MiB multipart MD5), LastModified and Counts record count. `sources.tsv` is itself SHA-256 pinned (`8d846a31...7916`).
- Excluded and never fetched: 4D 20160822 (4,591,581 records), 4G 20160830 (4,611,564 records) and 4C 20160822 (5,297,437 records), pinned in `excluded.tsv`. All 16 files would give 1,180,026,600 bytes, over the 1 GB cap.
- Population: USPC exists only for campaign 4 (16 files) and payload 5A in 2018 (2 files). Campaigns 6 and 7 have no USPC product.
- License: CC0-1.0. The DataCite rightsList of each of the 8 payload USPC DOIs is 'Creative Commons Zero v1.0 Universal', cc0-1.0. The DOIs are 10.48322/qqaw-g498, x1vj-7e22, 0exd-5863, te8x-0295, 3azn-hd29, d1b9-1265, evdm-e082 and np9h-zy23.
- The NASA Science Data license page applies CC0 to NASA-led mission data; BARREL is an LWS mission. The BARREL Data Use Policy makes the data 'freely available to the public', and its notify, acknowledge and send-manuscript items are publication courtesy guidelines.

## Shape and conversion

- Natural record: one payload-day USPC CDF.
- Decode: a pure-stdlib CDF v3 reader (`cdf3.py`, identical to the accepted IMAP GLOWS copy) walks CDR -> GDR -> zVDR -> VXR tree to 11,372 GZIP CVVRs (0 raw VVRs). Leaves must be contiguous from record 0 to MaxRec.
- The decoded `Counts` array (records x 30, channel fastest) is written unchanged as uint8. EPOCH is decoded only for the record policy. The energy edges and HalfBinWidth are not emitted.
- Record policy: drop a record if EPOCH = FILLVAL, any Counts = 255 (FILLVAL), or any Counts > 100 (VALIDMAX). Realized drops: 0 for every reason, 0 day drops, 0 non-increasing EPOCH steps.
- No altitude cut: the file TEXT says USPC includes ascent data.

## Accepted output

- Primary series: `uspc_xray_counts_u8` (uint8, native_numeric)
- Samples: 13, covering every payload 4A-4H
- Records: 24,833,638 kept of 24,833,638
- Primary values and bytes: 745,009,140
- Minimum sample: 10,854,900 values (4A 20160813)
- Median sample: 56,149,590 values
- Maximum sample: 116,752,740 values (4C 20160821)
- Values: 0..29, 30 distinct. Pooled shares are 0: 78.0%, 1: 17.2%, 2: 3.5%, 3: 0.83%, 4 or more: 0.5%. Per-file zero share is 0.731-0.833.
- Strict v2 verdict: OK. best_bf 9.88 (top op `zl.sparse_num`), gap_pct +0.04. Nearest is tr_train `cms__collection1._0.Electron_lostHits` at fdist 0.171, d_bf 0.034, c_top3 0.049; not a clone. No redundant series, sibling clones or interleave warnings.
- Fill warning (mode share 0.821): justified. See Judge checks.

## Judge checks

- **gate.py:** PASS with no warnings.
- **verify.sh:** I re-ran it myself and it passed.
  - The self-test covers 7 two-path and 3 build-path rejection cases plus the ETag checks.
  - A second CDF walker that shares no code with the build reproduced all 13 samples byte-equal and matched every index field and drop count.
- **Local only:** no network code in any script.
- **Bytes (stdlib struct and bytes scans of all 13 samples):**
  - Per-channel means fall monotonically with energy. Channel 0 varies by payload gain (0.19-0.89).
  - Record totals average 6-9 counts per 10 ms.
  - Launch-day files show the ascent ramp (decile means 0.04 to 0.4), and some files show precipitation bursts (decile means up to 1.37).
  - All-zero records are at most 3.8% and come in runs of at most 6, which is Poisson behaviour at ground or ascent rates rather than instrument-off fill.
  - Consecutive duplicate records are at most 0.7%.
  - EPOCH steps are 10 ms with occasional 50-60 ms gaps.
  - The pooled zero share of 0.78 equals Poisson P(0) at a mean of about 0.25 counts per channel per 10 ms, so the zeros are genuine empty accumulations. Fill 255 never occurs.
- **Channel interleave:** the 30 channels form one spectral quantity on a shared energy axis. This matches the accepted `fermi_gbm_daily_cspec_nai_channel_counts_u16` layout, and Strict v2 gave no interleave warning. No de-interleave is needed.
- **Rights:**
  - I parsed the 8 cached DataCite JSON records: all carry the cc0-1.0 rightsIdentifier and the CC0 legalcode URI.
  - The cached NASA license page contains the CC0 sentence.
  - I fetched the 2016-05-03 web.archive.org snapshot of the BARREL policy PDF to /tmp and confirmed it has no use restrictions.
- **Novelty:**
  - `novelty.py --terms` found only unrelated hits.
  - `--type/--instrument/--archive` found 0 of the same type or instrument line.
  - `novelty.py --url` crashes (ValueError 'Invalid IPv6 URL' raised by another manifest's URL; a tool bug for tools/ maintainers). I replaced it with a grep for `barrel/l2` across datasets/, staging/, attempts/ and pipeline/, which found nothing outside this recipe.
- **Volume:** a live S3 prefix listing confirmed the 18-file USPC population. 13 of the 16 campaign-4 files is close to the whole population under the 1 GB cap; 14 would have fit, which is immaterial.
