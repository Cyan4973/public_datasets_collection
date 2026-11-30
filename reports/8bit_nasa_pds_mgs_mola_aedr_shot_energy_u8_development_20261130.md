# MGS MOLA AEDR per-shot received pulse energy uint8: development report

## Outcome

Accepted `nasa_pds_mgs_mola_aedr_shot_energy_u8`. The recipe emits the native 8-bit
`FIRST_CH_RCVD_PULSE_ENRGY` code that the Mars Orbiter Laser Altimeter records for
every 10 Hz laser shot. The values are decoded from Level-0 AEDR science packets
of the 1999-2001 mapping phase.

This family is distinct from the accepted `nasa_pds_mola_megdr_i16`. That recipe
holds gridded median topography from the same instrument; this one holds the raw
per-shot strength of the surface return. The 8-bit `laser_range` families already
in the corpus (Boreas Velodyne, DC lidar and others) are terrestrial scanning-lidar
intensity and class codes. This is the first orbital laser-altimeter echo-energy
stream at any width.

## Source and rights

- Source: NASA PDS Geosciences Node, `MGS-M-MOLA-1-AEDR-L0-V1.0`, volume `MGSL_1XXX`
  (`https://pds-geosciences.wustl.edu/mgs/mgs-m-mola-1-aedr-l0-v1/mgsl_1xxx/`).
- Downloaded: 115 whole-UTC-day `.B` products, 832,788,720 bytes, plus
  `index/aedindex.tab` (2,766 rows) and the volume md5 list `mgsl_1xxx_201102.md5`.
- Pinning: every file's name, UTC day, size and md5 is pinned in `selection.tsv`.
  Each md5 is cross-checked against the volume md5 list, and sha256 is recorded in
  `download_inventory.json`.
- Rights: NASA SMD scientific data produced by the GSFC MOLA team, a US Government
  work. The SMD information policy states that "information produced from
  SMD-funded scientific research activities be made publicly available". This is
  the same basis as the accepted `nasa_pds_mola_megdr_i16`,
  `nasa_pds_sharad_edr_raw_echo_i8` and `nasa_pds_viking2_seis_event_envelope_u8`.
- Content: no personal data and no credentials.

## Shape and conversion

**Natural record.** One natural record is one AEDR UTC-day product. Each product
holds fixed 1230-byte records: 150-byte CHDO, CCSDS header, then 7 frames of
134 bytes starting at byte 293. Each frame opens with 20 four-byte COUNTS
records:

- range: u16, MSB first
- energy: u8
- channel/pulse width: u8

**Conversion.** For each kept packet and frame f, the recipe copies the 20 bytes
at `292 + 134·f + 2 + 4·s` unchanged, in stored order. That gives 140 shots per
packet.

**Packet rule.** A packet is kept when all of these hold:

- PACKET_TYPE = 0
- APID low byte = 0x23
- CCSDS length = 1073
- all 140 transmitter-power bytes are in [40, 220]
- COARSE_TIME is strictly increasing

Any other packet is dropped whole, with no padding.

**Day rule.** A day is kept when:

- 255 is at most 50% of its kept shots
- 0 is at most 20%
- it has at least 3000 kept packets

**Shot order.** The labels mark only the transmitter-power bytes as swapped
pairs. The COUNTS container is plain `REPETITIONS = 20`. The mean |range step|
within stored pairs equals the step across pairs, so stored order is time order.
Build and verify both assert the ratio is in [0.85, 1.20].

**Excluded content.** Transmitter power, background counts and the packed
channel/pulse-width byte are not emitted.

## Accepted output

- Selected and downloaded days: 115 (all that passed the `discover.sh` range probe)
- Days kept by the day rule: 78
- Days rejected: 37, all for 255 share above 50%; full-day shares were 0.50-0.77
- Primary samples: 78
- Primary values and bytes: 64,306,200
- Sample size: minimum 607,180, median 836,150, maximum 863,800 values
- Per-day 255 share: 0.181-0.497, about 35.1% overall
- Per-day 0 share: 0.0003-0.12, about 1.9% overall
- Kept packets: 459,330 of 459,596 science records in kept days; 266 dropped as
  laser-power implausible
- Coverage windows:
  - 1999-278 to 1999-342: 37 days
  - 2000-086 to 2000-147: 19 days
  - 2001-132 to 2001-176: 22 days

The rest of the mapping mission is mostly more than 50% saturated, and both the
README and the manifest say so.

**Known issues.**
- About 270 MB of the download belongs to rejected days. They are kept in
  `selection.tsv` so the rule stays visible.
- The README states the downloaded selection runs from "1999-06"; the first
  selected day is actually 1999-220 (August). This is a cosmetic error only.

## Judge checks

- **Gate.** `gate.py staging/nasa_pds_mgs_mola_aedr_shot_energy_u8` passed with no
  warnings.
- **Verify.** I ran `verify.sh` myself: `verify ok samples=78 total_bytes=64306200
  kept_days=78/115`. `build.sh` reads only `.data` downloads and `selection.tsv`.
- **Layout.** I fetched `molascct.fmt`, `molascfr.fmt`, `molasci.fmt` and the AEDR
  SIS. Energy is at COUNTS byte 3 (SIS table offset 294), FRAME_STRUCTURE starts
  at byte 293, and the COUNTS container carries no swap annotation.
- **Field identity.** I decoded raw packets of AA12570F and AA20119F myself:
  - Byte +3 behaves like CHANNEL_NUMBER_PULSE_WIDTH: top 2 bits mostly channel 1-2,
    pulse width mostly 11-23.
  - So byte +2 is energy, not a swapped neighbour.
  - Median pulse width rises steadily with energy, from 9-12 at low energy to
    18-20 at 255.
  - Shots with range 0 are almost all (energy 0, cp 0), i.e. no trigger.
  - Code 255 comes with a valid range, so it is a saturated return, not fill.
- **Order.** Range-step ratio within/across stored pairs is 0.997-1.000 on three
  days, and the energy |diff| ratio is similar. Coarse time steps by 14 s per
  140-shot packet.
- **Distribution.** I read the bytes of several samples:
  - The 1-254 body is smooth, with each 16-code bin at 3-5%.
  - Mean |lag-1 diff| in the body is 14-15, so the series has temporal structure.
  - 255 runs average 14-21 shots with a maximum of about 500; only about 8% of
    255s sit in runs of 140 or more.
  - All 78 sample hashes are distinct.
- **Novelty.** `novelty.py --url/--terms`, `--type/--instrument/--archive` and
  `--vocabulary` show no laser-altimeter shot-energy family locally or
  downstream. The MOLA match is MEGDR topography i16 only. zlsim verdict is OK,
  with the nearest family `blender_open_movies_yuv420_u8` luma at 0.0823.
- **Rights.** I opened the NASA SMD information policy page and confirmed the
  quoted sentence. The PDS precedent matches.
