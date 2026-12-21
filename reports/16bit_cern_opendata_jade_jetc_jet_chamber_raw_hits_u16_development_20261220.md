# JADE 1986 raw jet-chamber hits (pulse amplitude, drift time) uint16 development

## Outcome

Accepted `cern_opendata_jade_jetc_jet_chamber_raw_hits_u16`: two aligned native-uint16 primary series built from real 1986 e+e- collision data recorded by the JADE detector at DESY PETRA.

- `jetc_hit_pulse_amplitude_left_u16`: left-end charge-division pulse height of every jet-chamber hit, in raw ADC counts.
- `jetc_hit_drift_time_u16`: raw drift time of every jet-chamber hit, in TDC counts.

These are the corpus's first raw collider wire-chamber digitizations. The nearest collider material in the corpus is ColliderML simulated f32 tracker hit positions and PILArNet simulated LArTPC points. Strict v2 measures both series as novel (OK).

The recipe departs from the candidate card on purpose. The card's JAD001–JAD007 pool (JETC NR 8) turned out to be Monte-Carlo, not detector data:
- the run number is 0 everywhere;
- timestamps are placeholders;
- dates run up to 1988, after JADE stopped in 1986;
- every event carries VECT generator banks.

The builder therefore collected real 1986 raw data (running period 27, JETC format code 102). Format 101 (1979–85) was rejected because it stores drift time in 8 bits.

## Source and rights

- Source: CERN Open Data Portal record 26999, "Raw electron-positron collision event data from the JADE detector (DESY-PETRA)". The record holds 2,862 tape files (620.7 GB).
- License: CC0-1.0. The record API metadata reads `"license": {"attribution": "CC0-1.0"}`, and download.sh re-checks it on every run.
- Access: anonymous HTTPS from `https://opendata.cern.ch/eos/opendata/jade/datasets/jadetapes/`.
- Pinned files: 8 files, 3,399,109,560 bytes, with sizes and adler32 taken from the record's `_file_indices`. Each checksum is unique in the record. The files form four contiguous two-file blocks:

| block | files | dates |
|---|---|---|
| JAD010_A | JAD010 file003–004 | May 1986 |
| JAD013_A | JAD013 file005–006 | June 1986 |
| JAD018_A | JAD018 file002–003 | August 1986 |
| JAD023_A | JAD023 file003–004 | October 1986 |

## Shape and conversion

The tapes use the FPACK/BOS layout with big-endian 32-bit words. The pure-stdlib parser works as follows:
- it reads 6930-word physical records;
- it reassembles logical records from segment codes 0–3;
- it rebuilds banks split across records from NPREV and NCOL·NROW (102,641 continuations).

For each JETC bank (NR 0, B16, hw[0]=102, hw[1]=0), hits are the 4-halfword groups `(8·wire+hit, amp_left, amp_right, drift_time)` in `hw[100 : 100+hw[99]-1]`.
- The build checks that the hit area ends exactly at the bank end and that every wire lies in its cell.
- Halfwords 2 and 4 are written little-endian with no scaling or remapping.
- The right-end amplitude (symmetric sibling) and the wire code (address) are not emitted.

The natural record is one complete data-taking run. A run counts as complete when it starts with its begin record (event 0, type 64), is followed by another run in the same block, and has at least 1,000 hits.

Skipped data is counted, capped and verified:
- JETC banks with hw[1]≠0: 6,311 with value 1 and 82 with value 3, out of 700,917 (0.91%, cap 5%).
- Malformed banks: 0 (cap 0.1%).
- Runs: 4 cut at a block edge, 3 under 1,000 hits, and 1 special run (29605, JETC only in type-15 records).
- 2,594,527 hits fell in skipped runs.

Format 102 has no sentinels. Zeros are genuine and kept.

## Accepted output

- Physical records: 122,623. Logical records: 724,072. JETC banks used: 694,461.
- Samples: 212 runs per series, 424 files.
- Hits per series: 129,273,488.
- Bytes: 258,546,976 per series, 517,093,952 primary in total.
- Run size: minimum 1,024, median 697,938.5, maximum 1,085,936 hits.
- Amplitude-L: 0..3,574, with 3,823,178 zeros (2.96%).
- Drift time: 0..20,587, with 649,922 zeros (0.50%).
- Strict v2 (OK):

| series | best_bf | nearest family | fdist | gap_pct |
|---|---|---|---|---|
| amplitude | 1.573 | GOLD photon x-pixel u16 | 0.2027 | -0.19% |
| drift time | 1.224 | MM285 IDAT bead mean u16 | 0.2457 | -2.18% |

  There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

**Gate and verify**
- `gate.py` PASS with no warnings.
- `verify.sh` run by the judge: VERIFY OK, 212 runs re-derived and byte-compared in 83 s through a separate parser.
- build.sh calls only the local parser on `.data/downloads`.

**Rights**
- I opened the local record JSON: recid 26999, license CC0-1.0, and each of the 8 pinned adler32 values appears once among the record's files.
- No credentials in any script, and no personal data.

**Raw decode** (judge's own, 303 unsplit JETC banks from JAD018/file002)
- The layout `(8·wire+hit, L, R, T)` is confirmed: hit index concentrated at 0, corr(L,R)=0.22 (charge division), R=0 with L>0 cases present.
- Drift time falls monotonically along adjacent wires on a track (7590, 7162, 6747, 6263, 5859, 5436, 4998, 4521, 4109).

**Bytes** (7 runs across the 4 blocks, plus a 1-in-10 run subsample of 14.3M hits)
- Amplitude: p50 about 285 and p99 about 1,900 in every block.
- Drift time: p50 about 4,300 and p99 about 12,700.
- Low bits are uniform. Amplitude uses 12 bits and drift time about 15, so the 16-bit width is honest.
- About 10.5% of drift times sit on the lattice 85k+17. The fraction is stable per run (0.10–0.11 in every block) and reads as a property of the digitizer's interpolation, not a mix of regimes.
- 20587 is a rare top value (25 of 14.3M hits).
- All 212 sample SHA-256 values are distinct.

**Novelty**
- novelty.py terms, type, instrument and archive find nothing comparable (0/0/0).
- `novelty.py --url` crashes on every URL ("Invalid IPv6 URL", a tool bug). A manual grep found no other manifest or download.sh using opendata.cern.ch or eospublic.

**Homogeneity**
- Period 27 and format 102 are enforced as fatal checks on every bank.
- Per-run medians stay stable from May to October 1986: amplitude 197–325, drift time 3,457–4,575.
