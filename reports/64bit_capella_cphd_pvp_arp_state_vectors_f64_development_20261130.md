# Capella CPHD PVP antenna phase-centre state vectors float64 development

## Outcome

Accepted `capella_cphd_pvp_arp_state_vectors_f64`. It is the first Capella Space Open Data family in the corpus and the first CPHD (phase-history product) family. It emits the per-pulse antenna phase-centre (APC) position and velocity vectors that every CPHD file carries in its per-vector-parameter (PVP) block, and it never fetches the multi-GB phase-history signal block.

This is not the same material as `umbra_spotlight_sicd_complex_slc_f32`, which holds image-domain complex pixels from a different archive at a different width. It is also distinct from `comma2k19_global_pose_ecef_positions_f64`, which holds ground-vehicle ECEF poses. Here the content is LEO orbit-solution state vectors evaluated at a ~10 kHz radar pulse rate. They are irregularly sampled, because the PRF steps and pulses are dropped.

## Source and rights

- Source: Capella Space Open Data, AWS bucket `capella-open-data` (us-west-2, anonymous, not requester-pays), discovered through Capella's STAC CPHD collection (1,175 items).
- Objects: 30 `.cphd` files of 20–25 GB each, pinned in `sources.tsv` by name, S3 ETag, Last-Modified, object size, head sha256 and PVP-block sha256.
- Fetched: 2,070,835,896 bytes of HTTP range requests, i.e. bytes 0..PVP end of each object (KVL header, XML, PVP block).
- License: CC BY 4.0. The AWS Open Data registry entry `capella_opendata.yaml` declares `License: [CC BY 4.0]` for resource `arn:aws:s3:::capella-open-data/data/`, `RequesterPays: False`. The STAC CPHD collection has `rel=license` → `https://creativecommons.org/licenses/by/4.0/`, titled "CC BY 4.0", with Capella Space as licensor. That collection's generic `license: proprietary` field is disclosed in the manifest. The CPHD headers read `CLASSIFICATION := UNCLASSIFIED`, `RELEASE_INFO := UNRESTRICTED`.

## Shape and conversion

The natural record is one spotlight collect, i.e. one `.cphd` file, with one 280-byte big-endian PVP record per pulse. Each collect gives one sample per series:

- `capella_cphd_arp_pos_ecef_f64`: per pulse `[TxX, TxY, TxZ, RcvX, RcvY, RcvZ]`, WGS-84 ECEF metres.
- `capella_cphd_arp_vel_ecef_f64`: per pulse `[TxVX, TxVY, TxVZ, RcvVX, RcvVY, RcvVZ]`, m/s.

The words are located by the offsets each file's XML declares (TxPos@1, TxVel@4, RcvPos@8, RcvVel@11, all `X=F8;Y=F8;Z=F8;`), byte-swapped from big-endian to little-endian, and kept in pulse order with no arithmetic. TxTime/RcvTime (ramps), SRPPos and the other scalar PVP words (AmpSF, aFDOP, aFRR, FX, TOA*, TD*, SC*, SIGNAL, RefTime) are not emitted.

Selection is deterministic and uses metadata only:

1. Take the 155 STAC items named SP/HH 2021–2023.
2. Probe a 32 KiB head of each and apply the regime filter: CPHD/1.0.1 from the header string, MONOSTATIC, SPOTLIGHT/SP, HH, CI4/FX, X-band, processor 2.49.0, one channel, one 280-byte PVP layout. 120 files qualify. The 35 exclusions are listed in `discovery_probes.tsv`: 14 CPHD/1.1.0, 10 processor 2.52/2.53, 9 with 256/272-byte PVP records, 2 untagged.
3. Order each (year, satellite) group by sha256(name) and take one file per group per round until 30 files or 800 MB of primary output.

## Accepted output

- Collects: 30, from satellites C02, C03, C05, C06, C08, C09 and C10, in 13 (year, satellite) groups, dated 2021-03-25 to 2023-09-11.
- Pulses: 7,394,517, between 144,181 and 294,327 per collect.
- Primary series: 2, each with 30 samples.
- Values per series: 44,367,102. Bytes per series: 354,936,816.
- Primary total: 88,734,204 values, 709,873,632 bytes.
- Sample size: minimum 865,086 values, median 1,502,682 values, maximum 1,765,962 values.
- Download: 2,070,835,896 bytes, of which about 34% is kept (12 of 35 PVP words).

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/capella_cphd_pvp_arp_state_vectors_f64` gives PASS with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` myself and got VERIFY OK. It independently re-decodes all 30 PVP blocks with `struct.unpack_from` and compares the sha256 of all 60 samples. It also checks index fields, min/max, the norm windows, distinctness, Tx≠Rcv and the manifest totals.
- **Local-only build:** build.sh, recipe.py, cphd.py and verify.py contain no network calls. Local download bytes equal the manifest's size_bytes plus the 10 KB observed-sha log.
- **Bytes**, inspected with stdlib `array`/`struct` on 4 position and 4 velocity samples plus 5 more position samples, and the raw PVP of 2 collects:
  - Every component is 100% distinct, and mantissa trailing-zero counts are geometric (full 52-bit precision, no widening).
  - |pos| is 6.736–6.956e6 m and |vel| is 7,210–7,770 m/s.
  - RcvPos−TxPos is 19.7–33.7 m, consistent with RcvTime−TxTime of 4.11–4.68 ms.
  - Each position step equals the average velocity times dt to an RMS of 1e-8 to 3e-8 m, so the record is internally consistent.
  - Pulse spacing steps through about 24 PRF values per collect (96.7–97.6 µs) and has dropped-pulse gaps of up to 4× nominal. The median |second difference| is 2.7–7.6e-8 m, and 0.04–0.37% of pulses carry steps of up to 11.9 m.
  - The 30 starting states are distinct, the 60 sample hashes are unique, and nothing is a fill value.
- **Rights:** I opened `capella_opendata.yaml` and the STAC `collection.json` myself; both are quoted above. The license covers the `data/` prefix that holds these objects. No credentials appear in any script.
- **Novelty:** `novelty.py --url capella-open-data`, `--url registry.opendata.aws/capella_opendata` and terms (capella, cphd, pvp, antenna phase) matched only the candidate. The type, instrument and archive queries returned 0. Related 64-bit families are comma2k19 ECEF poses, MRO CK attitude, DE440s SPK coefficients and JANUS i64 phase space. I label it `new_source` because `trajectory_positions` already exists. The driver's zlsim result is OK: nearest is `naif_mro_sc_bus_attitude_ck_f64:mro_sc_bus_angular_rate_f64`, at distance 0.062 (pos) and 0.093 (vel).
- **Documentation notes (non-blocking):**
  - The README and manifest list TOAE1 among the words that are constant within a collect, but it varies (324 and 1257 distinct values in 2000-pulse probes). It is not emitted either way.
  - "Second difference about 1e-8 m" holds for typical pulses only. The PRF-step and dropped-pulse discontinuities above are native and not disclosed.
  - The builder summary's "about 6 m" Tx/Rcv offset is wrong (measured 20–34 m), but that figure is not in the README or manifest.
