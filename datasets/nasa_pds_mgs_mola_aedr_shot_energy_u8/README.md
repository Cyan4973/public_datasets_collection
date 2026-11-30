# MGS MOLA AEDR per-shot received pulse energy (uint8)

The Mars Orbiter Laser Altimeter (MOLA) on Mars Global Surveyor fired 10 laser
shots per second. For each shot, its Level-0 telemetry carries a native 1-byte
`FIRST_CH_RCVD_PULSE_ENRGY`: "the level of return, reflected energy as received
by the first channel and matched filter to trigger". This recipe decodes that
field from the PDS AEDR archive (`MGS-M-MOLA-1-AEDR-L0-V1.0`, volume
`MGSL_1XXX`). It emits one uint8 sample per UTC-day product of the 1999-2001
mapping phase: the day's full per-shot energy sequence, in time order.

- Source: https://pds-geosciences.wustl.edu/mgs/mgs-m-mola-1-aedr-l0-v1/mgsl_1xxx/
- Rights: NASA SMD public scientific data, a US Government work by NASA GSFC.
  This is the same basis as the accepted `nasa_pds_mola_megdr_i16`.
- Novelty: a new quantity. Orbital laser-altimeter echo-energy codes. The
  existing MOLA family is gridded topography (MEGDR i16). The 8-bit lidar
  families hold aerial or scanning intensity and class codes.

## Format facts established while authoring

- **File layout.** Each `.B` file starts with an SFDU wrapper and an attached
  PDS3 label (`LABEL_RECORDS = 4`, `RECORD_BYTES = 1230`). After that come
  fixed 1230-byte packet records:
  - a 150-byte CHDO
  - the CCSDS header (APID low byte `0x23`, length `1073`)
  - `COARSE_TIME` at byte 157 and `PACKET_TYPE` at byte 162 (0 = science)
  - 7 frames of 134 bytes from byte 293
  - each frame opens with 20 four-byte COUNTS records: range u16 MSB,
    energy u8, channel/pulse-width u8
- **Shot order.** Only the `SHOT_n_LASER_TRANSMITTER_POWR` bytes are labelled
  in swapped pairs (2,1,4,3,…). The COUNTS container is declared as plain
  `REPETITIONS = 20`. On real packets, the mean |range step| within stored
  pairs equals the step across pairs (ratio 0.99–1.02 on four days). Swapping
  the pairs artificially gives a ratio of 2.3–2.4. So the energy records are
  already in time order, and the recipe does **not** swap them. Both build and
  verify assert a ratio in [0.85, 1.20] for every day.
- **Meaning of 255.** The SIS gives the range 0:255 and no fill value. On real
  packets, 255 always comes with a valid nonzero range, usually a channel-1
  trigger, and wider pulse widths (pw ≈ 15–26, up to 63 in 1999). Its share
  also tracks transmitter power, which fell from about 160 (1999) to about 70
  (2001) as the laser aged. 255 is therefore a saturated (clipped) strong
  return, not fill. True no-trigger shots look like energy 0, range 0, pulse
  width 0. Both codes are native, so they stay in sequence.
- **Saturation varies by day.** The 255 share swings from about 15% to 98%
  between days throughout the mission, not just early on. Days like aa10061
  (97%) are excluded by rule, as described below.
- **Alignment and validity.** Every listed mapping file satisfies
  size % 1230 == 0. Transmitter-power bytes sit in a narrow band within a day,
  but that band drifts from about 155–169 down to about 55–80 over the
  mission. The packet check is therefore 40 ≤ power ≤ 220 for all 140 shots,
  not a fixed 150–175 window. All-zero fill packets fail this check.

## Selection (`discover.sh` → `selection.tsv`)

`discover.sh` works in four steps:

1. It reads `index/aedindex.tab`, the volume md5 list, and the AA10XXX–AA20XXX
   directory listings.
2. It keeps candidates that are MAPPING-phase, whole-UTC-day products from
   1999-03 to 2001-06-29 (2001-180), at least 5,000,000 bytes: 742 files.
3. It range-probes 4 × 10 packets per file, about 49 KB each.
4. It keeps files whose probe shows 255 ≤ 40%, 0 ≤ 10% and ≥ 36 valid
   packets. The margin is stricter than the build rule.

134 files pass the 255 condition alone, and 115 pass all three. That is
under the target of 120, so all 115 are taken. They cover 1999-06 to 2001-06 (49 days in 1999, 34 in 2000,
32 in 2001), for 832,788,720 bytes. Each file's name, day, size and md5 is
pinned.

## Build rules (shared by build and verify)

- **Packet kept** when `PACKET_TYPE` = 0, APID byte = 0x23, length = 1073, all
  140 transmitter-power bytes are in [40, 220], and `COARSE_TIME` is strictly
  increasing. Otherwise the whole packet is skipped. Samples are not padded.
- **Day kept** when 255 ≤ 50% of kept shots, 0 ≤ 20%, and kept packets ≥ 3000.
  Rejected days are listed in `filtered/<id>/build_stats.json`.
- **Output**: `samples/<id>/mola_aedr_first_channel_energy_u8/<file>_<day>.u8`,
  about 0.8–0.86 M values per day. The index records `share_255` and
  `share_0` for each sample.

`verify.sh` re-decodes every selected file with a separate parser. It checks:

- that the same days are kept;
- that sample bytes match byte for byte;
- the index fields and sha256;
- at least 64 distinct values per sample;
- that the measured-energy body (codes 1–254) is at least 45% of shots and no
  single body value exceeds 10% of it;
- the shot-order ratio;
- the manifest totals.

## Realized scope

The build keeps **78 of 115** downloaded days: 64,306,200 uint8 values
(64,306,200 bytes). The median is 836,150 values per day, and samples range
from 0.61 M to 0.86 M.

All 37 rejections are for 255 > 50%. No day failed on 0 share, packet count or
shot order. The 40-packet probe underestimated saturation: on 37 days the
full-day share was 0.52–0.80 even though the probe estimate was ≤ 40%. The
37 rejected files, about 270 MB, are downloaded but not used. They stay in
`selection.tsv` so the day rule remains a visible, reproducible filter.

Kept days, for each sample:
- 255 share: 0.18–0.50, median 0.35;
- 0 share: 0.0003–0.12;
- shot-order ratio: 0.98–1.03.

Kept days fall in three windows:
- 1999-278 to 1999-342: 37 days;
- 2000-086 to 2000-147: 19 days;
- 2001-132 to 2001-176: 22 days.

The other months of 1999–2001 are mostly saturated (> 50% of shots at 255) and
are therefore not represented. Saturation tracks season and target, so the
corpus does not evenly cover the whole mapping mission.

## Run

```bash
bash staging/nasa_pds_mgs_mola_aedr_shot_energy_u8/download.sh   # ~833 MB, resumable
bash staging/nasa_pds_mgs_mola_aedr_shot_energy_u8/build.sh
bash staging/nasa_pds_mgs_mola_aedr_shot_energy_u8/verify.sh
```

## Caveats

- 255 (saturation) remains a large mode, up to 50% of a day by rule. Within a
  single gate window, for example over polar ice, it can exceed that.
- The selection is biased toward less-saturated days, which cluster in three
  seasonal windows (see Realized scope). This is deliberate, and
  all days share one instrument, one field and one code lattice.
- Transmitter power and background counts are not emitted. Neither is the
  packed channel/pulse-width byte, which is two quantities in one byte.
