# HiSPARC station shower-trigger ext_timestamp uint64 development

## Outcome

Accepted `hisparc_station_shower_trigger_ext_timestamp_ns_u64`. Each sample is the complete per-event trigger-time stream of one HiSPARC cosmic-ray scintillator station for one UTC day. Values are stored as native little-endian `uint64` nanosecond `ext_timestamp`.

This is the first HiSPARC family in the corpus, but it is not a new modality. Monotone 64-bit event-timestamp streams already exist:
- `nist_belltest_2015_timetagger_find_sync_timetags_u64`
- `hf_edged_uslam_davis346_event_timestamps_u64`
- `google_clusterdata2011_task_events_time_us_u64`

What is distinct here is the regime:
- a Poisson air-shower trigger process at about 0.4–0.8 Hz;
- exponential gaps of about 1e9 ns;
- uniformly random full-nanosecond low digits from GPS timing;
- absolute values near 1.58e18.

The novelty label is therefore `new_content_same_modality`, not the `new_modality` the scout claimed.

## Source and rights

- Source: HiSPARC public database (Nikhef), `https://data.hisparc.nl/data/<station>/events/?start=<D>+00:00:00&end=<D+1>+00:00:00&download=True`. The endpoint is public and anonymous, and the server generates each TSV on demand.
- Pinned scope: 340 station-days in `sources.tsv`. Each row pins the `num_events` from `/api/station/<n>/num_events/2020/3/<d>/`, plus the raw-TSV bytes and sha256.
- Raw transfer: 2,093,545,373 bytes (17,394,676 events). On disk, gzip -n: 666,615,568 bytes.
- License: CC BY-SA 4.0. Every downloaded file carries the header line `# HiSPARC data is licensed under Creative Commons Attribution-ShareAlike 4.0.`, and download.sh, build and verify all reject any file without it. The manifest and README carry attribution, the share-alike terms and a modification notice.

## Shape and conversion

- **Selection** (`discover.sh` + `scripts/discover.py`): Amsterdam Science Park stations with, for each day:
  - 4 scintillators;
  - master and slave firmware `FPGA: 30` (HiSPARC III);
  - trigger of 3 low OR 2 high, no external trigger;
  - all thresholds 81/150 and coinctime 1.5 µs;
  - num_events ≥ 20,000 and ≥ 0.8 × the station's March median.

  Station 501 (two detectors), station 507 (HiSPARC II, FPGA 15) and 511/2020-03-13 (outage) were excluded at discovery.
- **Build-time regime rules:**
  - a day is excluded if more than 1% of its events carry the two-detector `-1` marker on detector 3 or 4; this never fires (at most 34 of 58,924 events);
  - a day is excluded if its timestamps are not strictly increasing; this never fires;
  - a day is excluded for any gap, head or tail longer than 1800 s. This excluded 502/2020-03-11, 509/2020-03-11 and 511/2020-03-12, all multi-hour outages.
- **Conversion:** `ext = int(timestamp) * 10**9 + int(nanoseconds)`, integers only, with 0 ≤ ns < 1e9 and the timestamp inside [D, D+1). Values stay in file order. There is no offset, sorting, dedup or delta. The query end bound is exclusive, so adjacent days share no event.
- **Index fields:** per-sample min, max, min, median and max gap, the -1 and -999 glitch counts, the sample sha256 and the source TSV sha256.

## Accepted output

- Primary series: `ext_timestamp_ns_u64` (uint, 64-bit, little-endian), role primary, `native_numeric`
- Samples: 337 (11 stations: 502:30, 503:31, 504:31, 505:31, 508:31, 509:30, 510:31, 511:29, 512:31, 513:31, 514:31)
- Values: 17,265,865
- Bytes: 138,126,920
- Minimum, median and maximum sample: 36,623 / 51,349 / 70,126 values
- Value range: 1,583,020,800,200,556,632 to 1,585,699,199,899,559,333 (61 bits used)
- Median gap per sample: 0.854–1.632 s; minimum gap over all samples: 3,695 ns; largest kept gap: 593.2 s (a DAQ restart)
- Aggregate SHA-256 over the sorted sample files: `ebc89928c93244ba651b83587f49c4bc73d96f68030ee83582d83604e6c35628`
- Strict v2: verdict OK, best_bf 1.965 (top op `zl.delta_int`), gap_pct -5.29%. Nearest family is `tr_train:jpl_cad_jd` (fdist 0.239, d_bf 0.044, c_top3 0.045; not a clone, on fdist and on gap compatibility).

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings.
- `verify.sh`: re-run by me, `verify ok: samples=337 values=17265865 bytes=138126920 excluded=3`. It is an independent implementation (zlib, byte parsing, its own civil-date code, struct packing) and checks byte equality against the pinned raw-TSV sha256 values.
- build.sh reads only `sources.tsv` and the local `.data/downloads/<id>/<station>/<date>.tsv.gz`. The download log shows `fetched=340 cached=0`, each file validated.
- Bytes (struct `<Q` on 5 samples across stations and dates):
  - values are strictly increasing, with no duplicates;
  - gap std/mean is 0.996–1.005, i.e. exponential;
  - the last nanosecond digit and ns mod 25 are uniform, with no quantization lattice;
  - one raw TSV row checked by hand (1584230400, 221869168 → 1584230400221869168);
  - there is no overlap across midnight;
  - stations 510/512/513 share about 19% of events within 10 µs (real shower coincidences), and the streams are otherwise independent.
- Rights: I re-fetched a live 10-second ESD query for station 504; line 7 of its header is the CC BY-SA 4.0 statement. The HiSPARC help page has no conflicting terms. No credentials appear in any script.
- Novelty: `novelty.py` crashes on an unrelated recipe URL that contains brackets, so I ran it through a wrapper that tolerates bad URLs. No HiSPARC, nikhef or ext_timestamp hits exist outside this candidate. The only 'air-shower' hit is the Auger 32-bit PMT trace family, a different quantity. `--type`, `--instrument` and `--archive` each return 0.
- Minor defects, not blocking:
  - `README.md` line 18 has a stray fragment, "a few station-days.";
  - re-running `discover.sh` would overwrite the pinned `sources.tsv` with unpinned `-` bytes and sha256 (documented as run-once);
  - the semantic text says "ns since 1970", but HiSPARC timestamps follow its GPS-based timestamp convention.
