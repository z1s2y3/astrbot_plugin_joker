"""Bounded perspective correction using the panel's two eight-lamp columns."""

from __future__ import annotations

from math import hypot
from statistics import median

from PIL import Image, ImageChops, ImageStat


def dark_slot_module(image, column, row):
    """Recognize the dark square of an additive module without inferring its number."""
    grid = image.info.get("bunker_grid")
    if grid is None:
        return False
    left, right, top, pitch, _ = grid
    pixels = image.load()
    width, height = image.size
    x = left - pitch * 0.3 if column == "a" else right + pitch * 0.44
    y = top + pitch * row + pitch * 0.04
    radius = max(1, round(pitch * 0.06))
    for dx in (-0.06, 0, 0.06):
        for dy in (-0.06, 0, 0.06):
            cx, cy = round(x + dx * pitch), round(y + dy * pitch)
            values = [
                pixels[xx, yy][1]
                for yy in range(cy - radius, cy + radius + 1)
                for xx in range(cx - radius, cx + radius + 1)
                if 0 <= xx < width and 0 <= yy < height
            ]
            if (
                values
                and sum(values) < len(values) * 45
                and sum(value < 70 for value in values) > len(values) * 0.9
            ):
                return True
    return False


def multiplication_module(image, column, row):
    """Confirm a solid pale round button, distinct from rings, slots and resistors."""
    grid = image.info.get("bunker_grid")
    if grid is None:
        return False
    left, right, top, pitch, _ = grid
    x0 = left - pitch * 0.3 if column == "a" else right + pitch * 0.44
    y0 = top + pitch * row
    radius = pitch * 0.09
    extent = round(radius * 2.3)
    size = (extent * 2 + 1,) * 2
    inner_mask, outer_mask = Image.new("L", size), Image.new("L", size)
    distances = [
        x * x + y * y
        for y in range(-extent, extent + 1)
        for x in range(-extent, extent + 1)
    ]
    inner_mask.putdata([255 if d <= radius**2 else 0 for d in distances])
    outer_mask.putdata(
        [
            255 if (radius * 1.65) ** 2 <= d <= (radius * 2.3) ** 2 else 0
            for d in distances
        ]
    )
    for dy in (-0.1, -0.05, 0, 0.05, 0.1):
        for dx in (-0.08, 0, 0.08):
            cx, cy = round(x0 + dx * pitch), round(y0 + dy * pitch)
            box = (cx - extent, cy - extent, cx + extent + 1, cy + extent + 1)
            if (
                box[0] >= image.width
                or box[1] >= image.height
                or box[2] <= 0
                or box[3] <= 0
            ):
                continue
            red, green, blue = image.crop(box).split()
            valid = Image.new("L", size)
            valid.paste(
                255,
                (
                    max(0, -box[0]),
                    max(0, -box[1]),
                    min(size[0], image.width - box[0]),
                    min(size[1], image.height - box[1]),
                ),
            )
            inside = ImageChops.darker(inner_mask, valid)
            outside = ImageChops.darker(outer_mask, valid)
            count = inside.histogram()[255]
            if not count or not outside.getbbox():
                continue
            neutral = ImageChops.darker(
                green.point(lambda value: 255 if value >= 105 else 0),
                ImageChops.darker(
                    ImageChops.difference(green, red).point(
                        lambda value: 255 if value < 80 else 0
                    ),
                    ImageChops.difference(blue, green).point(
                        lambda value: 255 if value < 65 else 0
                    ),
                ),
            )
            if ImageChops.darker(neutral, inside).histogram()[255] < count * 0.85:
                continue
            stats = ImageStat.Stat(green, inside)
            if (
                stats.var[0] < 30**2
                and ImageStat.Stat(green, outside).mean[0] < stats.mean[0] * 0.72
            ):
                return True
    return False


def _coefficients(destination, source):
    rows = []
    for (x, y), (u, v) in zip(destination, source, strict=True):
        rows.extend(
            (
                [x, y, 1, 0, 0, 0, -u * x, -u * y, u],
                [0, 0, 0, x, y, 1, -v * x, -v * y, v],
            )
        )
    for index in range(8):
        pivot = max(range(index, 8), key=lambda row: abs(rows[row][index]))
        if abs(rows[pivot][index]) < 1e-8:
            return None
        rows[index], rows[pivot] = rows[pivot], rows[index]
        factor = rows[index][index]
        rows[index] = [value / factor for value in rows[index]]
        for other in range(8):
            if other != index:
                factor = rows[other][index]
                rows[other] = [
                    value - factor * pivot_value
                    for value, pivot_value in zip(rows[other], rows[index], strict=True)
                ]
    return tuple(row[-1] for row in rows)


def _lanes(boxes, size):
    height = size[1]
    centers = [
        ((a + c) / 2, (b + d) / 2, d - b)
        for a, b, c, d in boxes
        if height * 0.007 < d - b < height * 0.065 and 0.2 < (c - a) / (d - b) < 1.6
    ]
    if not 15 <= len(centers) <= 80:
        return []
    centers.sort(key=lambda point: point[1])
    lanes = {}
    for index, first in enumerate(centers):
        for last in centers[index + 6 :]:
            dx, dy = last[0] - first[0], last[1] - first[1]
            if dy < height * 0.16 or abs(dx) > dy * 0.6:
                continue
            span = (first[2] + last[2]) / 2
            if not 2.4 < dy / (7 * span) < 5.5:
                continue
            members = tuple(
                i
                for i, point in enumerate(centers)
                if first[1] - span * 0.3 <= point[1] <= last[1] + span * 0.3
                and abs(point[0] - first[0] - (point[1] - first[1]) * dx / dy)
                < span * 0.45
            )
            if len(members) not in (7, 8):
                continue
            points = [centers[i] for i in members]
            if len(points) == 7:
                locations = [round((point[1] - first[1]) * 7 / dy) for point in points]
                if len(set(locations)) != 7 or locations[0] != 0 or locations[-1] != 7:
                    continue
                missing = next(i for i in range(1, 7) if i not in locations)
                before, after = points[missing - 1], points[missing]
                if abs(after[1] - before[1] - 2 * dy / 7) > span * 0.4:
                    continue
                if any(
                    abs(point[1] - first[1] - location * dy / 7) > span * 0.4
                    for point, location in zip(points, locations, strict=True)
                ):
                    continue
                points.insert(
                    missing,
                    ((before[0] + after[0]) / 2, (before[1] + after[1]) / 2, -span),
                )
            gaps = [b[1] - a[1] for a, b in zip(points, points[1:])]
            pitch = median(gaps)
            if (
                min(gaps) < pitch * 0.65
                or max(gaps) > pitch * 1.4
                or max(abs(p[2]) for p in points) > min(abs(p[2]) for p in points) * 1.8
            ):
                continue
            lanes[members] = points
    return list(lanes.values())


def rectify_photo(image, boxes):
    """Return a rectified source image only for an unambiguous 16-lamp grid."""
    lanes = _lanes(boxes, image.size)
    pairs = []
    for index, first in enumerate(lanes):
        for second in lanes[index + 1 :]:
            if any(p[2] < 0 for p in first) and any(p[2] < 0 for p in second):
                continue
            left, right = sorted((first, second), key=lambda lane: lane[4][0])
            pitch = (left[-1][1] - left[0][1] + right[-1][1] - right[0][1]) / 14
            separation = median(b[0] - a[0] for a, b in zip(left, right, strict=True))
            if not pitch * 0.35 < separation < pitch * 1.5:
                continue
            if any(
                abs(a[1] - b[1]) > pitch * 0.7 for a, b in zip(left, right, strict=True)
            ):
                continue
            pairs.append((left, right))
    if len(pairs) != 1:
        return None
    left, right = pairs[0]
    pitch = (
        hypot(left[-1][0] - left[0][0], left[-1][1] - left[0][1])
        + hypot(right[-1][0] - right[0][0], right[-1][1] - right[0][1])
    ) / 14
    separation = (
        hypot(right[0][0] - left[0][0], right[0][1] - left[0][1])
        + hypot(right[-1][0] - left[-1][0], right[-1][1] - left[-1][1])
    ) / 2
    destination = (
        (pitch * 12, pitch * 1.5),
        (pitch * 12 + separation, pitch * 1.5),
        (pitch * 12 + separation, pitch * 8.5),
        (pitch * 12, pitch * 8.5),
    )
    source = (left[0][:2], right[0][:2], right[-1][:2], left[-1][:2])
    coefficients = _coefficients(destination, source)
    if coefficients is None:
        return None
    # Interior lamps validate the transform, independently of the four fitted corners.
    a, b, c, d, e, f, g, h = coefficients
    for column, lane in enumerate((left, right)):
        x = pitch * 12 + separation * column
        for index, (u, v, _) in enumerate(lane):
            y = pitch * (1.5 + index)
            denominator = g * x + h * y + 1
            if abs(denominator) < 0.05:
                return None
            if (
                hypot(
                    (a * x + b * y + c) / denominator - u,
                    (d * x + e * y + f) / denominator - v,
                )
                > pitch * 0.12
            ):
                return None
    size = (round(pitch * 16 + separation), round(pitch * 10))
    if min(size) < 80 or size[0] * size[1] > 18000000:
        return None
    # Avoid a horizon/pole inside the output image when extrapolating beyond the grid.
    denominators = [g * x + h * y + 1 for x in (0, size[0]) for y in (0, size[1])]
    if min(denominators) < 0.15:
        return None
    result = image.transform(
        size, Image.Transform.PERSPECTIVE, coefficients, Image.Resampling.BICUBIC
    )
    result.info["bunker_grid"] = (
        pitch * 12,
        pitch * 12 + separation,
        pitch * 1.5,
        pitch,
        median([p[2] for p in left + right if p[2] > 0]),
    )
    return result
