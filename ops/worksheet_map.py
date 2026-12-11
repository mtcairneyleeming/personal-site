"""The worksheet map, printed at the end of each worksheet so that the reMarkable export carries it.

The reMarkable's PDF export keeps each page's original content, including its text and the
exact colours of its vector paths, and draws the pen strokes after it. So a completed export
holds everything the importer needs:

- one or more pages after the writing pages print the whole map (prompt IDs, text and
  fingerprints, box and guide positions per page) as lines of compressed, base64-encoded text;
- the template lines are drawn only in TEMPLATE_COLORS, which no pen produces, so every other
  path on a writing page is ink.

Standard library only: worksheet generation (ReportLab) and import (PyMuPDF) both use it.
"""

import base64
import json
import re
import zlib

FORMAT = 2
# Every template line (writing box, baseline, capital rule, dashed x-height guide) uses one of
# these colours, and nothing else on the page does. reMarkable pens draw in other colours.
TEMPLATE_COLORS = {"box": "#a7abb3", "guide": "#b0b5c0"}
MAP_TEXT_COLOR = "#c9ccd2"
COLOR_TOLERANCE = 0.004  # about 1/255
TAG = "hwmap"
# Line i of n: hwmap<i>/<n>:<base64>~ . The ~ ends the line, since whitespace is ignored.
LINE = re.compile(rf"{TAG}(\d+)/(\d+):([A-Za-z0-9+/=]+)~")


class NoWorksheetMap(ValueError):
    """The PDF has no printed map, so it is not a worksheet of this format."""


def rgb(hex_color):
    return tuple(int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))


TEMPLATE_RGB = [rgb(color) for color in TEMPLATE_COLORS.values()]


def is_template_color(color):
    return color is not None and any(
        all(abs(a - b) <= COLOR_TOLERANCE for a, b in zip(color, template, strict=True))
        for template in TEMPLATE_RGB)


def encode(page_map):
    """The page map as one base64 string, to split over lines with map_lines."""
    data = json.dumps({"format": FORMAT, **page_map}, separators=(",", ":"), ensure_ascii=False)
    return base64.b64encode(zlib.compress(data.encode(), 9)).decode("ascii")


def map_lines(parts):
    """Number the parts of an encoded map as printable lines."""
    return [f"{TAG}{index}/{len(parts)}:{part}~" for index, part in enumerate(parts, 1)]


def decode(page_text):
    """The map printed on a page, from its extracted text, or None if it has none."""
    found = LINE.findall("".join(page_text.split()))
    if not found:
        return None
    total = int(found[0][1])
    parts = {int(index): part for index, count, part in found if int(count) == total}
    if len(found) != total or sorted(parts) != list(range(1, total + 1)):
        raise ValueError("the worksheet map printed on the page is incomplete")
    try:
        data = zlib.decompress(base64.b64decode("".join(parts[i] for i in range(1, total + 1))))
        page_map = json.loads(data)
    except (ValueError, zlib.error) as error:
        raise ValueError(f"cannot read the worksheet map printed on the page ({error})") from error
    if page_map.get("format") != FORMAT:
        raise ValueError(f"unknown worksheet map format {page_map.get('format')!r}")
    return page_map
