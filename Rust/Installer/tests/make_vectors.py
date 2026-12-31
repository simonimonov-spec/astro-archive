"""Writes deflate.bin: streams made by zlib, for the test of src/inflate.rs."""
import random, struct, sys, zlib
r = random.Random(5)
noise = bytes(r.randrange(256) for _ in range(6000))
text = ''.join(r.choice(['звезда ', 'кадър ', 'M 45, ', 'exposure ', str(r.random()), '\n']) for _ in range(1500)).encode()
skew = bytes(min(255, int(r.expovariate(0.05))) for _ in range(12_000))  # codes longer than ten bits
every = (0, 0), (9, 0), (6, zlib.Z_FIXED), (6, zlib.Z_HUFFMAN_ONLY)
cases = [(p, every) for p in (b'', b'a', b'ab' * 500, noise, text, skew, text + noise + b'\0' * 9000)]
cases.append((b'a' * 70_000, every[:2]))  # two stored blocks, the longest copies
with open(sys.argv[1], 'wb') as out:
    for plain, ways in cases:
        for level, strategy in ways:
            c = zlib.compressobj(level, zlib.DEFLATED, -15, 9, strategy)
            packed = c.compress(plain) + c.flush()
            out.write(struct.pack('<II', len(packed), len(plain)) + packed + plain)
