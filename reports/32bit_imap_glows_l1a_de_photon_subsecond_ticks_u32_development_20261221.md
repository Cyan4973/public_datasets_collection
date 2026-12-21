# IMAP GLOWS L1A direct-event photon sub-second ticks uint32 development

## Outcome

Accepted `imap_glows_l1a_de_photon_subsecond_ticks_u32`.

- **What it is:** per-photon sub-second arrival clock readings from GLOWS, the spinning Lyman-alpha (121.6 nm) channeltron photometer on NASA's IMAP.
- **Source product:** the Level-1A direct-event product `imap_glows_l1a_de` of the IMAP Science Data Center.
- **First GLOWS family:** the two existing IMAP recipes (`imap_codice_hi_direct_event_ssd_energy_u16`, `imap_idex_l1a_tof_high_waveform_u16`) are 16-bit and hold different instruments and quantities.
- **Novelty:** within `photon_event_times`, the only 32-bit family is HST COS float32 seconds. This one holds integer 2 MHz ticks that reset every second, so it is new content in a known modality.
- **Strict v2:** STRONG.

## Source and rights

- **Query API:** `https://api.imap-mission.com/query?instrument=glows&data_level=l1a&descriptor=de`.
  - On 2026-12-21 it listed 504 released files: 199 pointings, repointing 127..326, minor versions v001.0002..0010.
  - Every pointing still lists its older minor versions.
- **Download:** `https://api.imap-mission.com/download/<path>` redirects with a 302 to a presigned public S3 object. Access is anonymous.
- **Selection:**
  - the highest v001 minor version per pointing;
  - every 9th pointing, starting at index 4, giving 22 files dated 2026-01-19..2026-07-26;
  - 626,450,890 bytes in total.
- **Pinning:** `sources.tsv` (SHA-256 `257207f7…`) pins size, S3 MD5 ETag and Last-Modified for each file. `download.sh` also requires `released: true` in the live listing and runs a structural CDF check.
- **License:** CC0-1.0 under the NASA Science Data license page: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission … are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  - IMAP is a NASA Solar Terrestrial Probes mission (in-file `Project`).
  - The in-file `Rules_of_use` and `Acknowledgement` texts are attribution requests, not restrictive notices. Both are pinned exactly.
  - The SPASE record of an IMAP MAG product lists CC0-1.0 as supporting evidence.
  - This is the same basis as the accepted IMAP CoDICE and IDEX recipes. There is no product DOI yet.

## Shape and conversion

**Natural record.** One natural record is one pointing's L1A DE CDF. Each CDF record is one GLOWS PPS interval holding `direct_events [W, 4]` as CDF_DOUBLE. The four components are seconds, subseconds, impulse length and multi_event.

**Emitted series.** The primary series is component 1 (`subseconds`), taken for every event of every kept record in stored order:
- each value is checked to be an integer in [0, 2,000,000) (fatal otherwise);
- values are written as little-endian uint32;
- nothing is sorted, deduplicated or remapped.

**Padding and fill.** The trailing all-zero padding rows are stripped. The declared FILLVAL 4294967295.0 never occurs.

**Record drops.** A whole record is dropped if:
- it is empty;
- a test or error flag is set (`hv_test_in_progress`, `pulse_test_in_progress`, `memory_error_detected`), or `glows_time_on_pps_valid` is not 1;
- fill appears among the events;
- any event's seconds is outside {P, P+1};
- the events are unsorted.

The seconds-window rule catches records whose tail carries corrupted seconds values (e.g. 956334164 or 33587460 instead of about 506 million).

**Pointing policy.** A pointing yields a sample only if at least 90% of its records are kept and at least 100,000 events remain.

**Value structure.** Within a record the ticks rise in arrival order with roughly exponential gaps, reset once at the GLOWS second rollover, and continue into the next record. The result is a continuous sawtooth with about one reset per record.

**Width.** The values need 21 bits, so the top byte is always 0. About 97% of values exceed 65,535, and uint32 is the smallest standard container.

## Accepted output

| | |
|---|---|
| Pinned pointings | 22 |
| Samples | 21 (pointing 303 dropped: 1,358/1,524 records kept = 89.1%, after 165 test-flag drops and 1 seconds-window drop) |
| Primary values | 157,840,323 |
| Primary bytes | 631,361,292 |
| Median sample | 6,256,669 values |
| Smallest sample | 3,141,023 values (pointing 131, 12,564,092 bytes) |
| Largest sample | 39,140,899 values (pointing 140, 156,563,596 bytes) |
| Other 19 samples | 3.77M (pointing 213) and 5.73M–6.30M values |
| Record drops | 0–4 seconds-window drops per pointing; pointing 213 additionally loses 157 test-flagged records of 1,701 and keeps 90.6% |
| Distinct values per sample | 1.59M–2.00M |

The build and an independent byte-for-byte verify both completed against the pinned files.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings. `verify.sh` was re-run by the judge: EXIT=0, all 21 samples byte-equal, and pointing 303's drop matches the build.
- **Bytes:** four samples (131, 140, 213, 321) were inspected with `array`/`struct`.
  - Range is 0..1,999,999, top byte 0, bits 16–23 at most 30.
  - Positive-delta bit lengths peak at 9–11, mean gap 759–887 ticks.
  - There are no repeated ticks, occupancy is uniform over the decades of the second, and resets go from about 1,999,xxx to small values.
  - Together these are consistent with Poisson photon timing, not a proxy or a fill.
- **CDF structure:**
  - There are no duplicated record contents, and `glows_sclk_last_pps` strictly increases (checked on 131, 140, 222 and 312).
  - All 22 files carry ground software `1.0.38.post7.dev0+fc4e121` and generation date 20261015.
  - The pointing time windows do not overlap, and the 21 sample SHA-256s are distinct.
  - `scripts/cdf3.py` matches the accepted CoDICE copy apart from its docstring.
- **Listing:** the saved `query.json` confirms that all 22 pinned files are the highest version and `released: true`.
- **Rights:** the judge read the saved license page and the SPASE page. No credentials appear in any script.
- **Novelty:**
  - The terms-only `novelty.py` check finds no GLOWS family locally, in the registry or downstream.
  - `novelty.py --url` crashes on a malformed corpus URL (a tool bug), so the host was grepped manually: `imap-mission.com` appears only in the two 16-bit IMAP recipes.
  - The driver's Strict v2 result is STRONG: nearest nd:h1_nevent (fdist 0.54), then the timsTOF TOF index u32 (fdist 0.548, d_bf 0.13). No redundant, sibling, fill or interleave flags.
- **Description corrections** (these do not affect the data):
  - The manifest and README say each record starts at a PPS tick of about 124,600. In fact `glows_ssclk_last_pps` drifts across the whole second, roughly 67k to 1.93M depending on pointing and record.
  - Pointing 140 is called "full-day continuous". It is 11,540 consecutive GLOWS seconds (about 3.2 h of photons) whose telemetry packets (`epoch`) span 24 h. The other pointings likewise hold about 2,500 photon-seconds spread over about 16 h of packet time.
