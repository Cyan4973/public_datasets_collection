# Dublin City 2015 RIEGL full-waveform lidar return waveforms uint8 development

## Outcome

Accepted `nyu_dublin2015_riegl_fwf_lidar_waveform_u8`. It holds digitized received-echo waveforms from the low-power receiver channel of a RIEGL LMS-Q680i airborne full-waveform laser scanner (TopEye system S/N 443). The scanner flew at about 300 m over central Dublin on 26 March 2015. Waveforms come from the publisher's LAS 1.3 + WDP export (RiPROCESS 1.6.5).

The corpus already holds many per-point lidar attributes (classification, return number, scan angle, intensity, XYZ, GPS time) and a 32-bit atmospheric ceilometer backscatter family. No digitized topographic laser-echo waveform existed at any width, locally or downstream. zlsim measured the family as OK (novel): nearest downstream `bbbc007_microscopy_plane_u8` at distance 0.0553, compression loss 0.0665.

## Source and rights

- Source: NYU UltraViolet (InvenioRDM) record `aqjnq-6c976`, "Aerial Laser and Photogrammetry Survey of Dublin City, 2015", DOI 10.17609/n8mq0n, revision 4 (updated 2026-10-20). Creators: Laefer, Abuwarda, Vo, Truong-Hong, Gharibi (NYU CUSP).
- License: CC BY 4.0. The record `rights` is `[cc-by-4.0]`, and the description says "These data were released with an Attribution 4.0 International (CC BY 4.0) license." Record and file access are public with no embargo.
- `download.sh` rechecks the rights id and public access on every run. It also requires all 29 source zips to match the pinned size and md5 from the file listing.
- Transfer: 86 raw-deflate member streams (43 `.wdp` + the 43 matching `.las`), range-fetched at pinned ZIP64 data offsets. That is 310,358,726 bytes (149,663,047 WDP + 160,695,679 LAS) out of a 1.86 TB record.

## Shape and conversion

The natural record is one LAS 1.3 external waveform-data-packet file, `*_las/T_x_y/F_<flightline>_T_x_y.wdp`. It holds every waveform packet of one flight line clipped to one 500 × 500 m tile, exactly as the publisher distributes it. WDP files are never merged. The per-flight-line zips, which repeat the same pulses, are not used. This follows the Cassini RPWS WBR precedent (one sample per published product holding many short captures) and the LAS-tile precedents for per-point records.

Per sample:

1. Inflate both members (raw deflate) and check the pinned sizes and CRC32.
2. Parse the LAS 1.3 header (PDRF 4, 57-byte records, external WDP flag) and the WPD VLRs. Every descriptor in use must be 16 bits/sample, uncompressed, 1000 ps, gain 1, offset 0, and every packet size must equal 2 × nsamp.
3. Require the distinct packets referenced by the points to tile the WDP exactly from byte 60 (after the LASF_Spec/65535 EVLR header) to EOF: no gap, no overlap, no unreferenced byte.
4. Read the payload as little-endian uint16, fail on any value above 255, and write one uint8 per value in file order.

Points carrying exactly (descriptor 0, offset 0, size 0) use the LAS 1.3 "no waveform" marker. There are 7 such points among 5,097,105. They reference no bytes, are skipped by both scripts, and are counted in the index.

Width: the instrument digitizes at 8 bits. The PulseWaves export of the same pulses declares 8 bits per sample, and the builder's probe matched LAS packets byte for byte to its low-power segments. Across all 273M values every high byte of the 16-bit words is zero. The value 255 occurs as rare saturation.

## Accepted output

- Primary series: `riegl_q680i_lowpower_return_waveform_u8` (uint8, native_numeric)
- Samples: 43 WDP files covering 24 of 41 flight lines and 29 of 39 tiles. Selection rule: every per-tile WDP of 4,000,000–24,000,000 bytes uncompressed, out of 453 WDP members (153 GB as u16).
- Primary values and bytes: 273,087,540
- Minimum sample: 2,131,020 values
- Median sample: 6,590,280 values
- Maximum sample: 11,983,860 values
- Waveform packets: 4,397,019 (4,243,662 × 60, 152,274 × 120, 1,083 × 180 samples)
- LAS points: 5,097,105, of which 7 carry no waveform
- Value distribution: 3 (20.9%), 2 (18.3%), 4 (15.5%). 59% of values are ≤4 and 8.1% are ≥50. Per-file mode share is 0.116–0.288.
- Aggregate SHA-256 of the samples concatenated in path order: `ff9b9dd8507b12f9bfd35c23944237a27fe5ce44ff0cc2ce968d51ed77453848`

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: `verify ok: 43 samples, 273087540 uint8 values`, an independent re-derivation compared byte for byte. `build.sh` reads only local members. The driver log shows download 86/86 and build 43 samples.
- Bytes: I decoded packets from three files. They show textbook laser echoes: baseline 2–3, a Gaussian peak at samples 13–22 (about 5 ns FWHM), an after-pulse bump about 10 ns later, and multi-echo 120-sample segments. In all 43 files, per-packet statistics give baseline median 2, first-peak position 17–18, no echo-less packets, and saturated peaks in at most 0.045% of packets. Every packet in the checked files has distinct content.
- Homogeneity: one instrument, one day, one export, one descriptor parameter set and one channel. The builder's PulseWaves matching covered two files; the identical baseline, trigger alignment and after-pulse shape corroborate it in all 43.
- Rights: I read record.json myself (`rights=[cc-by-4.0]`, public files, CC BY 4.0 statement in the description). No credentials in any script and no personal data emitted.
- Novelty: `novelty.py` found no URL match. The type, instrument and archive queries each returned 0. Labelled `new_quantity`: lidar per-point attributes and a 32-bit ceilometer backscatter family exist, but no full-waveform echo material does.
- Caveats: one campaign and one flight day. Scene diversity comes from 29 urban tiles and 24 flight lines. The size-window selection favours partial tile crossings, but it is deterministic and keeps whole natural files.
