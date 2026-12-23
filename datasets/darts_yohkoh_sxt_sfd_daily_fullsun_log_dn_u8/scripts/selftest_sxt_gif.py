#!/usr/bin/env python3
"""Self-test of sxt_gif.py on synthetic GIFs (no network, no files written).

Covers: clear-code resets when the table fills (encoder clears at 4096),
deferred clear (encoder keeps emitting 12-bit codes with a frozen table),
the KwKwK case (long constant runs), the 9->10->11->12 bit width changes,
a stream without an initial clear code, GIF89a signature, and every refusal
the recipe relies on (interlace, local colour table, multi-frame, wrong
size, wrong palette, wrong minimum code size, truncation).
"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sxt_gif  # noqa: E402

N = sxt_gif.NPIX
PAL = bytes(v for i in range(256) for v in (i, 0, 0))


def roundtrip(name, pix, **kw):
    g = sxt_gif.build_gif(pix, PAL, **{k: v for k, v in kw.items() if k in ("signature",)},
                          **{k: v for k, v in kw.items() if k not in ("signature",)})
    out, info = sxt_gif.decode(g, palette_md5=__import__("hashlib").md5(PAL).hexdigest())
    assert out == bytes(pix), f"{name}: mismatch"
    assert info["end_code"], f"{name}: no end code"
    print(f"selftest ok {name}: gif={len(g)} clears={info['clears']} "
          f"table_full_seen={info['table_full_seen']}")
    return info


def expect_fail(name, g, needle):
    try:
        sxt_gif.decode(g)
    except sxt_gif.GifError as e:
        assert needle in str(e), f"{name}: wrong error {e}"
        print(f"selftest ok refuse {name}: {e}")
        return
    raise AssertionError(f"{name}: not refused")


def main():
    rng = random.Random(1234)
    noise = bytes(rng.randrange(256) for _ in range(N))
    info = roundtrip("noise_clear_at_full", noise)
    assert info["clears"] > 10
    info = roundtrip("noise_deferred_clear", noise, clear_at_full=False)
    assert info["table_full_seen"] and info["clears"] == 1
    const = bytes([7]) * N
    roundtrip("constant_kwkwk", const)
    # disk-like image: dark sky, smooth limb, noisy bright patches
    img = bytearray(N)
    for y in range(512):
        for x in range(512):
            r2 = (x - 256) ** 2 + (y - 256) ** 2
            v = 20 if r2 > 190 ** 2 else 120 + (x * 3 + y) % 40
            if (x // 37 + y // 29) % 11 == 0:
                v = min(255, v + rng.randrange(60))
            img[y * 512 + x] = v
    roundtrip("disk_like", bytes(img))
    roundtrip("disk_like_deferred", bytes(img), clear_at_full=False)
    roundtrip("disk_like_no_initial_clear", bytes(img), initial_clear=False)
    roundtrip("gif89a", bytes(img), signature=b"GIF89a")
    # mixed: runs then noise then runs -> exercises KwKwK after resets
    mixed = bytes([200]) * 70000 + noise[:120000] + bytes([3]) * (N - 190000)
    roundtrip("mixed_runs_noise", mixed, clear_at_full=False)

    small = bytes(img)
    expect_fail("interlace", sxt_gif.build_gif(small, PAL, interlace=True), "interlaced")
    expect_fail("local_table", sxt_gif.build_gif(small, PAL, local_table=True), "local colour")
    expect_fail("multi_frame", sxt_gif.build_gif(small, PAL, frames=2), "multi-frame")
    g = bytearray(sxt_gif.build_gif(small, PAL))
    g[6:8] = (256).to_bytes(2, "little")
    expect_fail("screen_size", bytes(g), "logical screen")
    try:
        sxt_gif.decode(sxt_gif.build_gif(small, PAL), palette_md5="0" * 32)
        raise AssertionError("palette pin not enforced")
    except sxt_gif.GifError as e:
        assert "palette md5" in str(e)
        print(f"selftest ok refuse palette: {e}")
    g = sxt_gif.build_gif(bytes(rng.randrange(128) for _ in range(N)), PAL, min_code_size=7)
    expect_fail("min_code_size", g, "minimum code size")
    g = sxt_gif.build_gif(small, PAL)
    expect_fail("truncated", g[: len(g) // 2], "truncated")
    g = bytearray(sxt_gif.build_gif(small, PAL))
    g[6] = 13  # GIF87a -> bogus signature byte
    g[:6] = b"GIF88a"
    expect_fail("signature", bytes(g), "signature")
    print("selftest PASS")


if __name__ == "__main__":
    main()
