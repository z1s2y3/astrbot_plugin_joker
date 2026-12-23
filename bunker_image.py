"""Extract the green displays of an in-game SCUM switch panel."""

from __future__ import annotations

import base64
from collections import Counter
from dataclasses import dataclass, field
from io import BytesIO
from math import atan, degrees
from statistics import median

from PIL import (
    Image,
    ImageChops,
    ImageDraw,
    ImageEnhance,
    ImageFont,
    ImageOps,
)

try:
    from .bunker_digits import read_number, read_symbol
    from .bunker_photo import dark_slot_module, multiplication_module, rectify_photo
except ImportError:
    from bunker_digits import read_number, read_symbol
    from bunker_photo import dark_slot_module, multiplication_module, rectify_photo


@dataclass
class PanelImage:
    encoded: str
    cells: list[tuple[int, str, str | None]]
    fields: tuple[str, ...] = ("initial", "target_a", "target_b")
    crops: tuple[Image.Image, ...] = field(default=(), repr=False)
    alternatives: tuple[tuple[Image.Image, ...], ...] = field(default=(), repr=False)
    verified_rows: bool = True
    operations: tuple[Image.Image, ...] = field(default=(), repr=False)
    photographed: bool = False
    grays: tuple[Image.Image, ...] = field(default=(), repr=False)
    operation_grays: tuple[Image.Image, ...] = field(default=(), repr=False)

    def local_values(self):
        def number(crop, *, relaxed=False):
            return read_number(crop, relaxed=relaxed, photo=self.photographed)

        values = [number(crop) for crop in self.crops]
        for index, variants in enumerate(self.alternatives):
            if values[index] is not None:
                continue
            votes = Counter(
                value for crop in variants if (value := number(crop)) is not None
            )
            corroborated = number(self.crops[index], relaxed=True)
            if corroborated in votes:
                votes[corroborated] += 1
            ranked = votes.most_common(2)
            if (
                ranked
                and ranked[0][1] >= 2
                and (len(ranked) == 1 or ranked[0][1] > ranked[1][1])
            ):
                values[index] = ranked[0][0]
                continue
            relaxed_votes = Counter(
                value
                for crop in (self.crops[index], *variants)
                if (value := number(crop, relaxed=True)) is not None
            )
            ranked = relaxed_votes.most_common(2)
            if (
                ranked
                and len(ranked) == 1
                and ranked[0][1] >= 2
                and (not votes or set(votes) == {ranked[0][0]})
            ):
                values[index] = ranked[0][0]
        if self.photographed and self.grays:
            for index, value in enumerate(values):
                if value is not None:
                    continue
                gray = self.grays[index]
                width_ratio = max(
                    crop.width / max(1, crop.height)
                    for crop in (self.crops[index], *self.alternatives[index])
                    if crop.height <= self.crops[index].height * 1.4
                )
                votes = Counter()
                for scale in (1, 1.5, 2, 3):
                    resized = (
                        gray
                        if scale == 1
                        else gray.resize(
                            (
                                max(1, round(gray.width * scale)),
                                max(1, round(gray.height * scale)),
                            ),
                            Image.Resampling.BICUBIC,
                        )
                    )
                    for level in (140, 160, 180, 200, 220, 240):
                        binary = resized.point(
                            lambda pixel, threshold=level: (
                                255 if pixel >= threshold else 0
                            )
                        )
                        result = number(binary)
                        if (
                            result is not None
                            and len(result.lstrip("-")) * 1.15 >= width_ratio
                        ):
                            votes[result] += 1
                ranked = votes.most_common(2)
                if (
                    ranked
                    and ranked[0][1] >= 3
                    and (len(ranked) == 1 or ranked[0][1] >= ranked[1][1] + 2)
                ):
                    values[index] = ranked[0][0]
        return values

    def model_image(self, indices, operations=None):
        operations = operations or {}
        crops = []
        for index in indices:
            primary = operations.get(index, self.crops[index])
            gray = self.grays[index] if self.grays else None
            cell_index = index - len(self.fields)
            if cell_index >= 0 and self.operation_grays:
                gray = self.operation_grays[cell_index]
            if gray is None or not self.photographed:
                crops.append(primary)
                continue
            gray = ImageOps.autocontrast(gray)
            height = max(24, primary.height, gray.height)
            views = []
            for crop in (gray, primary):
                crop = crop.crop(crop.getbbox())
                if crop.width and crop.height:
                    views.append(
                        crop.resize(
                            (max(1, round(crop.width * height / crop.height)), height),
                            Image.Resampling.BICUBIC,
                        )
                    )
            width = sum(view.width for view in views) + 10
            canvas = Image.new("L", (width, height))
            x = 0
            for view in views:
                canvas.paste(view, (x, 0))
                x += view.width + 10
            crops.append(canvas)
        return encode_crops(crops)

    @property
    def count(self):
        return len(self.fields) + len(self.cells)

    def transcribed(self, values):
        if not isinstance(values, list) or len(values) != self.count:
            raise ValueError("面板数字未读完整，请重新发送清晰截图。")
        rows = [{"index": i, "a": "+0", "b": "+0"} for i in range(1, 9)]
        uncertain = []
        for (index, column, operator), number in zip(
            self.cells, values[len(self.fields) :], strict=True
        ):
            if (
                operator is None
                or not isinstance(number, str)
                or not number.isdecimal()
            ):
                uncertain.append(f"row_{index}_{column}")
                rows[index - 1][column] = "?"
            else:
                rows[index - 1][column] = operator + number
        numbers = dict.fromkeys(("initial", "target_a", "target_b"))
        numbers.update(zip(self.fields, values[: len(self.fields)], strict=True))
        if numbers["initial"] is None:
            left, right = numbers.get("bottom_a"), numbers.get("bottom_b")
            visible = [
                value
                for value in (left, right)
                if isinstance(value, str) and value.lstrip("-").isdecimal()
            ]
            if visible and len(set(visible)) == 1:
                numbers["initial"] = visible[0]
        return {
            "is_panel": True,
            **numbers,
            "rows": rows,
            "uncertain": uncertain,
        }


def image_is_blank(encoded):
    try:
        with Image.open(BytesIO(base64.b64decode(encoded, validate=True))) as image:
            extrema = image.convert("RGB").getextrema()
            return all(high - low <= 6 for low, high in extrema)
    except (ValueError, OSError, Image.DecompressionBombError):
        return False


def _components(mask, *, max_height=None, max_width=None, min_height=2):
    width, height = mask.size
    pixels = mask.tobytes()
    parents, bounds, areas = [], [], []
    previous = []

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for y in range(height):
        current = []
        offset, limit = y * width, (y + 1) * width
        start = pixels.find(b"\xff", offset, limit)
        cursor = 0
        while start >= 0:
            end = pixels.find(b"\x00", start, limit)
            if end < 0:
                end = limit
            left, right = start - offset, end - offset
            node = len(parents)
            if node >= 100000:
                return []
            parents.append(node)
            bounds.append((left, y, right, y + 1))
            areas.append(right - left)
            while cursor < len(previous) and previous[cursor][1] < left:
                cursor += 1
            index = cursor
            while index < len(previous) and previous[index][0] <= right:
                other = root(previous[index][2])
                if other != node:
                    a, b = bounds[node], bounds[other]
                    bounds[node] = (
                        min(a[0], b[0]),
                        min(a[1], b[1]),
                        max(a[2], b[2]),
                        max(a[3], b[3]),
                    )
                    areas[node] += areas[other]
                    parents[other] = node
                index += 1
            current.append((left, right, node))
            start = pixels.find(b"\xff", end, limit)
        previous = current
    return [
        box
        for index, box in enumerate(bounds)
        if parents[index] == index
        and areas[index] >= 3
        and min_height <= box[3] - box[1] <= (max_height or max(28, height * 0.035))
        and box[2] - box[0] - 1 < (max_width or width * 0.07)
    ]


def _green_mask(image, *, relaxed=False):
    red, green, blue = image.split()
    if image.info.get("bunker_white"):
        return ImageChops.darker(
            green.point(lambda value: 255 if value >= 180 else 0),
            ImageChops.darker(
                ImageChops.subtract(red, green).point(
                    lambda value: 255 if value <= 12 else 0
                ),
                ImageChops.subtract(green, blue).point(
                    lambda value: 255 if value <= 55 else 0
                ),
            ),
        )
    difference = ImageChops.darker(
        ImageChops.subtract(green, red), ImageChops.subtract(green, blue)
    )
    return ImageChops.darker(
        difference.point(lambda value: 255 if value >= (4 if relaxed else 9) else 0),
        green.point(lambda value: 255 if value >= (60 if relaxed else 85) else 0),
    )


def _lamp_mask(image, *, relaxed=False, tolerance=6, minimum=180):
    relaxed = relaxed or image.info.get("bunker_photo", False)
    red, green, blue = image.split()
    if relaxed:
        return ImageChops.darker(
            red.point(lambda value: 255 if value >= minimum else 0),
            ImageChops.darker(
                ImageChops.subtract(green, red).point(
                    lambda value: 255 if value <= tolerance else 0
                ),
                ImageChops.subtract(blue, red).point(
                    lambda value: 255 if value <= 35 else 0
                ),
            ),
        )
    levels = ImageChops.darker(
        ImageChops.darker(
            red.point(lambda value: 255 if value >= 190 else 0),
            green.point(lambda value: 255 if value >= 130 else 0),
        ),
        blue.point(lambda value: 255 if value >= 120 else 0),
    )
    return ImageChops.darker(
        levels,
        ImageChops.darker(
            ImageChops.subtract(red, green).point(
                lambda value: 255 if value >= 10 else 0
            ),
            ImageChops.subtract(red, blue).point(
                lambda value: 255 if value >= 5 else 0
            ),
        ),
    )


def _mask_extrema(mask, size, *, minimum):
    """Apply a square min/max mask without Pillow's version-sensitive rank filter."""
    combine = ImageChops.darker if minimum else ImageChops.lighter
    radius = size // 2
    result = mask
    for horizontal in (True, False):
        source = result
        for displacement in range(-radius, radius + 1):
            if displacement == 0:
                continue
            shifted = Image.new("L", source.size, 255 if minimum else 0)
            shifted.paste(
                source, (displacement, 0) if horizontal else (0, displacement)
            )
            result = combine(result, shifted)
    return result


def _photo_lamps(image, *, tolerance=6, opening=None, minimum=180):
    mask = _lamp_mask(image, relaxed=True, tolerance=tolerance, minimum=minimum)
    opening = opening or (5 if min(image.size) >= 500 else 3)
    mask = _mask_extrema(mask, opening, minimum=True)
    mask = _mask_extrema(mask, opening, minimum=False)
    mask = _mask_extrema(mask, 3, minimum=False)
    mask = _mask_extrema(mask, 3, minimum=True)
    return [
        box
        for box in _components(mask, max_height=image.height * 0.065)
        if 0.22 < (box[2] - box[0]) / (box[3] - box[1]) < 0.85
        and image.height * 0.017 < box[3] - box[1] < image.height * 0.055
    ]


def _white_photo_text(image):
    left, right, top, pitch, _ = image.info["bunker_grid"]
    colored = bright = 0
    for row in range(8):
        y = top + pitch * (row - 0.4)
        crop = image.crop(
            (
                round(left - pitch * 0.65),
                round(y - pitch * 0.12),
                round(right + pitch * 0.75),
                round(y + pitch * 0.12),
            )
        )
        light = crop.getchannel("G").point(lambda value: 255 if value >= 170 else 0)
        bright += light.histogram()[255]
        colored += ImageChops.darker(_green_mask(crop), light).histogram()[255]
    return bright > 0 and colored / bright < 0.35


def _tilt(mask, components=None):
    boxes = [
        c
        for c in (_components(mask) if components is None else components)
        if c[3] - c[1] >= 6 and 0.3 < (c[2] - c[0]) / (c[3] - c[1]) < 1.5
    ]
    if len(boxes) > 200:
        return 0
    boxes.sort(key=lambda c: (c[0] + c[2]) / 2)
    slopes = []
    for index, a in enumerate(boxes):
        for b in boxes[index + 1 :]:
            dx = (b[0] + b[2] - a[0] - a[2]) / 2
            dy = (b[1] + b[3] - a[1] - a[3]) / 2
            height = (a[3] - a[1] + b[3] - b[1]) / 2
            if (
                height * 0.6 < dx < height * 4
                and abs(dy) < dx * 0.14
                and abs((b[3] - b[1]) - (a[3] - a[1])) < height * 0.25
            ):
                slopes.append((dy / dx, dx))
    if len(slopes) < 5:
        return 0
    return degrees(
        atan(
            sum(value * weight for value, weight in slopes)
            / sum(weight for _, weight in slopes)
        )
    )


def _trim_frame(image):
    background = Image.new("RGB", image.size, image.getpixel((0, 0)))
    difference = (
        ImageChops.difference(image, background)
        .convert("L")
        .point(lambda value: 255 if value > 5 else 0)
    )
    box = difference.getbbox()
    if (
        box
        and box[0] >= 3
        and box[1] >= 3
        and image.width - box[2] >= 3
        and image.height - box[3] >= 3
        and box[2] - box[0] > 150
        and box[3] - box[1] > 300
    ):
        return image.crop(box)
    return image


def _lamp_grid(image, columns, font, text_ys):
    left = max(0, int(columns[0]["left"] - font))
    right = min(image.width, int(columns[1]["left"] + font))
    crop = image.crop((left, 0, right, image.height))
    light = _lamp_mask(crop)
    mask = Image.new("L", image.size)
    mask.paste(light, (left, 0))
    lamps = [
        c
        for c in _components(mask, max_height=font * 3.5)
        if font * 1.2 <= c[3] - c[1] <= font * 3.5
        and font * 0.3 <= c[2] - c[0] <= font * 1.6
    ]
    lanes = []
    for box in sorted(lamps, key=lambda c: (c[0] + c[2]) / 2):
        center = (box[0] + box[2]) / 2
        if not lanes or abs(center - lanes[-1][0]) > font * 0.7:
            lanes.append((center, []))
        lanes[-1][1].append((box[1] + box[3]) / 2)
    grids = []
    for _, ys in lanes:
        ys = sorted(ys)
        if len(ys) != 8:
            continue
        pitch = median(b - a for a, b in zip(ys, ys[1:]))
        if (
            pitch < font * 4
            or max(abs(y - ys[0] - index * pitch) for index, y in enumerate(ys))
            > font * 0.8
        ):
            continue
        offsets = [
            lamp - text
            for text in text_ys
            for lamp in ys
            if pitch * 0.2 < lamp - text < pitch * 0.65
        ]
        if len(offsets) < 2:
            continue
        y0 = ys[0] - median(offsets)
        matched = sum(
            0 <= round((y - y0) / pitch) < 8
            and abs(y - y0 - round((y - y0) / pitch) * pitch) < font * 0.75
            for y in text_ys
        )
        if matched >= min(4, len(text_ys)):
            points = [
                (round((y - y0) / pitch), y)
                for y in text_ys
                if 0 <= round((y - y0) / pitch) < 8
                and abs(y - y0 - round((y - y0) / pitch) * pitch) < font * 0.75
            ]
            mean_x = sum(x for x, _ in points) / len(points)
            mean_y = sum(y for _, y in points) / len(points)
            variance = sum((x - mean_x) ** 2 for x, _ in points)
            if variance:
                pitch = sum((x - mean_x) * (y - mean_y) for x, y in points) / variance
                y0 = mean_y - pitch * mean_x
            grids.append((matched, y0, pitch))
    if not grids:
        return None
    best = max(grids)
    if any(
        abs(other[1] - best[1]) > font or abs(other[2] - best[2]) > font * 0.3
        for other in grids
    ):
        return None
    return best[1], best[2], best[0]


def _display_bands(mask, components=None):
    width, height = mask.size
    bands = []
    for box in sorted(
        _components(mask) if components is None else components,
        key=lambda c: (c[0] + c[2]) / 2,
    ):
        if not bands or box[0] - bands[-1]["right"] > width * 0.018:
            bands.append({"left": box[0], "right": box[2], "boxes": []})
        bands[-1]["right"] = max(bands[-1]["right"], box[2])
        bands[-1]["boxes"].append(box)
    return bands


def _locate_layout(mask, image):
    bands = _display_bands(mask)
    if image.info.get("bunker_photo"):
        return _sparse_layout(mask, image, bands)
    layout = _layout(mask, image, bands)
    if layout is not None and layout[0][0].get("verified_rows"):
        return layout
    return _sparse_layout(mask, image, bands) or layout


def _layout(mask, image=None, bands=None):
    width, height = mask.size
    bands = _display_bands(mask) if bands is None else bands
    columns = [
        band
        for band in bands
        if len(band["boxes"]) >= 5
        and max(c[3] for c in band["boxes"]) - min(c[1] for c in band["boxes"])
        > height * 0.35
        and band["right"] - band["left"] < width * 0.18
    ]
    if len(columns) != 2:
        return None
    font_heights = [
        c[3] - c[1]
        for band in columns
        for c in band["boxes"]
        if c[3] - c[1] >= 3 and c[2] - c[0] >= (c[3] - c[1]) * 0.3
    ]
    if not font_heights:
        return None
    font = median(font_heights)
    ys = []
    for band in columns:
        for c in band["boxes"]:
            if 0.65 * font <= c[3] - c[1] <= 1.35 * font and c[2] - c[0] >= font * 0.3:
                y = (c[1] + c[3]) / 2
                if not any(abs(y - other) < font * 0.7 for other in ys):
                    ys.append(y)
    fits = []
    for y0 in ys:
        for y1 in ys:
            for n in range(1, 8):
                pitch = (y1 - y0) / n
                if not height * 0.035 <= pitch <= height * 0.13:
                    continue
                matched = [
                    y
                    for y in ys
                    if 0 <= round((y - y0) / pitch) < 8
                    and abs(y - (y0 + round((y - y0) / pitch) * pitch)) <= font * 0.65
                ]
                score = (
                    len(matched)
                    - sum(
                        abs(y - (y0 + round((y - y0) / pitch) * pitch)) / font
                        for y in matched
                    )
                    * 0.1
                )
                fits.append((score, y0, pitch, len(matched)))
    if not fits:
        return None
    _, y0, pitch, matched = max(fits)
    anchored = _lamp_grid(image, columns, font, ys) if image is not None else None
    if anchored is not None:
        y0, pitch, matched = anchored
    if matched < (2 if anchored else 5) or y0 + pitch * 7 > height - font:
        return None
    # A missing first/last row is ambiguous; leave such layouts to the full-image reader.
    if anchored is None and (
        not any(abs(y - y0) < font for y in ys)
        or not any(abs(y - y0 - pitch * 7) < font for y in ys)
    ):
        return None
    columns[0]["verified_rows"] = anchored is not None
    for column in columns:
        display_boxes = [
            c
            for c in column["boxes"]
            if c[3] - c[1] <= font * 1.4
            and any(
                abs((c[1] + c[3]) / 2 - y0 - pitch * row) < font * 0.7
                for row in range(8)
            )
        ]
        if not display_boxes:
            return None
        column["left"] = min(c[0] for c in display_boxes)
        column["right"] = max(c[2] for c in display_boxes)
    headers = _display_headers(bands, columns, y0, pitch, font, width)
    return (columns, y0, pitch, font, headers) if headers is not None else None


def _display_headers(bands, columns, y0, pitch, font, width):
    left = [
        b
        for b in bands
        if b["right"] < columns[0]["left"] - width * 0.12
        and sum(
            font * 1.3 < c[3] - c[1] < font * 3.2
            and c[2] - c[0] > font * 0.5
            and y0 + pitch * 2.7 < (c[1] + c[3]) / 2 < y0 + pitch * 5.2
            for c in b["boxes"]
        )
        >= 1
    ]
    right = [
        b
        for b in bands
        if b["left"] > columns[1]["right"] + width * 0.04
        and any(
            font * 1.3 < c[3] - c[1] < font * 3.2
            and y0 + pitch * 2.7 < (c[1] + c[3]) / 2 < y0 + pitch * 5.5
            for c in b["boxes"]
        )
    ]
    if len(left) > 1 or len(right) > 1:
        return None
    headers = []
    for band, expected in (
        (left[0] if left else None, 1),
        (right[0] if right else None, 2),
    ):
        if band is None:
            headers.extend([None] * expected)
            continue
        lines = []
        for c in sorted(band["boxes"], key=lambda c: c[1]):
            center = (c[1] + c[3]) / 2
            if not lines or abs(center - lines[-1][0]) > font:
                lines.append((center, []))
            lines[-1][1].append(c)
        boxes = [
            (
                min(c[0] for c in items),
                min(c[1] for c in items),
                max(c[2] for c in items),
                max(c[3] for c in items),
            )
            for _, items in lines
            if y0 < min(c[1] for c in items) < y0 + pitch * 6
        ]
        headers.extend(boxes if len(boxes) == expected else [None] * expected)
    if headers[0] is None:
        for column in columns:
            bottom = [
                c
                for c in column["boxes"]
                if font * 1.3 < c[3] - c[1] < font * 3
                and y0 + pitch * 7.8 < (c[1] + c[3]) / 2 < y0 + pitch * 9.5
                and c[2] - c[0] > font * 0.35
            ]
            if (
                bottom
                and max(c[3] for c in bottom) - min(c[1] for c in bottom) < font * 3
            ):
                headers.append(
                    (
                        min(c[0] for c in bottom),
                        min(c[1] for c in bottom),
                        max(c[2] for c in bottom),
                        max(c[3] for c in bottom),
                    )
                )
            else:
                headers.append(None)
    return headers


def _sparse_layout(mask, image, bands):
    """Find both eight-module lanes even when a whole display column is empty."""
    lights = _lamp_mask(image)
    boxes = (
        _photo_lamps(image)
        if image.info.get("bunker_photo")
        else [
            c
            for c in _components(lights, max_height=image.height * 0.06)
            if image.height * 0.01 <= c[3] - c[1] <= image.height * 0.055
            and 0.3 < (c[2] - c[0]) / (c[3] - c[1]) < 0.8
        ]
    )
    lanes = []
    for box in sorted(boxes, key=lambda c: (c[0] + c[2]) / 2):
        center = (box[0] + box[2]) / 2
        if not lanes or abs(center - lanes[-1][0]) > max(3, image.width * 0.006):
            lanes.append((center, []))
        lanes[-1][1].append(box)
    grids = []
    for center, items in lanes:
        if len(items) != 8:
            continue
        ys = sorted((c[1] + c[3]) / 2 for c in items)
        height = median(c[3] - c[1] for c in items)
        pitch = median(b - a for a, b in zip(ys, ys[1:]))
        if (
            2.7 < pitch / height < 4.5
            and max(abs(y - ys[0] - row * pitch) for row, y in enumerate(ys))
            < height * 0.3
        ):
            grids.append((center, ys[0], pitch, height))
    pairs = [
        (a, b)
        for index, a in enumerate(grids)
        for b in grids[index + 1 :]
        if a[2] * 0.35 < b[0] - a[0] < a[2] * 1.1
        and abs(a[1] - b[1]) < a[3] * 0.4
        and abs(a[2] - b[2]) < a[2] * 0.05
    ]
    known_grid = image.info.get("bunker_grid")
    if len(pairs) != 1 and known_grid is not None:
        left, right, top, spacing, lamp_height = known_grid
        pairs = [
            ((left, top, spacing, lamp_height), (right, top, spacing, lamp_height))
        ]
    if len(pairs) != 1:
        return None
    a, b = pairs[0]
    pitch = (a[2] + b[2]) / 2
    font = (a[3] + b[3]) * 0.24
    y0 = (a[1] + b[1]) / 2 - pitch * 0.4
    columns = [
        {
            "left": round(a[0] - pitch * 0.56),
            "right": round(a[0] - font * 0.2),
            "boxes": [],
            "verified_rows": True,
        },
        {
            "left": round(b[0] + font * 0.4),
            "right": round(b[0] + pitch * 0.63),
            "boxes": [],
        },
    ]
    for column in columns:
        column["boxes"] = [
            box
            for band in bands
            for box in band["boxes"]
            if column["left"] - font <= (box[0] + box[2]) / 2 <= column["right"] + font
        ]
    headers = _display_headers(bands, columns, y0, pitch, font, image.width)
    if image.info.get("bunker_white"):
        headers = _photo_headers(image, a[0], b[0], y0, pitch, font, headers)
    return (columns, y0, pitch, font, headers) if headers is not None else None


def _photo_headers(image, left, right, y0, pitch, font, fallback):
    def read_displays(x0, x1, count, level):
        box = (
            max(0, round(x0)),
            max(0, round(y0 + pitch * 2.7)),
            min(image.width, round(x1)),
            min(image.height, round(y0 + pitch * 5.5)),
        )
        gray = image.getchannel("G").crop(box)
        crop = gray.point(lambda value: 255 if value >= level else 0)
        glyphs = [
            c
            for c in _components(crop, max_height=font * 3.5, max_width=font * 2)
            if font * 1.25 < c[3] - c[1] < font * 3.5
            and 0.2 < (c[2] - c[0]) / (c[3] - c[1]) < 1.2
        ]
        words = {}
        for first in glyphs:
            run = [first]
            while len(run) < 6:
                previous = run[-1]
                following = [
                    candidate
                    for candidate in glyphs
                    if 0 <= candidate[0] - previous[2] <= font * 0.75
                    and abs((candidate[1] + candidate[3] - first[1] - first[3]) / 2)
                    <= font * 0.35
                    and abs(candidate[3] - candidate[1] - first[3] + first[1])
                    <= font * 0.45
                ]
                if not following:
                    break
                run.append(min(following, key=lambda c: c[0]))
            if not 2 <= len(run) <= 5:
                continue
            bounds = (
                min(c[0] for c in run),
                min(c[1] for c in run),
                max(c[2] for c in run),
                max(c[3] for c in run),
            )
            if not (
                1 < bounds[0]
                and bounds[2] < crop.width - 2
                and bounds[2] - bounds[0] < font * 7
            ):
                continue
            value = read_number(crop.crop(bounds), photo=True)
            words[bounds] = (50 if value is not None else 0) + len(run)
        windows = set()
        thresholds = (
            ()
            if sum(score >= 50 for score in words.values()) >= count
            else (90, 120, 150, 180)
        )
        for threshold in thresholds:
            windows.update(
                frame
                for frame in _components(
                    gray.point(lambda pixel: 255 if pixel < threshold else 0),
                    max_height=font * 5,
                    max_width=font * 15,
                )
                if font * 1.7 < frame[3] - frame[1] < font * 4.5
                and 1.25 < (frame[2] - frame[0]) / (frame[3] - frame[1]) < 4.5
                and frame[0] > 1
                and frame[1] > 1
                and frame[2] < gray.width - 1
                and frame[3] < gray.height - 1
            )
        for a, b, c, d in windows:
            inset = max(2, round(font * 0.3))
            inner = (a + inset, b + inset, c - inset, d - inset)
            binary = crop.crop(inner)
            letters = [
                region
                for region in _components(
                    binary, max_height=font * 2.8, max_width=font * 7
                )
                if font < region[3] - region[1] < font * 2.8
                and region[2] - region[0] > font * 0.3
            ]
            if not letters:
                continue
            ink_ratio = binary.histogram()[255] / max(1, binary.width * binary.height)
            heights = [p[3] - p[1] for p in letters]
            centers = [(p[1] + p[3]) / 2 for p in letters]
            if (
                not 0.03 < ink_ratio < 0.3
                or max(heights) > min(heights) * 1.25
                or max(centers) - min(centers) > font * 0.35
            ):
                continue
            bounds = (
                min(p[0] for p in letters),
                min(p[1] for p in letters),
                max(p[2] for p in letters),
                max(p[3] for p in letters),
            )
            value = read_number(binary.crop(bounds), photo=True)
            if (value is not None and 1 <= len(value.lstrip("-")) <= 5) or (
                2 <= len(letters) <= 5
                and max(p[3] for p in letters) - min(p[1] for p in letters) < font * 2.5
            ):
                position = tuple(v + inner[index % 2] for index, v in enumerate(bounds))
                words[position] = (
                    60 + len(value) if value is not None else 20 + len(letters)
                )
        if count == 2:
            pairs = [
                (score + other_score, first, second)
                for first, score in words.items()
                for second, other_score in words.items()
                if pitch * 0.45
                < (second[1] + second[3] - first[1] - first[3]) / 2
                < pitch
                and abs(first[0] - second[0]) < font * 0.6
                and abs(first[2] - second[2]) < font * 1.5
                and abs(first[3] - first[1] - second[3] + second[1]) < font * 0.65
            ]
            if not pairs:
                return [None, None]
            _, *selected = max(pairs)
        else:
            if not words:
                return [None]
            best = max(
                words,
                key=lambda bounds: (
                    words[bounds],
                    -abs((bounds[1] + bounds[3]) / 2 + box[1] - y0 - pitch * 3.6),
                ),
            )
            selected = [best]
        return [
            (a + box[0], b + box[1], c + box[0], d + box[1]) for a, b, c, d in selected
        ]

    def displays(x0, x1, count):
        primary = read_displays(x0, x1, count, 205)
        if all(box is not None for box in primary):
            return primary
        candidates = [
            primary,
            *[read_displays(x0, x1, count, level) for level in (180, 225, 155)],
        ]
        valid = [boxes for boxes in candidates if all(box is not None for box in boxes)]
        for boxes in valid:
            agreeing = sum(
                all(
                    abs((a[0] + a[2] - b[0] - b[2]) / 2) < font * 0.6
                    and abs((a[1] + a[3] - b[1] - b[3]) / 2) < font * 0.6
                    for a, b in zip(boxes, other, strict=True)
                )
                for other in valid
            )
            if agreeing >= 2:
                return boxes
        return primary

    initial = displays(left - pitch * 10, left - pitch * 4, 1)
    targets = displays(right + pitch * 1.3, right + pitch * 4.5, 2)
    headers = [*initial, *targets]
    if initial[0] is None and fallback is not None:
        headers.extend(fallback[3:])
    return headers


def _split_operation(cell, font, *, photo=False):
    occupied = [
        cell.crop((x, 0, x + 1, cell.height)).getbbox() is not None
        for x in range(cell.width)
    ]
    end = next((i for i, value in enumerate(occupied) if not value), cell.width)
    if end == cell.width:
        return None, cell
    glyph = cell.crop((0, 0, end, cell.height))
    glyph = glyph.crop(glyph.getbbox())
    digits = cell.crop((end, 0, cell.width, cell.height))
    if not digits.getbbox() or glyph.width > font * 0.95:
        return None, cell
    bounds = digits.getbbox()
    digits = digits.crop(bounds)
    digits.info["source_box"] = (bounds[0] + end, bounds[1], bounds[2] + end, bounds[3])
    native = read_symbol(glyph, photo=photo)
    if native is not None:
        return native, digits
    ratio = glyph.height / glyph.width
    if ratio > 1.25:
        points = glyph.load()
        centers = [
            sum(x for x in range(glyph.width) if points[x, y])
            / max(1, sum(bool(points[x, y]) for x in range(glyph.width)))
            for y in range(glyph.height)
        ]
        if centers[0] - centers[-1] > glyph.width * 0.3:
            return "/", digits
    if ratio < 0.45 and glyph.height < font * 0.35:
        return "-", digits
    # Do not infer '+' or '*' from blob width when the glyph matcher is uncertain.
    return None, digits


def prepare_panel_image(encoded: str, *, photo=False) -> PanelImage | None:
    try:
        raw = base64.b64decode(encoded, validate=True)
        with Image.open(BytesIO(raw)) as original:
            if original.width * original.height > 24000000:
                return None
            detail = _trim_frame(ImageOps.exif_transpose(original).convert("RGB"))
            detail.thumbnail((4096, 4096))
            image = detail.copy()
            image.thumbnail((1280, 1600))
        if photo:
            photo_source = detail
            ratio_x, ratio_y = detail.width / image.width, detail.height / image.height
            lamps = [
                tuple(
                    round(value * (ratio_x if i % 2 == 0 else ratio_y))
                    for i, value in enumerate(box)
                )
                for box in _components(
                    _lamp_mask(image), max_height=image.height * 0.065
                )
            ]
            detail = rectify_photo(detail, lamps)
            if detail is None:
                lamps = [
                    tuple(
                        round(value * (ratio_x if i % 2 == 0 else ratio_y))
                        for i, value in enumerate(box)
                    )
                    for box in _photo_lamps(image)
                ]
                detail = rectify_photo(photo_source, lamps)
                if detail is None:
                    for tolerance, opening, minimum in (
                        (12, 5, 180),
                        (12, 3, 180),
                        (20, 5, 180),
                        (6, None, 200),
                        (6, None, 220),
                    ):
                        lamps = [
                            tuple(
                                round(value * (ratio_x if i % 2 == 0 else ratio_y))
                                for i, value in enumerate(box)
                            )
                            for box in _photo_lamps(
                                image,
                                tolerance=tolerance,
                                opening=opening,
                                minimum=minimum,
                            )
                        ]
                        detail = rectify_photo(photo_source, lamps)
                        if detail is not None:
                            break
                    if detail is None:
                        return None
            detail.info["bunker_photo"] = True
            detail.info["bunker_white"] = _white_photo_text(detail)
            image = detail.copy()
            image.thumbnail((1280, 1600))
            sx, sy = image.width / detail.width, image.height / detail.height
            left, right, top, spacing, lamp_height = detail.info["bunker_grid"]
            image.info["bunker_grid"] = (
                left * sx,
                right * sx,
                top * sy,
                spacing * sy,
                lamp_height * sy,
            )
        mask = _green_mask(image)
        # Avoid scanning arbitrary mostly-green photos as connected components.
        if not 0.0001 < mask.histogram()[255] / (mask.width * mask.height) < 0.08:
            sparse = _sparse_layout(mask, image, _display_bands(mask))
            if sparse is None:
                return None
        tilt = 0 if photo else _tilt(mask)
        orientation_source = image
        orientation_detail = detail
        if 0.9 < abs(tilt) < 6:
            image = image.rotate(tilt, resample=Image.Resampling.BICUBIC, expand=True)
            detail = detail.rotate(tilt, resample=Image.Resampling.BICUBIC, expand=True)
            mask = _green_mask(image)
        layout = _locate_layout(mask, image)
        if layout is None:
            mask = _green_mask(image, relaxed=True)
            if 0.0001 < mask.histogram()[255] / (mask.width * mask.height) < 0.08:
                layout = _locate_layout(mask, image)
        if layout is None:
            brighter = ImageEnhance.Brightness(image).enhance(1.6)
            candidate = _green_mask(brighter)
            if (
                0.0001
                < candidate.histogram()[255] / (candidate.width * candidate.height)
                < 0.08
            ):
                recovered = _locate_layout(candidate, brighter)
                if recovered is not None:
                    image, mask, layout = brighter, candidate, recovered
                    detail = ImageEnhance.Brightness(detail).enhance(1.6)
        if not photo and image.width < 1100 and (layout is None or layout[3] < 6):
            enlarged = image.resize(
                (image.width * 2, image.height * 2), Image.Resampling.BICUBIC
            )
            candidate = _green_mask(enlarged)
            recovered = _locate_layout(candidate, enlarged)
            if recovered is not None and recovered[0][0].get("verified_rows"):
                image, mask, layout = enlarged, candidate, recovered
        if layout is None or not layout[0][0].get("verified_rows"):
            for orientation in (
                Image.Transpose.ROTATE_90,
                Image.Transpose.ROTATE_270,
                Image.Transpose.ROTATE_180,
            ):
                rotated = orientation_source.transpose(orientation)
                rotated.thumbnail((1280, 1600))
                candidate = _green_mask(rotated)
                if (
                    not 0.0001
                    < candidate.histogram()[255] / (candidate.width * candidate.height)
                    < 0.08
                ):
                    continue
                recovered = _locate_layout(candidate, rotated)
                if recovered is not None and recovered[0][0].get("verified_rows"):
                    image, mask, layout = rotated, candidate, recovered
                    detail = orientation_detail.transpose(orientation)
                    break
        if layout is None:
            return None
        columns, y0, pitch, font, headers = layout
        # Layout uses a small preview; text is always cropped from retained source pixels.
        scale_x, scale_y = detail.width / image.width, detail.height / image.height

        def native_box(box):
            return (
                round(box[0] * scale_x),
                round(box[1] * scale_y),
                round(box[2] * scale_x),
                round(box[3] * scale_y),
            )

        green = detail.getchannel("G")
        preview_green = image.getchannel("G")
        preview_font = font
        font *= scale_y
        washed = detail.info.get("bunker_white", False)
        levels = (170, 190, 220, 240) if washed else (80, 100, 150, 180)
        primary = 205 if washed else 120
        exposure = 1
        if washed:
            peaks = [
                green.crop(native_box(box)).getextrema()[1]
                for box in headers
                if box is not None
            ]
            exposure = min(1, max(peaks, default=255) / 245)
            primary = max(120, round(primary * exposure))
            levels = tuple(max(100, round(level * exposure)) for level in levels)
        preview_levels = (*levels[:2], primary, *levels[2:])
        fields = tuple(
            key
            for key, box in zip(
                ("initial", "target_a", "target_b", "bottom_a", "bottom_b")[
                    : len(headers)
                ],
                headers,
                strict=True,
            )
            if box is not None
        )
        crops = [
            green.crop(native_box(box)).point(
                lambda value: 255 if value >= primary else 0
            )
            for box in headers
            if box is not None
        ]
        grays = [green.crop(native_box(box)) for box in headers if box is not None]
        alternatives = [
            tuple(
                green.crop(native_box(box)).point(
                    lambda value, limit=level: 255 if value >= limit else 0
                )
                for level in levels
            )
            for box in headers
            if box is not None
        ]
        if abs(scale_y - 1) > 0.1:
            for index, box in enumerate(box for box in headers if box is not None):
                alternatives[index] += tuple(
                    preview_green.crop(box).point(
                        lambda value, limit=level: 255 if value >= limit else 0
                    )
                    for level in preview_levels
                )
        cells = []
        operations = []
        operation_grays = []
        for index in range(8):
            for column, band in zip(("a", "b"), columns, strict=True):
                box = (
                    band["left"]
                    - (preview_font * 0.9 if washed and column == "b" else 0),
                    round(y0 + pitch * index - font / scale_y * 0.85),
                    band["right"] + 2,
                    round(y0 + pitch * index + font / scale_y * 0.85),
                )
                preview_box = box
                box = native_box(box)
                original_cell = detail.crop(box)
                presence = _green_mask(original_cell, relaxed=True)
                cell_green = green.crop(box)
                cell = cell_green.point(lambda value: 255 if value >= primary else 0)
                no_color = not presence.getbbox()
                if no_color and not cell.getbbox():
                    continue
                if not cell.getbbox():
                    cell = presence
                if photo:
                    clean = Image.new("L", cell.size)
                    text_height = False
                    for region in _components(
                        cell,
                        max_height=cell.height,
                        max_width=cell.width + 1,
                        min_height=1,
                    ):
                        glyph = cell.crop(region)
                        if not washed or (
                            glyph.histogram()[255] >= max(3, font * 0.6)
                            and glyph.height <= font * 1.4
                        ):
                            clean.paste(glyph, region)
                            text_height |= glyph.height >= font * 0.6
                    cell = clean
                    if washed and not text_height:
                        continue
                    if (
                        not cell.getbbox()
                        or cell.getbbox()[3] - cell.getbbox()[1] < font * 0.4
                    ):
                        continue
                    bounds = cell.getbbox()
                    if (
                        washed
                        and bounds[2] - bounds[0] < font * 0.7
                        and bounds[3] - bounds[1] < font * 0.6
                    ):
                        continue
                cell_bounds = cell.getbbox()
                cell = cell.crop(cell_bounds)
                operator, digits = _split_operation(cell, font, photo=washed)
                if photo and operator is None:
                    edge = next(
                        (
                            x
                            for x in range(cell.width)
                            if not cell.crop((x, 0, x + 1, cell.height)).getbbox()
                        ),
                        cell.width,
                    )
                    glyph = cell.crop((0, 0, edge, cell.height))
                    bounds = glyph.getbbox()
                    if (
                        bounds
                        and (bounds[2] - bounds[0]) >= (bounds[3] - bounds[1]) * 1.6
                        and bounds[3] - bounds[1] <= font * 0.5
                    ):
                        operator = "-"
                readings = [operator]
                for threshold in levels[:2]:
                    alternative = green.crop(box).point(
                        lambda value: 255 if value >= threshold else 0
                    )
                    if alternative.getbbox():
                        readings.append(
                            _split_operation(
                                alternative.crop(alternative.getbbox()),
                                font,
                                photo=washed,
                            )[0]
                        )
                preview_variants = []
                if abs(scale_y - 1) > 0.1:
                    for threshold in preview_levels:
                        alternative = preview_green.crop(preview_box).point(
                            lambda value, limit=threshold: 255 if value >= limit else 0
                        )
                        if alternative.getbbox():
                            preview_operator, preview_digits = _split_operation(
                                alternative.crop(alternative.getbbox()),
                                preview_font,
                                photo=washed,
                            )
                            readings.append(preview_operator)
                            preview_variants.append(preview_digits)
                votes = Counter(value for value in readings if value is not None)
                operator = (
                    votes.most_common(1)[0][0]
                    if votes and (len(votes) == 1 or votes.most_common(1)[0][1] >= 2)
                    else None
                )
                if washed and readings[0] is not None:
                    operator = readings[0]
                if washed and operator == "-" and ("+" in votes or exposure < 0.95):
                    operator = None
                if scale_y < 0.9:
                    native_votes = {
                        value for value in readings[:3] if value is not None
                    }
                    if (
                        not native_votes
                        or operator not in native_votes
                        or len(votes) > 1
                    ):
                        operator = None
                if no_color:
                    operator = None
                if washed and multiplication_module(detail, column, index):
                    operator = "*"
                elif (
                    washed
                    and operator in ("-", "*")
                    and dark_slot_module(detail, column, index)
                ):
                    operator = None
                if (
                    washed
                    and operator is None
                    and dark_slot_module(detail, column, index)
                ):
                    edge = next(
                        (
                            x
                            for x in range(cell.width)
                            if not cell.crop((x, 0, x + 1, cell.height)).getbbox()
                        ),
                        cell.width,
                    )
                    if (
                        read_symbol(
                            cell.crop((0, 0, edge, cell.height)),
                            photo=True,
                            additive=True,
                        )
                        == "+"
                    ):
                        operator = "+"
                cells.append((index + 1, column, operator))
                operations.append(cell)
                operation_grays.append(cell_green)
                crops.append(digits)
                bounds = digits.info.get("source_box", (0, 0, cell.width, cell.height))
                grays.append(
                    cell_green.crop(
                        (
                            cell_bounds[0] + bounds[0],
                            cell_bounds[1] + bounds[1],
                            cell_bounds[0] + bounds[2],
                            cell_bounds[1] + bounds[3],
                        )
                    )
                )
                variants = []
                for level in levels:
                    variant = green.crop(box).point(
                        lambda value, limit=level: 255 if value >= limit else 0
                    )
                    if variant.getbbox():
                        variants.append(
                            _split_operation(
                                variant.crop(variant.getbbox()), font, photo=washed
                            )[1]
                        )
                variants.extend(preview_variants)
                alternatives.append(tuple(variants))
        return PanelImage(
            encode_crops(crops),
            cells,
            fields,
            tuple(crops),
            tuple(alternatives),
            bool(columns[0].get("verified_rows")),
            tuple(operations),
            washed,
            tuple(grays),
            tuple(operation_grays),
        )
    except (ValueError, OSError, Image.DecompressionBombError):
        return None


def encode_crops(crops):
    canvas = Image.new("RGB", (400, len(crops) * 65 + 10), "white")
    draw = ImageDraw.Draw(canvas)
    try:
        face = ImageFont.load_default(size=24)
    except TypeError:
        face = ImageFont.load_default()
    for index, crop in enumerate(crops):
        crop = crop.crop(crop.getbbox())
        scale = min(6, 48 / crop.height, 235 / crop.width)
        crop = crop.resize(
            (max(1, round(crop.width * scale)), max(1, round(crop.height * scale))),
            Image.Resampling.NEAREST,
        )
        draw.text((15, 10 + index * 65), f"{index + 1}:", fill="black", font=face)
        canvas.paste(ImageOps.invert(crop), (150, 10 + index * 65))
    output = BytesIO()
    canvas.save(output, format="PNG")
    return base64.b64encode(output.getvalue()).decode("ascii")
