# EX1706 Okeanos Explorer EM302 'N' beam pointing angle int16 development

## Outcome

Accepted `ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16`. It is one primary series of native int16 Kongsberg EM302 per-beam pointing angles, decoded from the raw range-and-angle 78 datagram `'N'` (0x4E) of NOAA Ship Okeanos Explorer cruise EX1706 (Hawaii / Johnston Atoll, 2017-07-08 to 2017-08-02).

This is a new quantity in a known modality (multibeam raw datagrams). The corpus holds EM300 `'D'` depth and across-track distance, EM122 XYZ88 quality factor, EM304/EM2040 kmall soundings and seabed image, and EM302 water-column amplitudes. EM302 beam pointing angles appear only as an auxiliary layout series in `noaa_wcsd_em302_water_column_i8`, which comes from a different cruise (EX1711), datagram (`'k'`) and file set and does not count toward acceptance. No recipe or downstream family uses the angles as a compression target.

## Source and rights

- Source: NOAA NCEI multibeam archive, `https://data.ngdc.noaa.gov/platforms/ocean/ships/okeanos_explorer/EX1706/multibeam/data/version1/MB/em302/`. The cruise has 568 `.all.mb58.gz` files (gzip of the unmodified Kongsberg `.all` stream).
- Selection: 505 files have a 432-beam `.inf` and at least 100 records. The recipe takes indices `round(i*504/59)`, i = 0..59, in chronological order. Excluded: `0026` (288-beam single swath), `0423` (0 records) and 61 fragments with fewer than 100 pings.
- Download: 2,578,418,039 bytes. Exact sizes are pinned in `scripts/pins.tsv`, the `.inf` companions are MD5-pinned, and the gzip CRC and ISIZE plus a strict datagram scan are checked on download, build and verify.
- Rights: a US Government work, collected by NOAA OER aboard NOAA Ship R337. The NCEI ISO record `gov.noaa.ngdc.mgg.multibeam:EX1706_Multibeam` states only liability, not-for-navigation and raw-data disclaimers plus a "Cite as" request, with no reuse or redistribution restriction. The NODD terms for the DCDB mirror read "open to the public and can be used as desired". This is the same basis as `ncei_tn188_em300_d_datagram_depth_soundings_u16` and `ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8`. Cite NOAA OER (2017).

## Shape and conversion

- Natural record: one raw survey-line file. A sample holds every receive beam (Nrx = 432) of every `'N'` ping in datagram order, ping-major. A single ping (432 values) is below the median floor, so the file is the natural archive unit; there is no concatenation across files.
- Decode, pure stdlib: streaming `zlib.decompressobj(31)` (multi-member aware). The datagram walk is strict: length bounds, STX, ETX, byte-sum checksum and model 302 are fatal on every datagram, with no resync. For `'N'` the length must equal 36 + 24·Ntx + 16·Nrx and Nrx must be 432. The int16 at offset 0 of each 16-byte receive entry is copied unchanged as little-endian.
- Nothing is filtered. Beams without a valid detection still carry their steering angle.
- Runtime modes within the series (from the `'R'` mode byte): very deep FM 8,619 pings, deep mixed dual 8,157, extra deep FM 5,829, medium CW dual 5,336, other 535. Ntx is 4, 6 or 8. Beam spacing is 3 (high-density equidistant) for every ping. Unit, lattice and process are the same throughout; swath width and step pattern vary with mode and depth.

## Accepted output

- Primary samples: 60
- Pings: 28,476 (102 to 2,780 per file; ping count equals the `.inf` record count for all 60)
- Primary values: 12,301,632
- Primary bytes: 24,603,264
- Minimum / median / maximum sample: 44,064 / 156,168 / 1,200,960 values
- Value range: -7,911 .. 7,724 (-79.1 .. +77.2 deg); 15,494 distinct values; top value 0.01 % overall, at most 0.046 % per sample
- Truncated tails: 0; time reversals: 0; direction-reversed pings: 0
- Aggregate SHA-256 of the samples in index order: `b92b210275815f010f7bc2e9362433e65ae9092dee4a1c81e129430305ea469a`
- Strict v2: STRONG. Nearest is `physionet_bidmc_ppg_resp_i16:bidmc_pleth_adc_i16` (fdist 0.84, d_bf 0.35, c_top3 0.53). Best depth-3 ratio is 6.44 (top op `delta_int`) and the production gap is -0.76 %. No redundant series, sibling-clone, fill or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- I ran `bash staging/<id>/verify.sh` myself. Exit 0, with the independent byte-exact re-decode of all 60 files. build.sh reads only the local downloads and pinned `.inf` files.
- Bytes, using struct on 8 samples across the cruise: monotone + to − ramps per ping, no repeated pings (one identical consecutive pair out of 668 in one file), the swath centre moving by -6..+9 deg with roll, widths of 52-148 deg, and 22-154 distinct inter-beam steps per file. Both int16 bytes are used.
- Field alignment, from my own partial decode of the local file 0286: `'N'` TWTT at nadir is 6.93 s and at the outer beams 8.6-8.7 s for z of about 5,226 m at 1,540 m/s, and tx-sector indices run 0..5 for Ntx = 6. XYZ88 across-track y of the same ping is -3,901 m at beam 0 and +4,132 m at beam 431, which confirms positive-to-port and that the extracted field is the pointing angle. Ping-to-ping changes in the outer angle follow the outer y (roll).
- Rights: I fetched the NCEI ISO XML and the NODD registry page myself; the quotes match the manifest. No credentials appear in any script.
- Novelty: `novelty.py --terms` found only the EX1711 water-column recipe, where the angles are auxiliary. `--type/--instrument/--archive` returned 0 each. `--url` crashes on a malformed URL elsewhere in the corpus (a known tool issue), so I searched by host and term instead.
- On the "geometry metadata" objection: the angle is the continuous physical angle half of the sonar's raw (TWTT, angle) observation and carries measured roll stabilisation and depth-adaptive swath control. It is not a flag, ID, count or calendar field. The accepted HLS VAA and MODIS RAA view-angle primaries are the direct precedent.
- Volume: about 1 % of the download is kept, but whole gzip streams cannot be range-read and the `.fbt` products lack raw angles, so no leaner source exists. 60 samples is in the 50+ band. A future expansion toward the 5 GB cap (about 110 files) would roughly double the output, but acceptance does not need it.
