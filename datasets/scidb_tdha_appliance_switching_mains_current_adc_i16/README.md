# TDHA household-appliance switching transients: int16 mains-current ADC codes

Raw AD7606 16-bit ADC codes of household mains current, from the **Transient
Dataset of Household Appliances with Intensive Switching Events (TDHA)**,
Science Data Bank, DOI [10.57760/sciencedb.13172](https://doi.org/10.57760/sciencedb.13172),
version V6, CC BY 4.0.

The rig is an STM32F407 MCU with an Analog Devices AD7606 ADC, built at North
China Electric Power University. It samples socket voltage (Channel 1) and current
(Channel 2) at 1,024 points per 20 ms mains cycle (51.2 kHz). Each appliance
setting is switched on and off by a relay every 10 s for one 20-40 minute
session. There are 20 settings (displayer, egg boiler, fan at 2 speeds, hair dryer
in 2 modes, large humidifier at 4 powers, microwave in 4 modes, mobile phone,
router, small humidifier at 2 powers, table lamp, water heater) with 4 sessions
each. There are also 7 multi-appliance aggregate sessions and 2 no-load background
sessions (relays only, and no relays).

## What is collected

- One primary series, `tdha_mains_current_adc_i16`: little-endian int16, the
  Channel-2 (current) codes only. The voltage rows are validated but dropped, so
  the stream has one homogeneous component.
- One sample per session CSV (89 samples). Each sample holds the complete current
  cycles of a fixed leading slice: **8 MiB of compressed DEFLATE data** of that
  CSV. That is 2,329-4,011 current cycles (roughly 47-80 s, depending on the
  compressibility of the load), which covers several 10 s switching events. The
  index records `switch_events_in_window`, counted from the deposit's event-label
  files.
- Codes are emitted unscaled. The deposit publishes no physical A/code factor.

Realized output: 89 samples, 2.38-4.11 M values each (median 3.71 M),
320,869,376 values and 641,738,752 bytes in total.

## Why leading slices

Every session CSV is 0.9-3.0 GB of text (14 MB-749 MB compressed), and the whole
deposit is 44.9 GB. The recipe uses the accepted leading-range pattern. It reads
the ZIP central directories from ranged archive tails (Aggregate.zip is ZIP64)
and requires them to equal the pinned `archives.tsv` / `members.tsv`. Then it
range-GETs each member's local header plus a fixed 8 MiB slice of its DEFLATE
stream. A raw-inflate decoder (`zlib.decompressobj(-15)`) reads that slice. The
row cut by the slice boundary is always dropped. Member CRC-32s cannot be checked
on a prefix, so slices are validated by strict row structure instead:

- sequential `id` values
- `Rate` = 1024 and Channel 1 or 2
- exactly 1,024 integers per row, all inside the int16 range
- at least 1,000 current cycles
- balanced current and voltage cycle counts

The event-label members are fetched whole, and their CRC-32 is checked.

## Files

- `archives.tsv`: the 22 V6 archives (fileId, exact size, ZIP64 flag, central
  directory offset, size and SHA-256).
- `members.tsv`: 89 session CSVs (`data`) and 87 event-label CSVs (`sign`), with
  method, CRC-32, sizes and local-header offsets.
- `scripts/tdha_zip.py`: EOCD/ZIP64 and central-directory parsing, and local-header
  validation (it uses the local header's own name and extra lengths).
- `scripts/tdha_csv.py`: decoder for the slices, shared by download validation and
  build.
- `scripts/tdha_tool.py`: download-side checks (listing, DataCite license, 206
  Content-Range, table derivation and comparison, fetch plans, sign extraction).
- `scripts/build_samples.py`: builds the samples and `samples.jsonl`.
- `scripts/verify_samples.py`: an independent re-derivation that does not import
  the build decoder. It uses its own struct header parse, chunked inflate and
  `csv.reader`, and byte-compares every sample.

## Download footprint

About 748 MB:

- 22 × 64 KiB tails
- 312 KB of event-label blocks
- 89 × (8 MiB + header + 1 KiB slack) = 746,683,812 B of slices
- the listing, the DataCite JSON and README(en).md

`download.sh` uses `curl -f -L --retry 10 --speed-limit 1024 --speed-time 120`
with no `--max-time` on bulk ranges. Every range must come back as HTTP 206 with
the exact Content-Range and the pinned total size. A re-run skips slices that are
already validated. `FORCE_DOWNLOAD=1` starts over.

## Caveats

- The leading slice of a session starts with an off period (about 18 s for
  Displayer_1 before its first "on" label), so part of each sample is the
  off-state baseline.
- The background samples are low-entropy sensor noise: probe values span only
  about 12-40 distinct codes, and the top code is at most about 20%. They pass the
  degeneracy rule (>= 8 distinct codes, top code < 80%) and are kept as the
  rig's no-load regime.
- Resistive loads (water heater, egg boiler) give near-sinusoidal current, the
  regime closest to `figshare_oscgrid_comtrade_raw_adc_i16`. The 51.2 kHz cycle
  resolution, the switch-mode, motor and magnetron waveforms, and the off-state
  segments are what distinguish this family.
