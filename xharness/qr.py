"""QR codes (ISO/IEC 18004) for short addresses: byte mode, error correction level M, versions 1-10."""

from __future__ import annotations

#: version -> (error correction bytes per block, data bytes of each block)
BLOCKS = {1: (10, [16]), 2: (16, [28]), 3: (26, [44]), 4: (18, [32] * 2), 5: (24, [43] * 2), 6: (16, [27] * 4), 7: (18, [31] * 4),
          8: (22, [38] * 2 + [39] * 2), 9: (22, [36] * 3 + [37] * 2), 10: (26, [43] * 4 + [44])}
ALIGNMENT = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
MASKS = (lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3,
         lambda r, c: (r // 2 + c // 3) % 2, lambda r, c: r * c % 2 + r * c % 3,
         lambda r, c: (r * c % 2 + r * c % 3) % 2, lambda r, c: ((r + c) % 2 + r * c % 3) % 2)

EXP = [1]
for _ in range(254):
    EXP.append(EXP[-1] << 1 ^ (0x11D if EXP[-1] & 0x80 else 0))
LOG = {value: power for power, value in enumerate(EXP)}


def _times(a: int, b: int) -> int:
    return EXP[(LOG[a] + LOG[b]) % 255] if a and b else 0


def _correction(data: list[int], count: int) -> list[int]:
    divisor = [1]
    for power in range(count):
        divisor = [a ^ _times(b, EXP[power]) for a, b in zip([*divisor, 0], [0, *divisor], strict=True)]
    rest = data + [0] * count
    for index in range(len(data)):
        lead = rest[index]
        for offset, part in enumerate(divisor):
            rest[index + offset] ^= _times(part, lead)
    return rest[len(data):]


def _check(value: int, divisor: int, bits: int) -> int:
    """`value` followed by its BCH check bits."""
    rest = value << bits
    while rest.bit_length() > bits:
        rest ^= divisor << (rest.bit_length() - bits - 1)
    return value << bits | rest


def _codewords(data: bytes, version: int) -> list[int]:
    count, sizes = BLOCKS[version]
    room = sum(sizes)
    bits = f"0100{len(data):0{8 if version < 10 else 16}b}" + "".join(f"{byte:08b}" for byte in data)
    bits += "0" * min(4, room * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    words += [0xEC, 0x11] * room
    blocks, at = [], 0
    for size in sizes:
        blocks.append(words[at:at + size])
        at += size
    checks = [_correction(block, count) for block in blocks]
    return [block[i] for part in (blocks, checks) for i in range(max(map(len, part))) for block in part if i < len(block)]


def _penalty(grid: list[list[int]]) -> int:
    size, score = len(grid), 0
    for lines in (grid, [list(column) for column in zip(*grid, strict=True)]):
        for line in lines:
            text = "".join(map(str, line))
            score += sum(len(run) - 2 for bit in "01" for run in text.split("1" if bit == "0" else "0") if len(run) >= 5)
            score += 40 * sum(text.startswith(p, i) for p in ("10111010000", "00001011101") for i in range(size - 10))
    score += 3 * sum(grid[r][c] == grid[r + 1][c] == grid[r][c + 1] == grid[r + 1][c + 1] for r in range(size - 1) for c in range(size - 1))
    return score + 10 * int(abs(sum(map(sum, grid)) * 20 / size ** 2 - 10))


def matrix(text: str) -> list[str]:
    """The code as rows of "1" (dark) and "0", without the quiet border."""
    data = text.encode("utf-8")
    version = next((v for v, (_, sizes) in BLOCKS.items() if sum(sizes) * 8 >= 4 + (8 if v < 10 else 16) + len(data) * 8), None)
    if version is None:
        raise ValueError("too long for a QR code")
    size = 17 + version * 4
    fixed: dict[tuple[int, int], int] = {}
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= top + r < size and 0 <= left + c < size:
                    ring = max(abs(r - 3), abs(c - 3))
                    fixed[top + r, left + c] = int(ring in (0, 1, 3))
    for r in ALIGNMENT[version]:
        for c in ALIGNMENT[version]:
            if (r, c) not in fixed:
                fixed |= {(r + y, c + x): int(max(abs(y), abs(x)) != 1) for y in range(-2, 3) for x in range(-2, 3)}
    for i in range(8, size - 8):
        fixed[6, i] = fixed[i, 6] = 1 - i % 2
    if version >= 7:
        marks = _check(version, 0x1F25, 12)
        for i in range(18):
            fixed[i // 3, size - 11 + i % 3] = fixed[size - 11 + i % 3, i // 3] = marks >> i & 1

    def format_bits(mask: int) -> dict[tuple[int, int], int]:
        marks = _check(mask, 0x537, 10) ^ 0x5412        # level M is 00
        bit = [marks >> i & 1 for i in range(15)]
        near = [(r, 8) for r in (0, 1, 2, 3, 4, 5, 7, 8)] + [(8, c) for c in (7, 5, 4, 3, 2, 1, 0)]
        far = [(8, size - 1 - i) for i in range(8)] + [(size - 7 + i, 8) for i in range(7)]
        return {**dict(zip(near, bit, strict=True)), **dict(zip(far, bit, strict=True)), (size - 8, 8): 1}

    reserved = {**fixed, **format_bits(0)}
    stream = "".join(f"{word:08b}" for word in _codewords(data, version))
    spots, upward = [], True
    for right in [*range(size - 1, 6, -2), 5, 3, 1]:
        for r in (range(size - 1, -1, -1) if upward else range(size)):
            spots += [(r, c) for c in (right, right - 1) if (r, c) not in reserved]
        upward = not upward
    best: list[list[int]] = []
    for mask, pattern in enumerate(MASKS):
        cells = {**fixed, **format_bits(mask)}
        cells |= {(r, c): (int(stream[i]) if i < len(stream) else 0) ^ (pattern(r, c) == 0) for i, (r, c) in enumerate(spots)}
        grid = [[int(cells[r, c]) for c in range(size)] for r in range(size)]
        if not best or _penalty(grid) < _penalty(best):
            best = grid
    return ["".join(map(str, row)) for row in best]
