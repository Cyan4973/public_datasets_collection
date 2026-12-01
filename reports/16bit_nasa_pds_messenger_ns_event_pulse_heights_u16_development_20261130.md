# MESSENGER NS event-mode neutron pulse heights uint16 development

## Outcome

Accepted `nasa_pds_messenger_ns_event_pulse_heights_u16` from the NASA PDS
Geosciences Node volume `MESSNS_1001` (data set
`MESS-E/V/H-GRNS-2-NS-RAWDATA-V1.0`, product type `NS_EVENTS`).

Each sample holds one series of one Earth day: all valid time-correlated
double-pulse (fast-neutron) events recorded by the borated-plastic (BP)
scintillator of the MESSENGER Neutron Spectrometer in Mercury orbit, in
telemetry order. There are two primary series:

- BPP: prompt pulse height, the energy a fast neutron deposits while it moderates in the plastic.
- BPS: delayed capture pulse height, from 10B(n,alpha)7Li.

TTSP (time to second pulse, 2..255) is emitted as an aligned auxiliary series.

This is the corpus's first neutron-spectrometer family. Its modality,
per-event detector pulse-height lists, is shared with the accepted
`nasa_pds_lro_crater_pha_events_u16` and `nasa_heasarc_nicer_pi_i16`, so
novelty is recorded as new content in a known modality. zlsim rates it OK:

| Series | Nearest by distance | Distance | Loss |
| --- | --- | --- | --- |
| BPP | `dataverse_yiqibu_voltage_clamp_current_i16` | 0.0628 | 0.126 |
| BPS | `tumvie_prophesee_gen4_events_xy_u16` | 0.0729 | 0.058 |

Neither CRaTER nor MESSENGER GRS is among the 10 nearest families of either series.

## Source and rights

- Source: `https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-grns-2-ns-rawdata-v1/messns_1001/`
- Products: 234 `NS_EVTYYYYDDDZZZ.DAT` daily tables (535,465 rows of 1538
  bytes, 823,545,170 bytes) with their PDS3 labels, plus `label/ns_evt.fmt`
  (2,964 bytes, MD5 `8b3d0c6eb7ec25e27d96f7a42d5b29b7`).
- Downloaded bytes: 823,971,826 (tables + labels) + 2,964 (FMT).
- Pinning: `sources.tsv` (SHA-256
  `745af8db1d37109481b8898e45a0046dad3efe8894a625944ca9c85d3f8d64f6`) lists
  the URL, byte size and volume-manifest (`messns_1001_200430.md5`) MD5 of every
  .dat and .lbl, plus the row count (= size / 1538).
- License basis: NASA SMD scientific information policy ("information
  produced from SMD-funded scientific research activities be made publicly
  available"; "Mission data are released as soon as possible").
  - The volume AAREADME says "The data may be used for research and
    publication" and states no restriction.
  - This is the same `LicenseRef-NASA-PDS` basis as 14 accepted recipes,
    including the sibling `nasa_pds_messenger_grs_hpge_gamma_spectra_u16`.

## Shape and conversion

`ns_evt.fmt` defines fixed 1538-byte big-endian rows:

- header: MET u32, ORBIT_NUMBER u16, EVT_MODE_LEN u16
- three arrays of 255 x u16 `MSB_UNSIGNED_INTEGER`: EVT_MODE_TTSP (byte 9),
  EVT_MODE_BPP (byte 519), EVT_MODE_BPS (byte 1029)

Only items `[0:EVT_MODE_LEN]` are valid; the rest defaults to 0. Build and
verify assert the padding is zero, then drop it. Rows with EVT_MODE_LEN 0
contribute nothing. One row is one 20 s (or 300 s) telemetry accumulation.

A day's kept items are concatenated in row and item order and written as
little-endian uint16. The only conversions are padding removal and the byte
swap; values are unchanged.

Selection:

- Window: 2011-03-24..2015-04-29, mission phases MERCURY ORBIT through
  MERCURY ORBIT YEAR 5.
- Exclusions: every day touched by an NS-off, HV-off or safing interval in
  `document/mess_ns_edr_ds.txt`, with ±1 day around energetic-particle and
  unexplained safings. That leaves 1,405 eligible days.
- Subset: every 6th eligible day, giving 235 days.
- Post-selection drop: 2013-01-09, the first day after the MET reset, where all
  rows carry ORBIT_NUMBER 0. Result: 234 products.
- ORBIT_NUMBER > 0 on every row and EVT_MODE_LEN ≤ 255 are fatal checks.

BPP near-full-scale words:

- 1,936 words (0.004%) lie in 65,294..65,535, with nothing in 5,441..65,293.
- They continue the flat floor at 0..3 across the wrap, so they read as int16
  wraps of small negative baseline-subtracted heights.
- They are kept as stored uint16, counted per sample in the index, and verify
  fails if they exceed 0.1%.
- BPS has 6 such words.

## Accepted output

- Products: 234 (0 dropped)
- Primary series: 2 (BPP, BPS); auxiliary: TTSP
- Primary samples: 468 (234 per series)
- Events (values per series): 48,857,985
- Primary values: 97,715,970
- Primary bytes: 195,431,940 (97,715,970 per series)
- Events per day: 95,581 min, 202,616 median, 707,922 max (2014-246, an SEP day)
- BPP pooled: bulk 0..5,440, mode 49 (0.55%), p1 33, p50 175, p99 2,228
- BPS pooled: 1..1000, mode 152 (0.96%), p1 110, p50 186, p99 896
- High-background days (TTSP median > 40), kept and listed: 7 of 234
  (2011-160, 2011-277, 2012-028, 2012-074, 2012-080, 2014-246, 2014-351)

## Judge checks

- `gate.py`: PASS, no warnings (values 97,715,970; bytes 195,431,940; 468
  samples; median 202,616).
- `verify.sh` run by the judge: exit 0, `verify ok products=234 dropped=0
  bpp_ge_65280=1936`. It decodes independently with `struct.unpack_from`,
  re-hashes MD5s, and byte-compares every sample. It also checks index
  role/min/max/distinct/tail counts, stray files and manifest totals.
- Locality and secrets: `build.sh` and `verify_ns_evt.py` contain no network
  calls. The credential-pattern scan of all scripts was clean.
- Pooled histograms of all 3 series over all 234 samples confirm the
  ranges, the empty gap below the wrap tail, and the flat floor continuing
  across 0/65,535. BPS at 1000 (3,716 counts) matches its neighbours, so 1000
  is a hard capture-energy limit, not a pile-up.
- Raw `.dat` rows on 10 days spread over 2011-2015 are clean: MET is strictly
  monotone, the cadence is 20 s/300 s, no row payload is duplicated, and
  events are in natural unsorted order. The first 12 values of 4 samples
  match my own big-endian decode of the source rows.
- Homogeneity: per-day BPP p1 is 32-34 in every year and p50 154-201 on quiet
  days. BPS p1 is 104-112, and its 1000 cut holds throughout. No gain or
  threshold change is visible. On SEP days only the BPS median shifts
  (202-278), which reflects the mix of random coincidences under the same
  instrument and unit.
- Documents: I fetched `document/mess_ns_edr_ds.txt`. Every NS-off, HV-off
  and safing interval in its operations notes, from May 2011 to January 2015,
  appears in `EXCLUDED_INTERVALS`. The Event Mode Length (0-255) and Capture
  Energy Limit parameters match the recipe.
- Rights: I opened the NASA SMD policy page and the volume AAREADME. Both
  quotes are as cited.
- Novelty: ran `novelty.py --url/--terms/--type/--instrument/--archive` and
  `--vocabulary`, and searched the downstream `transformer/source_data/16` in
  code search. No MESSENGER NS or neutron-event family exists anywhere.
  `particle_detector_pulse_height` (CRaTER) and `photon_event_attributes`
  (NICER PI) share the modality, so the scout's `new_modality` claim is
  downgraded to `new_content_same_modality`.
