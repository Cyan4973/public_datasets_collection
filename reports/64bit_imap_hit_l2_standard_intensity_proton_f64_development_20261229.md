# IMAP HIT L2 standard-intensity proton float64 development

## Outcome

Accepted `imap_hit_l2_standard_intensity_proton_f64` after one repair cycle.
The recipe collects the native CDF_DOUBLE omnidirectional proton differential
intensity (`h_standard_intensity`) of the High-energy Ion Telescope (HIT) on
NASA's IMAP spacecraft at Sun-Earth L1. Each sample is one UTC-day Level-2 CDF
from the IMAP Science Data Center.

This family is distinct from the accepted `imap_hit_l1a_sectored_proton_counts_u16`:
- that recipe uses the L1A sectored raw counts (uint16) from different files;
- this one uses the L2 standard, non-sectored, calibrated intensity (count ×
  factor/livetime doubles).

Energetic-particle flux already exists at 64 bits (RBSPICE, REPT), so the
novelty is new content in a known modality.

The repair replaced a whole-day zero heuristic with a livetime rule that uses
the source's own per-minute signal. The SDC divides the zero-count statistical
uncertainty `h_stat_uncert_plus` by livetime:
- full-livetime zero bins carry exactly the nominal value;
- non-collection minutes carry about 7.14× nominal;
- near-zero-livetime minutes carry up to about 5×10⁴× nominal.

A whole minute is dropped when any zero bin exceeds 1.5× the pinned nominal
value.

## Source and rights

- Source: IMAP SDC query/download API
  (`api.imap-mission.com/query?instrument=hit&data_level=l2&descriptor=standard-intensity`).
  It lists 439 released files over 273 days; the highest (major, minor)
  version per day is pinned.
- Pinned list: `sources.tsv`, SHA-256
  `dd9eae0e20cb68277909e5147934ca53b62ac278f08891eb3c2a0614da2bd321`. It
  holds 273 files totalling 161,201,702 bytes, each pinned by size and S3
  ETag MD5.
- License: CC0-1.0. The NASA Science Data license says that data from
  NASA-led missions are Creative Commons Zero unless marked restrictive.
  IMAP is a NASA STP mission (in-file `Project`). The SPASE IMAP record links
  CC0-1.0. The in-file `Rules_of_use` is pinned and is not restrictive.
  `download.sh` fetches and checks both license pages.

## Shape and conversion

- Natural record: one daily CDF, holding up to 1,440 one-minute records × 12
  energy bins (1.99-13.42 MeV/nuc).
- Decoding: a pure-stdlib CDF v3 reader walks the zVDR chain and the VXR tree
  (VXRnext links and nested VXRs) to GZIP CVVRs. Data are little-endian IBMPC.
- Output: values are written bit for bit as `<d` in stored [minute, energy]
  order.
- Drop policy: whole records are dropped, never substituted, for
  fill/NaN/negative/>VALIDMAX values (none occurred) or under the livetime
  rule.
- Auxiliary: the kept records' TT2000 epochs form an int64 series.
- Documented source artifacts, kept as published:
  - bins 7-11 are zero in every minute of 2026-05-01..05-18, with nominal
    uncertainties;
  - at dynamic-threshold 0→1 transition minutes (07-31 records 676 and 1105,
    09-15 record 202) values are about 5× their neighbours; these produce the
    daily maxima 1,061.7 and 1,121.9;
  - at the 1→0 transitions values are about 0.2× their neighbours.

## Accepted output

- Pinned days: 273. Samples: 269. The days 2026-04-03..06 have no valid
  record because every minute is non-collection.
- Records dropped: 8,653, all by the livetime rule:
  - 04-02: 1,136
  - 04-03..06: 1,440 each
  - 04-07: 1,330
  - 07-20: 422
  - one each on 03-19, 06-17, 07-24, 09-12 and 09-25
- Primary values: 4,607,916. Primary bytes: 36,863,328.
- Auxiliary: 383,993 epochs, 3,071,944 bytes.
- Days: 254 full days. 15 are short; the smallest is 2026-04-07 with 1,320
  values, and none is below 1,000. Median sample: 17,280 values.
- Per day:
  - distinct values: 16..17,224 (median 127);
  - zero share: 0..99.6% (median 63%);
  - max: 0.024..1,121.9 (median 0.097).
- Family: 241,855 distinct values, 55.6% exact zeros. 89 days have a ≥ 80%
  mode; 3 days have a ≥ 99% mode.
- Strict v2: OK.
  - Nearest family: `nrel_dsgrid_tempo_ldv_l1l2_charging_load_f64`, fdist
    0.32 (d_bf 0.98, c_top3 0.99).
  - best_bf 15.78 (`zl.tokenize_numeric_sorted`), gap_pct -4.3.
  - Fill warning: mode share 0.926 on the sampled days. It reflects genuine
    zero counts and is documented.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it passes. An independent CDF walker
  re-derives every primary and auxiliary sample byte for byte.
- **Drops:** I recomputed the livetime drops with my own script. They match
  exactly: 8,653 records, on the same days.
- **Hidden reduced livetime:**
  - The uncertainty follows u = (√(n+1)+1)·q/L. I inverted it to get the
    livetime of every nonzero bin, including records without a zero bin,
    which the rule cannot see.
  - Every kept dt0 record has L0/L ≤ 1.316.
  - The 1,890 records at ≥ 5× are exactly the dt≠0 records, whose factor
    tables differ; none of them has a zero bin.
  - No near-zero-livetime spike remains.
- **Bytes:**
  - none of the 2,045,047 nonzero values is float32-exact, so float64 is
    honest;
  - there are no NaN, negative, fill or -0.0 values;
  - the daily timeline shows smooth SEP rise and decay;
  - the longest zero runs are consistent with Poisson zeros (09-27 is the
    disclosed outlier);
  - the only epoch gaps are the dropped 07-20 block and source gaps on
    05-13/14.
- **License:** I opened both downloaded license pages and confirmed the CC0
  statements.
- **Novelty:** `novelty.py --url` still crashes with "Invalid IPv6 URL" (a
  tooling bug). The term search and a manual grep find no HIT L2 product
  locally or downstream. `--type energetic_particle_flux` lists REPT and
  RBSPICE flux at 64 bits.
- **Interleave:** keeping the energy channels interleaved follows the
  accepted RBSPICE and REPT f64 precedent; the driver raised no interleave
  warning.
- **README:** its statistics match `ingest_stats.json`.
- **Doc nit:** the docs say -0.0 values are kept, but none occurs. This is
  harmless and does not block acceptance.
