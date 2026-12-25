# RouteViews route-views.chicago announced IPv6 prefix network address uint64 development

## Outcome

Accepted `routeviews_chicago_bgp4mp_update_announced_ipv6_prefix_net64_u64`.

**What a value is:** the upper 64 bits of the network address of every IPv6-unicast prefix announced in the `MP_REACH_NLRI` attribute (type 14, AFI 2 / SAFI 1) of the BGP UPDATE messages logged by the University of Oregon RouteViews **route-views.chicago** collector (Equinix Chicago IXP). Values are uint64 in MRT record order, then attribute order, then NLRI order.

**Sample:** one 15-minute MRT UPDATES file.

**Width:** only prefixes up to /64 are kept, and for those the 64-bit word is the whole transmitted network part. On the wire, NLRI carries at most ceil(L/8) ≤ 8 octets for such prefixes.

**Relation to other RouteViews recipes:** this is the seventh recipe from the RouteViews archive. No source file is shared with the others:

| Recipe | Collector | Quantity |
|---|---|---|
| `routeviews_rv2_rib_bgp_as_path_length_u8` | route-views2 | AS-path length |
| `routeviews_rv6_rib_ipv6_prefix_length_u8` | route-views6 | IPv6 prefix **length** |
| `routeviews_linx_rib_route_originated_time_u32` | route-views.linx | originated time |
| `routeviews_amsix_bgp_update_arrival_time_us_u64` | route-views.amsix | receive time |
| `routeviews_sydney_bgp4mp_update_community_value_u32` | route-views.sydney | community words |
| `routeviews_eqix_bgp4mp_update_announced_ipv4_prefix_addr_u32` | route-views.eqix | IPv4 prefix address |

**Novelty label:** `new_content_same_modality`. The modality, BGP announced-prefix addresses, already exists at 32 bits for IPv4. This recipe adds the IPv6 address space, from a different collector and protocol field, at 64 bits. No local or downstream 64-bit family stores network addresses.

## Source and rights

- **Source:** `https://archive.routeviews.org/route-views.chicago/bgpdata/YYYY.MM/UPDATES/updates.YYYYMMDD.0000.bz2`.
- **Slots:** the 00:00 UTC file on the 1st and 15th of every month, 2020-01 to 2026-12. All 168 slots are present and `skipped_slots = []`.
- **Why 2017–2019 are left out:** those files hold only 21–72 KB of announced IPv6 prefixes each.
- **Download:** 319,468,463 bytes. Each file is pinned by URL, Content-Length, ETag and sha256 (168/168).
- **Download checks:** `download.sh` runs `bzip2 -t` and a full decode (`rv6.py check`) on every file.
- **License:** CC BY 4.0. www.routeviews.org/routeviews/ and /routeviews/licenses/ state: "Use of the data created and owned by RouteViews ("RouteViews Data") is licensed under a Creative Commons Attribution 4.0 International License (CC BY 4.0)."
  - Cite DOI 10.7264/1y7v-2d90.
  - Sold derivatives must carry the attribution line, logo and boilerplate.
  - `download.sh` re-checks the grant sentence and the attribution line on every run.
- **Safety:** the values are globally routed block addresses, /64 or shorter (55% are /48). Peer and next-hop addresses are not emitted. No personal data.

## Shape and conversion

**Decode path:**
1. Stream-decompress the bz2 and walk the MRT records: types 16 and 17, skipping the 4-byte microsecond field of type 17.
2. Walk subtypes 1, 4, 8 and 9. Other subtypes are counted and skipped.
3. Use the AFI to set the peer and local IP widths.
4. Check the BGP marker, and that the BGP length equals the MRT bytes left.
5. Walk UPDATE messages only: skip the withdrawn routes, then walk the attributes, honouring the extended-length flag 0x10.
6. For MP_REACH with AFI 2 / SAFI 1, skip the next hop (16 or 32 bytes) and the reserved byte, then read the NLRI.
7. For each prefix with L ≤ 64, right-pad the octets to 8, unpack `>Q` and store as LE uint64. Prefixes with L > 64 are dropped and counted.

No masking, sorting, deduplication or remapping is applied. Withdrawals, IPv4 NLRI, next hops and prefix lengths are not emitted.

**ADD-PATH:** the encoding is decided per (peer AS, peer IP, label) key, with a `::/0` guard. It never triggered in the build: there are 0 ADD-PATH keys and 0 undecodable blocks.

**Natural record:** one published 15-minute UPDATES file, the same boundary as the accepted eqix, amsix and sydney UPDATES recipes.

**Burst files kept whole:**
- The 2020-06-01, 2020-06-15 and 2020-07-01 files are dominated by a `2405:c0:7xx::/48` re-announcement burst (≈480k values each).
- Four files have a single-prefix flap above 20% modal share.

## Accepted output

- **Totals:** 168 samples, 17,889,132 values, 143,113,056 bytes.
- **Values per sample:** 23,367 to 545,312 (p10 40,659, median 88,956.5, p90 183,842). The yearly median grows from 54k (2020) to 113k (2026).
- **Repetition:** distinct values per sample range from 437 to 54,021; modal share from 0.45% to 31.8%; 261,127 distinct values globally.
- **Global range:** `0x20000b7000250000` to `0xfd57a30296200400`.
  - ≥ 99.993% of values per file are in 2000::/3.
  - The only exception is 8 values of a leaked ULA `fd57:a302:9620::/…` announcement in 2024-02-01 and 2024-03-15, stored verbatim.
- **Prefix-length mix:** /48 55.1%, /32 12.8%, /40 5.9%, /44 5.7%, /36 4.1%. No /0.
  - 401 prefixes longer than /64 were dropped in total, at most 104 in one file (0.08%).
- **Alignment:** ≥ 96.9% of values per file have 16 or more trailing zero bits. 0 prefixes have host bits set past L.
- **Locality:** 31–54 distinct /16s per file. Consecutive values share a /32 a median 17.8× more often than a shuffle of the same values would.
- **Records:** BGP4MP_ET subtype 4 in all 168 files; subtype 1 (2-byte AS) also occurs in 92 files (603,554 records).
  - 0 malformed records, 0 truncated tails.
  - Next hops: 16 bytes 1.14 M times, 32 bytes 6.84 M times.
- **Strict v2:** OK.
  - Nearest family: `local:binance_spot_aggtrades_btc_eth_2024_w01:quantity` (fdist 0.2533, d_bf 0.479, c_top3 0.631).
  - best_bf 8.72, top op `zl.tokenize_numeric`, gap_pct −6.75.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself; exit 0.
  - It re-derives all 168 samples with the second decoder and requires byte identity.
  - It re-checks all 168 sha256 pins, every index statistic and counter, the schedule, the totals and the 1 GB cap.
  - It took 4.4 s because it runs 168 workers on 192 cores.
- **build.sh:** uses only local `.data` files. `rv6.py` has no network imports. The driver build log shows `selftest_ok` and `build_done` totals equal to the index.
- **Third decoder:** I wrote my own minimal MRT/BGP4MP/MP_REACH decoder in /tmp (classic NLRI only, exact fit asserted). It reproduces 5 files byte for byte: 20200201, 20200601 (burst), 20240201 (ULA leak), 20250315 (most long drops) and 20261215.
- **Byte inspection:** I read raw LE words with `struct`.
  - The values are realistic: RIPE RIS beacons `2001:7fb:fe0x::/48` in every file, and LACNIC `2804::/16`, APNIC `2405`/`2409` and RIPE `2a0x` blocks.
  - Jaccard overlap of distinct values between consecutive slots: 0.018 min, 0.22 median, 0.82 max. The samples are not near-duplicates, and all sample sha256 values are distinct.
- **Width honesty:** for L ≤ 64 the stored word is exactly the transmitted NLRI octets zero-padded. The upper bytes are fully used, and the low zero bits come from prefix alignment, not from widening. This parallels the accepted IPv4 u32 family's zero low byte.
- **License:** I fetched the commercial-terms page myself. The CC BY 4.0 grant covers "RouteViews Data". The only additions are attribution requirements for sold derivatives and revocation if attribution is missing.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL in another recipe (a tool bug). I grepped manually instead: `route-views.chicago` appears only in this candidate.
  - `--terms`: only the rv6 prefix-length u8 recipe, a different quantity.
  - `--type/--instrument/--archive`: 0 matches.
  - Downstream `le-u64` (177 families): no IP-address or BGP family.
- **Documentation nit (not material):** the README's "every record is BGP4MP_ET subtype 4" is inaccurate. 92 files also carry subtype-1 records, which both decoders handle; the emitted field is unaffected.
- **Hygiene:** no credentials in any script, and no stray files in `scripts/`.
