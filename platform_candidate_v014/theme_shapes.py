"""Small anti-aliased tiles drawn pixel by pixel into tk.PhotoImage (no image files, no PIL).
Corners are blended into the known colour behind the widget, so no alpha channel is needed.
ttk stretches a tile as a 9-slice border image; that is how the dashboard gets rounded panels, fields and buttons."""
import tkinter as tk


def _rgb(colour):
    return tuple(int(colour[index:index + 2], 16) for index in (1, 3, 5))


def _mix(low, high, share):
    share = min(max(share, 0.0), 1.0)
    return tuple(low[index] + (high[index] - low[index]) * share for index in range(3))


def _image(root, rows):
    image = tk.PhotoImage(master=root, width=len(rows[0]), height=len(rows))
    image.put(' '.join('{' + ' '.join('#%02x%02x%02x' % tuple(round(part) for part in pixel) for pixel in row) + '}' for row in rows))
    return image


def _box_distance(x, y, width, height, radius):
    """Signed distance from a point to a rounded rectangle's edge (negative inside)."""
    dx = abs(x - width / 2) - (width / 2 - radius)
    dy = abs(y - height / 2) - (height / 2 - radius)
    outside = (max(dx, 0.0) ** 2 + max(dy, 0.0) ** 2) ** 0.5
    return outside + min(max(dx, dy), 0.0) - radius


def _segment_distance(x, y, start, end):
    (ax, ay), (bx, by) = start, end
    span = (bx - ax) ** 2 + (by - ay) ** 2
    along = 0.0 if not span else min(max(((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / span, 0.0), 1.0)
    return ((x - ax - along * (bx - ax)) ** 2 + (y - ay - along * (by - ay)) ** 2) ** 0.5


def tile(root, width, height, radius, fill, edge, back, line=1.0, strokes=(), ink=None, stroke=1.6, dot=None):
    """Rounded box: `fill` body with an `edge` outline `line` px wide on a `back` surround.
    `strokes` are line segments drawn in `ink` (check marks, chevrons); `dot` is (radius, colour) for a centred disc."""
    fill, edge, back = _rgb(fill), _rgb(edge), _rgb(back)
    ink = _rgb(ink) if ink else None
    rows = []
    for py in range(height):
        row = []
        for px in range(width):
            x, y = px + 0.5, py + 0.5
            distance = _box_distance(x, y, width, height, radius)
            pixel = _mix(_mix(back, edge, 0.5 - distance), fill, 0.5 - distance - line)
            if dot:
                reach = ((x - width / 2) ** 2 + (y - height / 2) ** 2) ** 0.5
                pixel = _mix(pixel, _rgb(dot[1]), 0.5 + dot[0] - reach)
            if strokes:
                nearest = min(_segment_distance(x, y, start, end) for start, end in strokes)
                pixel = _mix(pixel, ink, 0.5 + stroke / 2 - nearest)
            row.append(pixel)
        rows.append(row)
    return _image(root, rows)


def plain(root, width, height, colour):
    return _image(root, [[_rgb(colour)] * width for _ in range(height)])


CHECK = (((4.0, 8.4), (7.0, 11.2)), ((7.0, 11.2), (12.2, 5.2)))   # inside a 16 px box
CHEVRON = (((4.0, 6.5), (8.0, 10.5)), ((8.0, 10.5), (12.0, 6.5)))  # inside a 16 px box
