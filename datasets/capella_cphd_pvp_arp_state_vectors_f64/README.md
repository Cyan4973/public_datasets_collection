# capella_cphd_pvp_arp_state_vectors_f64

Per-pulse antenna phase-centre (APC/ARP) **positions** (m) and **velocities**
(m/s), in ECEF, at transmit and at receive. They come from the CPHD 1.0.1
per-vector-parameter (PVP) block of 30 Capella Space X-band HH spotlight
collects, kept as native float64.

| | |
|---|---|
| Source | Capella Space Open Data, AWS bucket `capella-open-data` (anonymous, not requester-pays) |
| Discovery | Capella STAC CPHD collection `stac/capella-open-data-by-product-type/capella-open-data-cphd/collection.json` (not a bucket listing) |
| License | CC BY 4.0 (AWS registry `capella_opendata.yaml`; STAC collection `rel=license` link). Credit "Capella Space" and keep the collect names. |
| Regime | CPHD/1.0.1, MONOSTATIC, SPOTLIGHT/SP, HH, CI4/FX, Capella SAR Processor 2.49.0, NumBytesPVP 280, one fixed PVP layout |
| Scope | 30 collects, satellites C02 C03 C05 C06 C08 C09 C10, 2021-03-25 .. 2023-09-11, 13 (year, satellite) groups |
| Output | 2 primary series x 30 samples, 7,394,517 pulses, 44,367,102 values and 354,936,816 bytes per series (709,873,632 bytes total) |
| Download | 2,070,835,896 bytes: PVP byte ranges plus about 12 KB of header and XML per file. The 15-25 GB signal blocks are never requested. |

## What the numbers are

A CPHD file stores one 280-byte big-endian PVP record per radar pulse
(about 10 kHz PRF, 20-30 s dwell, 144k-294k pulses per collect). This recipe
emits two of its parameter groups:

- `capella_cphd_arp_pos_ecef_f64`: per pulse `[TxX, TxY, TxZ, RcvX, RcvY, RcvZ]`
  in metres. TxPos is the APC position at the pulse's transmit time. RcvPos
  is the position at its echo receive time, about 4.6 ms later. Magnitudes
  are about 6.9-7.0e6 m.
- `capella_cphd_arp_vel_ecef_f64`: the same layout for TxVel and RcvVel in
  m/s, with magnitudes of about 7.2-7.3 km/s.

Pulse order is preserved, and one sample is one collect. The words are copied
bit for bit (big-endian to little-endian), and no arithmetic is applied.

**Disclosure:** these values are the processor's per-pulse evaluations of
Capella's orbit solution, not independent GNSS fixes. Within a collect they
are very smooth: the per-pulse position step is about 0.64 m and the second
difference is about 1e-8 m. Tx and Rcv are distinct evaluations, offset by
the two-way propagation delay, and are never bit-identical in the probes.
download.sh, build and verify all enforce this.

Not emitted: TxTime and RcvTime (linear ramps), and the PVP words that the
probe found constant within a collect (SRPPos, aFRR1/2, FX1/2, FXN1/2, TOAE1,
TDTropoSRP, TDIonoSRP, SC0, SCSS, SIGNAL). AmpSF, aFDOP and TOA1/2/E2 are
also left out, because they are other quantities and would be separate
families.

## Selection (`discover.sh` -> `scripts/discover.py`, metadata only)

1. Take every STAC item named `CAPELLA_Cnn_SP_CPHD_HH_<2021|2022|2023>...`.
   There are 155.
2. For each item, fetch the STAC item JSON (HH asset href) and bytes
   0..32767 of the `.cphd` (KVL header plus XML).
3. Apply the regime filter in `scripts/cphd.py:regime_problems`. The version
   test uses the header string, not the filename. 120 files qualify. The 35
   exclusions are listed in `discovery_probes.tsv`:
   - 14 are CPHD/1.1.0
   - 10 come from processor 2.52.0/2.53.1, with no ModeID
   - 9 have 256- or 272-byte PVP records
   - 2 have no processor tag
4. Group the qualifying files by (year, satellite) and order each group by
   sha256(name). Take one file per group per round until there are 30 files
   or the next one would push primary output over 800 MB.

`sources.tsv` pins the following for each file: URL, NumVectors, PVP
offset/size, XML offset/size, object size, S3 ETag and Last-Modified, and the
sha256 of the head bytes and of the PVP block. The `pvp_sha256` column was
filled from `downloads/<id>/pvp_sha256.observed.tsv` after the first download
(2026-11-29); download/build/verify enforce it.

## Scripts

- `download.sh`: runs a one-byte liveness GET, then for each file
  range-fetches the head and validates it with `recipe.py check-head` (head
  sha256, CPHD/1.0.1, regime, layout, PVP size = NumVectors*280, pinned
  offsets). It then range-fetches the PVP block and validates it with
  `recipe.py check-pvp`: length, sha256 when pinned, all finite,
  |pos| 6.6-7.2e6 m, |vel| 7.0-7.8 km/s, strictly increasing TxTime,
  0 < RcvTime-TxTime < 20 ms, and Tx/Rcv not bit-identical. Resume works by
  requesting only the missing byte range. Only a 206 response is accepted,
  with `--max-filesize` capped at the missing length so a full-object 200
  can never be written. Stalls are caught with `--speed-limit`/`--speed-time`,
  and there is no `--max-time`.
- `build.sh`: works from local files only. Decoding uses `array.byteswap` and
  extended slices, and repeats the same checks. It writes samples plus
  `index/<id>/samples.jsonl`. Min/max are computed from the stored float64
  values, and each row also carries sha256, pulses, value order, unit and
  source URL.
- `verify.sh`: an independent regex KVL/XML reader and a per-record
  `struct.unpack_from` decoder. It re-derives both samples per collect and
  byte-compares them (sha256). It also checks index fields, min/max and
  sha256, manifest totals, finiteness, the norm windows, at least n/2
  distinct values per component, and Tx != Rcv.

The parsers were self-tested on synthetic CPHD files built from a real
header with a synthetic circular-orbit PVP block. A bad file with
TxPos == RcvPos was rejected, and a one-bit tamper of a sample made verify
fail. Range resume was tested on a live head.

## Risks

- Breadth: smooth float64 trajectories could sit close to other smooth f64
  families. The nearest candidates are downstream `nasa_de440s_spk_coeff_f64`
  (Chebyshev coefficients, a different representation) and comma2k19 ECEF
  poses. Velocity is the more distinct series. This has not been measured
  before the build.
- Download-to-kept ratio: about 34% of the fetched bytes are kept (12 of 35
  PVP words). No leaner access exists, because PVP records are interleaved.
