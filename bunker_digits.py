"""Small, bounded bitmap reader for the game's numeric display font."""

from __future__ import annotations

from functools import lru_cache
from math import ceil

from PIL import Image

# Font glyphs only: no panels, numbers, switch combinations or user images are stored.
_PHOTO_SAMPLES = (
    ("4", 0.625, 0x1F01F07F07F0FF1FF3FFFFFFFFFFFFFF01F01F01F01F00F007003),
    ("3", 0.75, 0xF83FC3FEF07F0760600600E0FE0FE00E006006706706FFE3FE1FC),
    ("2", 0.667, 0x3F03F0FFCFFC03F03F0FC0FC3F03F0FC0FC0F00F00FFCFFC3FC3FC),
    ("2", 0.778, 0x3E03E0FFCFFCF7FE7F07C07C0F81F0380380F80F80FFCFFC3FC3FC),
    ("*", 1.0, 0x39C39C39C3FCFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF3C0380380380),
    ("0", 0.667, 0x3FF3FF3CF3CFF0FF0FF0FF0FF0FF0FF03F03FCFFCF3FF3FF0F00F0),
    ("0", 0.625, 0x1E03E0FFFFFFFFFC03C03C03C03C03C03C03C03FFFFFFFFF3FC1F8),
    ("*", 1.5, 0x3FC3FC3FC3FC7FFFFFFFFFFFFFFFFEFFCFFCFFC7FC3FC3FC3FC3FC),
    ("*", 1.2, 0x3FC3FC3FC3FE3FF3FF3FFFFFFFFFFFFFF3FF3FF3FF1FF0FF0FF0FF),
    ("*", 1.2, 0x3003003003803FC3FC3FCFFFFFFFFFFFF3FF3FF3FF01E00C00C00C),
    ("9", 0.688, 0x3FE7FFFFFF0FE07E07E07FCF7FF3FF00700700F01F03E3FC3FC1F0),
    ("9", 0.714, 0x3FE7FF7FFFFFF03F03F03F07FFF3FF1CF0C700300F01F1FE3FE3FC),
    ("+", 1.0, 0x7807C07C0FC1FF3FF3FFFFFFFFFFFFFFFFFFFFFFF3F03E03E01E0),
    ("+", 1.25, 0x1F81F83FC3FC7FEFFFFFFFFFFFFFFFFFFFFFFFF7FE3FC3FC1F81F8),
    ("+", 1.25, 0x1F81F83FC3FC7FEFFFFFFFFFFFFFFFFFFFFFFFF0FE07C07C078078),
)

_SAMPLES = (
    ("2", 0.714, 0xFF8FFCFFEFFFFF01C01C0180600E01E03E03F0FF8FFCFFFFFFFFF),
    ("0", 0.857, 0x3FC3FC7FEF0FF0F70F30F30730330330730F30F3FF3FF1FE0FC0FC),
    ("2", 0.625, 0x1F83FCFFFFFFF3F01F01F07C0F81F03E0FE0FE0FFFFFFFFF01C01C),
    ("*", 1.0, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF3FC1F81F81F81F8),
    ("2", 0.75, 0xFC0FC1FF3FFFFFF3FE3F03C03C0F00F01C03C03E73FF7FFFFFFFF),
    ("1", 0.571, 0x1F81F83F8FF8FF8FF8FF8FF81F81F81F81F83FCFFFFFFFFFFFFFFF),
    ("0", 0.75, 0x300301F83FCFFFF3FF1FF0FF0FF0FF0FF0FF0FFFFFFCFFC3FC3FC),
    ("7", 0.714, 0xFFEFFFFFF1CE00F00E00E01E03C03C0380300700F00E00E00E00C0),
    ("*", 1.0, 0x39C39C39C3FCFFCFFCFFCFFFFFFFFFFFFFFCFFCFFC3FC39C39C39C),
    ("*", 1.0, 0x39C39C39C3FCFFFFFFFFFFFFFFFFFFFFFFFCFFCFFC3FC39C39C39C),
    ("*", 1.5, 0xFC0FC0FC0FC1FE3FF3FF3FF7FFFFFFFFFFFFFFFFE3FC3FC3FC3FC),
    ("*", 1.25, 0xFF8FF8FFCFFCFFEFFFFFFFFFFFFFFFFFFFFFFFF7FE3FC3FC1F81F8),
    ("5", 0.714, 0x7FEFFFFFFF00E00E00E00E00FFCFFF007007007E07F0F7FE3FC100),
    ("0", 0.714, 0x3FC3FC3FEF0FE07E07E07E07E07E07E07E07E07E07F0F7FE3FC058),
    ("1", 0.65, 0x600E00E03E0FE0FE0FE00E00E00E00E00E00E00E00E0FFEFFFFFE),
    ("6", 0.7, 0xF81FC1FC7FCF80F00E00E00FFCFFCFFFE07E07E07E07FFF7FE3FC),
    ("0", 0.7, 0x1F83FC3FCFFFE07E07E07E07E07E07E07E07E07E07E07FFF7FC3FC),
    ("2", 0.8, 0x1FC1FEFFFFFF38700F01F03E03C0780F81F03E03C0FFFFFF7FF3FF),
    ("4", 0.8, 0xC01C03C07C1FC1FC1FC3FC7FCFFCFFEFFFFFF03C03C03C01C00C),
    ("0", 0.8, 0x3F87F8FFCFFEE1FE0FE1FE1FE1FE1FE1FE1FE0FE1FFFFFFF7FE3FC),
    ("2", 0.8, 0x1FC1FEF9FF0F60700F01F03E03C0780F81F03E0FC0FFFFFFFFFFFF),
    ("2", 0.7, 0x3FC7FEFFFFFFE0700F01F07E07C0F81F03E07C0F80FFFFFFFFFFFF),
    ("6", 0.8, 0x1F81F81FC1FCFC0F80F80FF8FF8FFCFFEF9FF0FF87FFFFFF7FE3FC),
    ("0", 0.727, 0x3F87F8FFCE1FE0FE0FE1FE1FE1FE1FE1FE0FE1FFFFFFFFFC1C01C0),
    ("2", 0.8, 0x1FC1FE3FF7FF60700F01F03E03C0780F81F03E03C0FFFFFF7FF3FF),
    ("2", 0.727, 0x1F81F81FCFFFFFF60700701F03E03C0780F01E0FC0FC0FFF7FF3FF),
    ("1", 0.7, 0x780783F87F8FF8FF8FF8078078078078078078078FFFFFFFFFFFF),
    ("0", 0.8, 0x3F87F8FFFFFFE1FE0FE1FE1FE1FE1FE1FE1FE0FE1FFFFFFF7FE3FC),
    ("2", 0.727, 0x3FC7FEFFFF87F0703F07F0FC0780F83F03C07C0FFCFFEFFF7FE3FC),
    ("0", 0.727, 0x3F87F8FFCE1FE0FE0FE1FE1FE1FE1FE1FE0FE1FFFFFFFFFC1F81F8),
    ("2", 0.636, 0x3FC7FEFFFFFFFFF00700F01C0780701E03C0380F00F00FFFFFFFFF),
    ("2", 0.727, 0x1F81F83FFF9FF0F00700703C0380380700E01C0F80F80FFF7FF3FF),
    ("8", 0.8, 0x3FC7FEFFFFFFF87F07F87FFFFFFFFFFFFF87F07F87FFFFFF7FE3FC),
    ("0", 0.8, 0x3F87F8FFFFFFE1FE0FE1FE1FE1FE1FE1FE1FE0FE1FFFFFFF7F83F8),
    ("6", 0.7, 0x1FC1FC3FC7F8F80F00E00FFCFFCFFCFFFE07E07E07E07FFF3FC3FC),
    ("0", 0.7, 0x3FC3FCFFFFFFE07E07E07E07E07E07E07E07E07E07E07FFF3FC3FC),
    ("5", 0.714, 0x7FEFFFFFFF00E00E00E00E00FFCFFF007007007E07F0FFFE3FC1FC),
    ("0", 0.714, 0x3FC3FC3FEF0FE07E07E07E07E07E07E07E07E07E07F0FFFF3FE1FC),
    ("1", 0.571, 0x600F00F07F0FF0FF0FF00F00F00F00F00F00F00F00F0FFFFFF7FE),
    ("6", 0.667, 0xFC1FC1FC780F80E00E00F00FFCFFFF07E07E07E07F077FF3FC1F8),
    ("0", 0.667, 0x1F83FC7FEF07E07E07E07E07E07E07E07E07E07E07F077FE3FC1F8),
    ("4", 0.727, 0xC01C03C07C0FC1FC3FC7CCFFCFFEFFF7FF3FC01C00C01C018018),
    ("0", 0.727, 0x3F87F8FFCE1FE0FE0FE1FE1FE1FE1FE1FE0FE1FFFFFFF3FC1F81F8),
    ("2", 0.8, 0x1FC1FEFFFFFF60700F01F03E03C0780F81F03E0FC0FFFFFF7FF3FF),
    ("2", 0.636, 0x3FC7FEFFFF0FE0F01F03F07C0F81F03E0FC0F80FFFFFFFFFFFFFFF),
    ("6", 0.727, 0x1F81F81FCFC0FC0F80F80FF8FFCFFEFFFF87F87FFFFFF3FC1F81F8),
    ("0", 0.727, 0x3F87F8FFCE1FE0FE0FE1FE1FE1FE1FE1FE0FE1FFFEFFCFFC1F81F8),
    ("2", 0.7, 0x3FC7FEFFFFFFC0700F01F07E07C0F81F03E07C0F80FFFFFFFFFFFF),
    ("1", 0.7, 0x780783F87F8FF8FF8FF80780780780780780780783FF3FFFFFFFF),
    ("2", 0.727, 0x3FC7FEFFFF87F0700F01F0FC0780F83F03C07C0FFFFFFFFF7FE3FC),
    ("2", 0.636, 0x3FC7FEFFFFFFFFFC0780F07F07E07C1F83F03E0F80F80FFFFFFFFF),
    ("2", 0.727, 0x1FC1FE3FFFFFFFF60700703F0380380700F01E0FC0FC0FFF7FF3FF),
    ("0", 0.8, 0x3F87F8FFFFFFE1FE0FE1FE1FE1FE1FE1FE1FE0FE1FFFEFFC7F83F8),
    ("6", 0.733, 0x1FC1FC1FC3FCF00E00E00FFCFFCFFCFFFE07E07E07E07F0FFFF7FC),
    ("0", 0.733, 0x3FC7FCFFFFFFE07E07E07E07E07E07E07E07E07E07E07F0FFFF7FC),
    ("-", 3.667, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF0FC0FC0FC0FC0FC0FC),
    ("3", 0.733, 0x7FCFFEF0FE07C070070071FF1FE0FE00F007007E07FFFFFF7FC3FC),
    ("5", 0.688, 0x7FCFFFFFEF00E00E00E00E00FFCFFE7FF007C07E07F0FFFF7FC3FC),
    ("1", 0.562, 0x600F03F07F0FF0FF0FF00F00F00F00F00F00F00F00F0FFFFFFFFE),
    ("4", 0.688, 0xC01C03C07C0FC1FC3FC71CF1CFFEFFFFFF03C01C01C01C01C00C),
    ("0", 0.688, 0x3F87FCFFEF0FE07E07E07E07E07E07E07E07E07E07F0FFFF7FC3F8),
    ("1", 0.571, 0xFF8FF8FF8FF8FF8FF8FF8FF81F81F81F81F83F8FF8FF8FFFFFFFFF),
    ("0", 0.75, 0x3FC3FCFFFFFFFFFF0FF0FF0FF0FF0FF0FF0FF0FF0FF0FF9F3FF3FF),
    ("2", 0.75, 0x3F03F0FF8FFCF9FC0FC0F03C03C0F00F01E03C0FC0FC0FE0FFFFFF),
    ("4", 0.625, 0x1C01C07F07F0FF1FF3FFFFFFFFFFFFFFFFFFFFFFF01F01F01F01F),
    ("0", 0.75, 0x3FC3FCFFFFFFFFFF0FF0FF0FF0FF0FF0FF0FF0FFFFFFFFFF3FC3FC),
    ("1", 0.625, 0x7C07C1FC3FC3FC3FC1FC07C07C07C07C07807CFFFFFFFFF07C078),
    ("0", 0.75, 0xF00F0FFFFFFFFFF0FF0FF0FF0FF0FF0FF0FF0FF0FF0FF9FFFFFFF),
    ("2", 0.75, 0x3F03F0FFFFFFF9F00F00F03C03C0F00F01E03C0FC0FC0FE0FFFFFF),
    ("2", 0.75, 0x3FC3FCFFFFFFF9FC0FC0F03C03C0F00F01E03C0FC0FC0FE0FFFFFF),
    ("2", 0.75, 0x3F03F0FFFFFFF9F00F00F03C03C0F00F01C03C0FE0FFCFFEFFFFFF),
    ("*", 1.333, 0x1CC1CC1DC1FC1FC1FEFFFFFFFFFFFFFFFFFF1FE1FC1FC1DC1CC1CC),
    ("+", 1.0, 0xF00F00F00F00F00F0FFFFFFFFFFFFFFFFFF0F00F00F00F00F00F0),
    ("-", 4.0, 0xFFCFFCFFCFFCFFCFFEFFEFFEFFEFFFFFFFFFFFFFFFFFFFFFFFFFFF),
    ("/", 0.571, 0x600700700701F00E03C03C0381F01E01F03E03C0FC0F80F00F80),
    ("/", 0.571, 0x700700701F01C03C0380380F80701F01E01C03C0F80F80F00600),
    ("+", 1.167, 0x1E01E01E01F01F81F8FFCFFCFFEFFFFFFFFF1F81F81F81F81F81F8),
    ("/", 0.571, 0x300700700701F00E03C03C0380780700E01E01C0FC0F80F00F80),
    ("/", 0.571, 0x600700701F01C03C0380380381F01F01E03C03C0FC0F80F00F80),
    ("-", 4.0, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF),
    ("*", 1.333, 0x1981981981CC1CC1DC3FC3FC7FEFFFFFFFFF7FE3FC3FC1FC1FC1FC),
    ("/", 0.571, 0x700700701F01C03C0380380F81F01F01E03C03C0F80F80F00E00),
    ("+", 1.167, 0x1F81F81F81F81F81F8FFFFFFFFFFFEFFCFFC1F81F81F01E01E01E0),
    ("-", 2.667, 0xFFCFFCFFCFFCFFEFFEFFFFFFFFFFFFFFFFFF7FE7FE3FC3FC3FC3FC),
    ("+", 1.0, 0x1E01E01E01F01F8FFCFFCFFEFFFFFF7FE3FC3FC1E00E0060060060),
    ("/", 0.571, 0x700700700701F00E03C03C0380780700E01E01C0FC0F80F00F80),
    ("/", 0.571, 0x700700701F01C03C0380380381F01F01E03C03C0F80F00F80F80),
    ("+", 1.0, 0x1E01E01E01F01F8FFCFFCFFEFFFFFF1F81F81F81F80F0060060060),
    ("*", 1.143, 0x19819818C1CC1DE3FF3FF7FFFFFFFF7FF3FF3FF1FE1FC19C198198),
    ("-", 3.0, 0x3FF3FF3FF3FF3FF3FF3FF3FF7FFFFFFFFFFFFFFFFFFFFFFFFFFFFF),
    ("/", 0.6, 0xF00F00F01F03C03C03C0F00F00F00F03C0380300F00F00F00F00),
    ("+", 1.0, 0x1F81F81F81F81FC1FF1FF1FF3FFFFFFFFFFFFFFFFC1F81F81F81F8),
    ("+", 0.8, 0x1F81F81F83FCFFFFFFFFFFFFFFFFFFFFF1F81F81F8078038038038),
    ("+", 0.8, 0x1F81F81F81FC1FF1FF1FFFFFFFFFFFFFF1F81F81F81E01C01C01C0),
    ("*", 1.2, 0x33C33C33C3FC3FC3FC3FCFFFFFFFFFFFF3FC3FC3FC380300300300),
    ("/", 0.6, 0xF00F03F03F03C03C03C0F00F00C00C03C07C0FC0F80F00F00F00),
    ("-", 2.5, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF),
    ("*", 1.5, 0x3FC3FC3FC3FC7FCFFCFFCFFCFFEFFFFFFFFFFFF7FF3FC3FC3FC3FC),
)


def _signature(image):
    bounds = image.getbbox()
    if bounds is None:
        return None
    image = image.crop(bounds)
    normalized = image.resize((12, 18), Image.Resampling.BICUBIC)
    bits = 0
    for value in normalized.getdata():
        bits = (bits << 1) | (value >= 128)
    return bits, round(image.width / image.height, 3)


@lru_cache(maxsize=4096)
def _holes(bits):
    background = {index for index in range(216) if not bits & (1 << (215 - index))}
    holes = 0
    while background:
        start = background.pop()
        pending = [start]
        area = 0
        edge = False
        while pending:
            index = pending.pop()
            x, y = index % 12, index // 12
            area += 1
            edge |= x in (0, 11) or y in (0, 17)
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                neighbor = ny * 12 + nx
                if 0 <= nx < 12 and 0 <= ny < 18 and neighbor in background:
                    background.remove(neighbor)
                    pending.append(neighbor)
        holes += not edge and area >= 3
    return holes


@lru_cache(maxsize=4096)
def _rank(bits, ratio, symbols, photo=False):
    scores = {}
    holes = _holes(bits) if any(character.isdecimal() for character in symbols) else 0
    for character, aspect, reference in (
        _SAMPLES + _PHOTO_SAMPLES if photo else _SAMPLES
    ):
        if character not in symbols:
            continue
        score = (bits ^ reference).bit_count() / 216 + min(
            1, abs(ratio - aspect)
        ) * 0.08
        if character.isdecimal():
            score += min(2, abs(holes - _holes(reference))) * 0.12
        scores[character] = min(scores.get(character, 1), score)
    ranked = sorted((score, char) for char, score in scores.items())
    first, second = ranked[:2]
    return first[1], first[0], second[0] - first[0]


def read_symbol(image, *, photo=False, additive=False):
    signature = _signature(image)
    if signature is None:
        return None
    character, cost, margin = _rank(*signature, "+-*/", photo)
    if photo and additive and character == "+" and cost < 0.14 and margin > 0.012:
        return "+"
    if character == "-" and signature[1] < 2:
        return None
    if photo and character == "*" and cost < 0.11 and margin > 0.035:
        original, original_cost, original_margin = _rank(*signature, "+-*/")
        if original == character and original_cost < 0.11 and original_margin > 0.07:
            return character
    return (
        character
        if cost < (0.11 if character == "*" else 0.18)
        and margin > (0.07 if character == "*" else 0.05)
        else None
    )


def _run(image, *, relaxed=False, photo=False):
    width, height = image.size
    paths = {width: (0.0, "")}
    for x in range(width - 1, -1, -1):
        if image.crop((x, 0, x + 1, height)).getbbox() is None:
            if x + 1 in paths:
                paths[x] = paths[x + 1]
            continue
        options = []
        for end in range(
            x + max(2, int(height * 0.25)), min(width, x + ceil(height * 1.05)) + 1
        ):
            if end not in paths:
                continue
            glyph = image.crop((x, 0, end, height))
            bounds = glyph.getbbox()
            if bounds is None or bounds[3] - bounds[1] < height * 0.7:
                continue
            signature = _signature(glyph)
            if signature is None:
                continue
            character, cost, margin = _rank(*signature, "0123456789", photo)
            limit = 0.20 if relaxed and margin >= 0.075 else 0.14
            if photo and relaxed and margin >= 0.12:
                limit = 0.23
            if photo and character != "1" and signature[1] < 0.45:
                continue
            if cost > limit or margin < 0.018:
                continue
            tail_cost, tail = paths[end]
            options.append(
                (cost * (end - x) / height + 0.018 + tail_cost, character + tail)
            )
        if options:
            paths[x] = min(options)
    result = paths.get(0)
    return result[1] if result is not None and len(result[1]) <= 7 else None


def read_number(image, *, relaxed=False, photo=False):
    bounds = image.getbbox()
    if bounds is None:
        return None
    image = image.crop(bounds)
    if image.width > image.height * 8:
        return None
    runs = []
    start = None
    for x in range(image.width + 1):
        ink = (
            x < image.width
            and image.crop((x, 0, x + 1, image.height)).getbbox() is not None
        )
        if ink and start is None:
            start = x
        elif not ink and start is not None:
            runs.append((start, x))
            start = None
    result = []
    for index, (left, right) in enumerate(runs):
        glyph = image.crop((left, 0, right, image.height))
        glyph = glyph.crop(glyph.getbbox())
        if (
            index == 0
            and glyph.height < image.height * 0.4
            and glyph.width > image.height * 0.4
        ):
            result.append("-")
            continue
        value = _run(glyph, relaxed=relaxed, photo=photo)
        if value is None:
            return None
        result.append(value)
    number = "".join(result)
    return (
        number
        if number.lstrip("-").isdecimal() and len(number.lstrip("-")) <= 7
        else None
    )
