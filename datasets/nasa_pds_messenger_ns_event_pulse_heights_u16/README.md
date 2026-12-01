# MESSENGER NS event-mode neutron pulse heights (BPP / BPS), uint16

Per-event raw ADC pulse heights of time-correlated double-pulse (fast-neutron)
events in the borated-plastic (BP) scintillator of the MESSENGER Neutron
Spectrometer in Mercury orbit. The source is the NASA PDS Geosciences Node
volume `MESSNS_1001` (data set `MESS-E/V/H-GRNS-2-NS-RAWDATA-V1.0`), product
type `NS_EVENTS` (`NS_EVTYYYYDDDZZZ.DAT`, one product per Earth day).

A fast neutron gives a prompt light pulse while it moderates in the plastic
(Ep, **BPP**). After it thermalizes it is captured by 10B(n,alpha)7Li, which
gives a delayed pulse (Ec, **BPS**). The time between the two pulses is
**TTSP** (SIS sec. 5.1). The event mode records up to 255 such events per
telemetry packet, with Ep and Ec at 16-bit precision and TTSP at 8-bit.

One sample = one series of one daily product: all valid events of that day, in
row and item order, emitted unchanged as little-endian uint16.

| series | role | content |
| --- | --- | --- |
| `ns_evt_bpp_prompt_pulse_height_u16` | primary | EVT_MODE_BPP, prompt pulse height |
| `ns_evt_bps_capture_pulse_height_u16` | primary | EVT_MODE_BPS, capture pulse height |
| `ns_evt_ttsp_time_to_second_pulse_u16` | auxiliary | EVT_MODE_TTSP (2-255), aligned per event |

## Source format

`label/ns_evt.fmt` defines fixed 1538-byte big-endian rows: MET u32,
ORBIT_NUMBER u16, EVT_MODE_LEN u16, then three 255 x u16 arrays (TTSP at byte 9,
BPP at 519, BPS at 1029, all `MSB_UNSIGNED_INTEGER`). Only items
`[0:EVT_MODE_LEN]` are valid. The FMT says the remaining items "do not contain
valid data and will default to 0". Build and verify assert that this padding is
zero, then drop it. Rows with EVT_MODE_LEN = 0 contribute nothing.

## Scope (234 daily products, 823,974,790 download bytes)

- Window: 2011-03-24 .. 2015-04-29, the Mercury-orbit phases `MERCURY ORBIT`
  through `MERCURY ORBIT YEAR 5`. It starts on the first full day after the
  post-MOI NS-off period and stops before the last, partial day. Every row must
  have ORBIT_NUMBER > 0, which build and verify enforce as fatal.
- Exclusions: every day touched by an NS-off, high-voltage-off or safing
  interval listed in `document/mess_ns_edr_ds.txt`, including the eclipse
  shutdown of 2011-05-24..06-03, maneuver HV-offs, the March 2012 SPE safing,
  the April 2012 orbit change and the 2012-2014 energetic-particle safings. For
  energetic-particle safings, and for safings without a stated cause, ±1 day is
  excluded as well. The list is `EXCLUDED_INTERVALS` in `scripts/ns_evt.py`.
  That leaves 1,405 eligible days.
- Subset: every 6th eligible day, starting with the first. This gives 235
  days spread evenly over four years (56/58/53/60/8 per mission-phase year).
  It keeps the download near 824 MB, against ~5.0 GB for all eligible days.
- Post-selection drop: 2013-01-09 is removed after the stride, so the other
  selected days keep their positions (`POST_SELECTION_DROPS` in
  `scripts/ns_evt.py`), leaving **234 products**. It is the first day after
  the 2013-01-08 spacecraft MET reset: its label clock count is `2/13604`
  (partition 1 changed to 2), and all 3,536 rows carry ORBIT_NUMBER = 0, which
  breaks the ORBIT_NUMBER > 0 rule. The first download caught this. In the
  other 234 products no row has ORBIT_NUMBER = 0. The next selected day,
  2013-01-15, has orbits 1618-1621. The pulse-height content of 2013-01-09 is
  probably valid, but it was dropped rather than exempted from the orbit rule.
- Day drop rule: a day with < 1000 events or a constant primary series is
  dropped and listed in `filtered/<id>/build_summary.json`.

## Probe evidence (2026-11-30)

The probe range-fetched 200 rows from each of 13 days spread over 2011-2015,
plus the whole of 2011-089 (946 rows, 140,442 events):

- BPP: p1 ~33, median 160-200, p99 2,000-2,400, bulk maximum ~5,400, mode ~50.
  Percentiles are stable across 2011-2015, so no gain change is visible.
- BPS: minimum ~76-87, median ~180-240, maximum exactly 1000 (the commandable
  "capture energy limit" of the catalog). No value above 1000 was seen.
- TTSP: 2..255, median ~20.
- 2012-030 (late-January 2012 solar particle event, not in the selection)
  behaves differently: 198/200 rows hold the full 255 events and the TTSP median
  is 70. Elevated particle background shows up there as more random
  coincidences. The build records per day `rows_full_255` and the TTSP median,
  and lists days with a TTSP median above 40 in `build_summary.json`. These days
  are kept, and the realized list must be reviewed in the build phase.

### BPP near-full-scale tail

19 of 298,377 probed BPP values (0.006%) lie in 65,440..65,532, separated from
the bulk (max 5,396) by an empty gap. Read as int16 they would be -96..-4,
which suggests wrapped small negative pulse heights or an ADC
underflow/overflow code. Neither the SIS nor the FMT documents them, and the FMT
declares the field unsigned. **Policy:** they are kept unchanged as stored ADC
words, not dropped and not remapped. Each BPP sample counts them in the index
(`count_ge_65280`, plus `count_5500_to_65279` for anything inside the gap), and
`build_summary.json` reports the total. verify.sh fails if they exceed 0.1% of
BPP values.

**Realized (234 days, 48,857,985 events):** 1,936 BPP words (0.004%) lie in
65,294..65,535 (164 distinct values) and nothing lies in 5,441..65,293. The
histogram settles the question the probe left open. Counts per value at
65,526..65,535 (19-29) continue the flat floor at 0..3 (20-22) across the
0/65,535 boundary and grow toward 65,535. These words are therefore the
two's-complement wrap of small negative (baseline-subtracted) pulse heights,
not a saturation or flag code. They are still kept unchanged, as stored uint16.
BPS shows the same effect 6 times (65,420..65,535). Its bulk otherwise ends
at exactly 1000.

## Realized build (2026-11-30)

- 234 products, 0 dropped, 48,857,985 events. 3 series x 234 samples, each
  series 97,715,970 bytes, so 195,431,940 primary bytes. Events per day:
  95,581 to 707,922, median 202,616.
- Elevated-background days: 7 of 234 days have a TTSP median above 40,
  against 18-39 on the others: 2011-160, 2011-277, 2012-028, 2012-074,
  2012-080, 2014-246, 2014-351. Most fall in well-known solar energetic
  particle episodes (June 2011, late January 2012, March 2012, September
  2014). The attribution of 2011-277 and 2014-351 is not checked against an
  event list. On these days more rows hold the full 255 events, but the
  pulse-height scale is unchanged. Per-day BPP p1/p50/p99 is 30-34 /
  137-221 / 2,254-3,059 on them and 32-34 / 154-201 / 2,076-2,891 on the
  227 quiet days. The BPS median rises from 178-218 to 202-278 and p99 from
  864-947 to 932-969, because random coincidences make up more of the
  events. Same detector, same quantity, higher background: they are
  **kept**, and listed in `build_summary.json` (`days_ttsp_median_gt_40`).

## Scripts

- `discover.sh` fetches metadata only and was already run; a rebuild does not
  need it. It fetches `index/index.tab`, the volume MD5 manifest
  `messns_1001_200430.md5` and the 2011-01..2015-04 month listings, then runs
  `scripts/ns_evt.py plan`, which writes `sources.tsv` (URL, size and
  volume MD5 of every .dat/.lbl, plus rows = size / 1538).
- `download.sh` fetches the 234 .dat/.lbl pairs and `ns_evt.fmt`, resumably,
  4 in parallel. It checks each file's pinned size and volume-manifest MD5, the
  label (FIXED_LENGTH 1538-byte records, FILE_RECORDS == ROWS == size / 1538,
  `NS_EVT.FMT`, `NS_EVENTS`, product ID, MERCURY ORBIT phase) and the FMT
  column layout.
- `build.sh` runs `scripts/ns_evt.py check` and then `build`, from local files
  only. It writes `samples/<id>/<series>/ns_evtYYYYDDDzzz.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_summary.json`.
- `verify.sh` runs `scripts/verify_ns_evt.py`, an independent decoder
  (`struct.unpack_from` and `int.from_bytes`, where build uses
  `array.byteswap`). It re-checks MD5s and labels, ORBIT_NUMBER > 0,
  EVT_MODE_LEN <= 255 and zero padding, re-applies the drop rule, and
  byte-compares every sample. It also checks the index (role, min, max,
  distinct count, tail count), the sample listing and the manifest totals. It
  rejects degenerate samples (< 50 distinct values, one value > 50%), exact
  duplicates and an oversized BPP tail.

## Rights

NASA PDS public archive under the NASA SMD open scientific data policy
(`LicenseRef-NASA-PDS`). The volume states no restriction. This is the same
basis as the accepted `nasa_pds_messenger_grs_hpge_gamma_spectra_u16`, which is
the sibling GRNS volume on the same node.

## Novelty and risk

There is no neutron-spectrometer or event-mode neutron family in `datasets/`,
the registry or the downstream mirror. The nearest families are the
`nasa_pds_lro_crater_pha_events_u16` silicon-telescope pulse heights and the
`nasa_pds_messenger_grs_hpge_gamma_spectra_u16` histograms. CRaTER is a
different detector and process: GCR energy deposits in silicon, six detectors
interleaved. GRS is the same mission but a different representation: spectra,
not event lists. Event streams like these are noise-like (zlib ratio
~0.70-0.74), so redundancy can only be judged on bytes, with zlsim, after the
build.

zlsim gate (2026-11-30, 16-bit library): verdict **OK**, neither series
redundant (thresholds: loss 0.03 and distance 0.05).

- BPP: own ratio 1.636. Nearest by distance is voltage-clamp Im i16 (0.0627,
  loss 0.126). Lowest loss is HYG star magnitudes (loss 0.0006, distance
  0.104).
- BPS: own ratio 1.821. Nearest by distance is Prophesee event x u16 (0.0729,
  loss 0.058). Lowest loss is NICER PI channels (loss 0.0018, distance
  0.109).
- Neither CRaTER PHA nor MESSENGER GRS is among the 10 nearest families of
  either series.
- Both nearest distances (0.063 and 0.073) lie below the 0.12 `STRONG`
  level, so the result is OK, not STRONG.
