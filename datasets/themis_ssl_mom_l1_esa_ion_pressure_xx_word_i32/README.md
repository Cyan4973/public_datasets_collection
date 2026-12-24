# THEMIS L1 onboard moments: ESA-ion pres1 word (int32)

Raw onboard-computed partial plasma moment of the THEMIS ESA ion
distribution: the first diagonal component (`pres1`, ~Pxx) of the
momentum-flux (pressure) tensor, accumulated by the THEMIS IDPU every
spacecraft spin (~3 s) and telemetered as a 32-bit integer in ADC units. Source:
the Level-1 daily moments CDFs `thX_l1_mom_YYYYMMDD_v01.cdf` of the inner
probes A, D and E on the UC Berkeley SSL THEMIS server.

- One sample = one probe-day: the `pres1` ESA-ion word of every spin record
  that passes the quality policy, in stored (time) order, little-endian int32.
- 139 probe-days, every 50 days from 2008-01-01 to 2026-11-22, probes rotating
  A, D, E (46-47 days per probe). ~12k-31k values per day, 3,574,102 values,
  14,296,408 bytes in total.
- License: CC0-1.0 (NASA Science Data default for NASA-led missions; the
  SPASE records of the THEMIS-A/D/E MOM products declare CC0-1.0). See
  `manifest.toml` `[license]`.

## Quantity and homogeneity

`thX_mom` is CDF_INT4 `[record][4 type][13 component]`. Types (from
`thX_mom_labl_type`, VAR_NOTES `01=ESA-ions, 02=ESA-electrons, 03=SST-ions,
04=SST-electrons`) and components (`thX_mom_labl_comp`: `dens flux1 flux2 flux3
pres1 pres2 pres3 pres4 pres5 pres6 hflx1 hflx2 hflx3`). Only `[0][4]` (ESA-ions,
pres1) is kept: one quantity, one instrument design (identical ESA/IDPU on A,
D, E), one unit, one cadence.

Label elements are fixed-width CDF_CHAR (13 and 5 chars) read with C-string
semantics: each ends at its first NUL, then trailing blanks are stripped. Older
files pad with blanks. Files reprocessed in 2026 NUL-terminate and leave stale
buffer bytes after the NUL (`b'esa_ions\x00\x001] '`, `b'sst_ions\x00\x00ons'`),
which are ignored. The selftest uses that exact 2026 byte layout.

- The other words are not mixed in. ESA-electron words sit on a decompressed
  pseudo-float lattice with few distinct values, and the flux words are signed.
  They are a different regime.
- ARTEMIS probes B and C (lunar orbit since 2010) are excluded.
- In the 7 probe files (2008-2025, all three probes) the packet-header iESA
  moment shift (CDI bits 14-12) was 0, the ESA-ion sweep mode was 1 and the
  solar-wind flag was 0 throughout. The values span 2-3 orders of magnitude
  within a day (magnetosphere vs magnetosheath/solar wind). That is natural
  plasma variability, not a scale switch.
- Probed values: min ~8e4, max ~1.6e8, essentially every value distinct
  (mode share ~1e-4), geometric trailing-zero histogram (no lattice), 4-36% of
  values >= 2^24 per day. This is a genuine 32-bit quantity, not a widened
  16-bit code.

## Record policy (decided before the build)

Each record is dropped whole, and counted, on the first failing test:

1. `thX_mom_qf` bit0 (ESA data valid) clear: `dropped_esa_invalid_records`
2. any of qf bits 2-7 set: `dropped_qf_undefined_bits_records`. These bits
   are undefined in the qf VAR_NOTES. In the probes they are set only on
   corrupted spins whose words jump to near +/-2^31 (thd 2009-03-15: 6
   records, thd 2019-04-15: 5 records). Bit0 alone misses some of these spins.
3. pres1 == FILLVAL -2147483648: `dropped_fill_records`
4. pres1 <= 0: `dropped_nonpositive_records` (a pressure diagonal is positive)

Realized drop totals over the 139 days: 11,926 ESA-invalid, 350 undefined-qf-bit,
0 fill, 12,646 non-positive records; 2 backward time steps. Kept values that
pass the policy are not otherwise filtered: 10 isolated single-spin spikes or
dips (>10x both neighbours) in 9 days and 37 values >= 2^30 remain as
telemetered (e.g. tha 2009-03-26 max 2.08e9 vs p99.9 7.2e7). They are not
flagged by qf, so the recipe does not guess which are corrupted.

qf bits 8-15 hold a nibble 0x5 or 0xA. It tracks the SST attenuator/cover
state (packet header byte 13 0x89 vs 0x86). It does not affect the ESA-ion
words and is not used. bit1 (SST valid) is ignored for the same reason. A day
with fewer than 1,000 kept values would be skipped and recorded. The probes
show no such day.

## Day selection

The rule was fixed before any value was read: target k = 2008-01-01 + 50·k
days (k = 0..138), probe = (tha, thd, the)[k mod 3]. `discover.sh` resolves each
target to the first of offsets 0, +1, -1, ... ±10 days whose file exists,
passes the identity and layout checks, and has ≥ 10,000 `thX_mom` records. It
uses only HEAD requests and CDF descriptor ranges, never moment values. 6
targets moved by 1-2 days: tha 2009-08-23 missing, tha 2016-03-19 (1,552
records), thd 2020-01-18, thd 2020-11-13, thd 2023-09-29 (6.7k-8.3k records),
and tha 2026-06-25 missing. The result is pinned in `sources.tsv` (size, Apache
ETag, Last-Modified, record count). `scripts/themis_mom.py` enforces its
SHA-256 and checks that every row matches the target rule.

## Download (range requests)

`download.sh`:

1. Runs the synthetic self-test.
2. Fetches the license evidence: the NASA license page and the three SPASE MOM
   records.
3. Runs a liveness range GET.
4. Runs the block plan loop. In each round, each day reports the 64 KiB blocks
   its parser needs next. That is the CDR/GDR, the zVDR and attribute chains
   (blocks 0-1), the label/qf/time VXRs and VVRs, the `thX_mom` VXR, and finally
   the `thX_mom` VVR. `scripts/fetch_range.sh` fetches them in runs of at most
   4 MiB. Each response must be 206 with the exact `Content-Range` and the
   pinned ETag.
5. Fetches the smallest pinned file whole as a control, with resumable curl.
6. Runs `inventory`, which applies every identity/layout check, compares record
   counts with the pins, and checks that the control day's range decode equals
   its whole-file decode.

Expected transfer is about 0.83 GB, roughly 221 bytes per record, about 76% of
the 1.08 GB of whole files. Re-runs resume at run granularity.

## Build and verify

- `build.sh`: decodes `thX_mom` (asserting exactly one plain VVR), applies the
  policy and writes
  `samples/<id>/esa_ion_pres1_word_i32/<year>/thX_l1_mom_<date>_esa_ion_pres1.bin`.
  It also writes `index/<id>/samples.jsonl` (required fields plus probe, date,
  per-sample policy counts, min/max, distinct values, mode share, share
  ≥ 2^24, SHA-256) and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/verify_samples.py` has its own CDF walk. It reads the
  VXR offsets at 28 + 8·Nentries and requires one VXR with one entry for
  `thX_mom`. It re-applies the policy, byte-compares every sample, recomputes
  every index field, and re-derives skipped days. It rejects degenerate samples
  (< 1,000 distinct values, mode share > 5%, constant, duplicate). It requires
  all three probes and every year 2008-2026, checks the manifest totals, and
  repeats the control whole-file vs range comparison.

## Breadth check at authoring time

On 7 probe days, Strict v2 (`zlsim.py gate`) gave verdict OK. The nearest
family was `noaa_nos_sfbofs_fvcom_salinity_f32` at fdist 0.177 (> 0.15),
d_bf 0.061, c_top3 0.061. No noisy-counter i32 family was close. The nearest
i32 family was the PhysioNet SCG patch, at fdist 0.218. Own ratio 1.60
(field_lz), production gap -0.02%.
