#!/usr/bin/env python3
# Run with `uv run ops/handwriting.py ...`: the dependencies for worksheets and import
# (ReportLab, PyMuPDF) are in pyproject.toml. `prepare` needs only the standard library.
"""Build and annotate the Hugo site, make worksheets, and import ink."""

import argparse
import json
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from math import isfinite
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent
# Only filled/ is kept in git: the reMarkable exports carry their own map.
WORKSPACE = SITE / "handwriting-worksheets"
PREVIEW_URL = "http://127.0.0.1:8321/"
MANIFEST = Path("handwriting/ink.json")
RM2_PAGE_SIZE = (1404 * 72 / 226, 1872 * 72 / 226)
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
SKIP = {"aside", "button", "code", "math", "pre", "script", "style", "svg", "table", "template"}
ENTITY = re.compile(r"&(?:#[xX][\da-fA-F]+|#\d+|[a-zA-Z][a-zA-Z0-9]*);")
BOUNDARY = re.compile(r"""[.!?]+[”’"')\]]*(?=\s|$)|[;:](?=\s)|\s[—–]\s""")
MARKER = re.compile(r'<span data-ink="[0-9a-f]{20}" data-ink-words="\d+:\d+"'
                    r'(?: data-ink-part="\d+/\d+")?>([^<]*)</span>')
ABBREVIATION = re.compile(r"(?:\b(?:[A-Z]|Dr|Mr|Mrs|Ms|Prof|vs|etc)|\b[ei]\.g)\.$")


def fingerprint(text):
    return sha256(text.encode()).hexdigest()


def normalize(text):
    return " ".join(text.split())


def passages(text, kind):
    """Yield character offsets for short writing prompts."""
    cuts = []
    if kind == "prose":
        for match in BOUNDARY.finditer(text):
            end = match.end()
            if not ABBREVIATION.search(text[:end]):
                cuts.append(end)
    start = 0
    for end in [*cuts, len(text)]:
        words = list(re.finditer(r"\S+", text[start:end]))
        while words:
            count = len(words)
            if kind == "prose" and count > 22:
                # Prefer a natural clause break to the fallback word limit.
                count = next((i for i in range(22, 7, -1)
                              if words[i - 1].group().endswith(",")), 18)
            yield start + words[0].start(), start + words[count - 1].end()
            words = words[count:]
        start = end


def decode_offsets(raw):
    """Keep HTML entities intact when mapping decoded text back into the file."""
    pieces = []
    offsets = [0]
    cursor = 0
    for match in ENTITY.finditer(raw):
        pieces.append(raw[cursor:match.start()])
        offsets.extend(range(cursor + 1, match.start() + 1))
        value = unescape(match.group())
        pieces.append(value)
        offsets.extend([match.start()] * (len(value) - 1) + [match.end()])
        cursor = match.end()
    pieces.append(raw[cursor:])
    offsets.extend(range(cursor + 1, len(raw) + 1))
    return "".join(pieces), offsets


@dataclass
class TextRun:
    offset: int
    text: str
    offsets: list[int]


@dataclass
class Block:
    kind: str
    scope: str
    runs: list[TextRun] = field(default_factory=list)
    skip: bool = False


class Page(HTMLParser):
    def __init__(self, source, route):
        super().__init__(convert_charrefs=False)
        self.route = route
        self.source = MARKER.sub(r"\1", source)
        self.lines = [0, *(match.end() for match in re.finditer("\n", self.source))]
        self.stack = []
        self.blocks = {}
        self.occurrences = Counter()
        self.entries = {}
        self.inserts = []
        self.text_end = 0
        self.feed(self.source)
        self.close()
        for block in self.blocks.values():
            if not block.skip:
                self.collect(block)

    def source_offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append((tag, dict(attrs), self.source_offset()))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.handle_text()

    def handle_entityref(self, name):
        self.handle_text()

    def handle_charref(self, name):
        self.handle_text()

    def handle_text(self):
        tags = {tag for tag, _, _ in self.stack}
        if "main" not in tags or tags & (SKIP - {"code", "math"}):
            return

        block = self.find_block()
        offset = self.source_offset()
        if block is None or offset < self.text_end:
            return
        end = self.source.find("<", offset)
        self.text_end = len(self.source) if end == -1 else end
        decoded, positions = decode_offsets(self.source[offset:self.text_end])
        if tags & {"code", "math"} or "$" in decoded or r"\(" in decoded or r"\[" in decoded:
            block.skip = True
        block.runs.append(TextRun(offset, decoded, positions))

    def find_block(self):
        for index in range(len(self.stack) - 1, 0, -1):
            tag, attrs, offset = self.stack[index]
            parent_classes = self.stack[index - 1][1].get("class", "").split()
            if tag in HEADINGS:
                kind = "heading"
            elif tag == "a" and "button" in attrs.get("class", "").split():
                kind = "button"
            elif tag == "p" or (tag == "span" and "profile_inner" in parent_classes):
                kind = "prose"
            else:
                continue
            if offset not in self.blocks:
                scope = next((attrs["data-ink-source"] for _, attrs, _ in reversed(self.stack)
                              if "data-ink-source" in attrs), self.route)
                self.blocks[offset] = Block(kind, scope)
            return self.blocks[offset]
        return None

    def collect(self, block):
        text = "".join(run.text for run in block.runs)
        for left, right in passages(text, block.kind):
            prompt = normalize(text[left:right])
            if not any(char.isalpha() for char in prompt):
                continue
            key = (block.scope, block.kind, prompt)
            self.occurrences[key] += 1
            identity = fingerprint("\0".join((*key, str(self.occurrences[key]))))[:20]
            if self.mark_runs(block.runs, text, left, right, identity):
                self.entries[identity] = {
                    "id": identity, "text": prompt, "fingerprint": fingerprint(prompt),
                    "source": block.scope, "kind": block.kind,
                }

    def mark_runs(self, runs, text, left, right, identity):
        """Wrap the prompt's words in markers, one per text run (HTML text node).

        Words inside one run share a marker. A word that crosses a tag boundary, such as
        `<a>arXiv:2605.26222</a>.`, gets a marker for each piece (data-ink-part="1/2", "2/2"):
        the browser shows the word's image in the first piece and hides the others.
        """
        words = list(re.finditer(r"\S+", text[left:right]))
        bounds = []  # (start, end) of each run in text
        start = 0
        for run in runs:
            bounds.append((start, start + len(run.text)))
            start += len(run.text)

        def wrap(run, lo, hi, attributes):
            self.inserts.extend([
                (run.offset + run.offsets[lo], f'<span data-ink="{identity}" {attributes}>'),
                (run.offset + run.offsets[hi], "</span>"),
            ])

        for run, (start, end) in zip(runs, bounds):
            # Pieces of words, in document order: whole words share one marker.
            pieces = []
            for index, word in enumerate(words):
                lo, hi = max(left + word.start(), start), min(left + word.end(), end)
                if lo >= hi:
                    continue
                whole = (lo, hi) == (left + word.start(), left + word.end())
                if whole and pieces and pieces[-1][0] == "whole":
                    pieces[-1][2] = index
                    pieces[-1][4] = hi
                elif whole:
                    pieces.append(["whole", index, index, lo, hi])
                else:
                    pieces.append(["part", index, index, lo, hi])
            for kind, first, last, lo, hi in pieces:
                if kind == "whole":
                    wrap(run, lo - start, hi - start, f'data-ink-words="{first}:{last + 1}"')
                    continue
                word = words[first]
                spans = [(a, b) for a, b in bounds
                         if max(left + word.start(), a) < min(left + word.end(), b)]
                number = spans.index((start, end)) + 1
                wrap(run, lo - start, hi - start,
                     f'data-ink-words="{first}:{first + 1}" data-ink-part="{number}/{len(spans)}"')
        return bool(words)

    def markup(self):
        output = []
        start = 0
        for position, tag in sorted(self.inserts, key=lambda pair: pair[0]):
            output.extend([self.source[start:position], tag])
            start = position
        output.append(self.source[start:])
        return "".join(output)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def build(public, base_url, handwriting=None):
    """Build the site with Hugo into public, replacing an earlier build there.

    handwriting, if given, overrides params.handwriting in config.yml for this build.
    """
    import os

    if public.exists() and any(public.iterdir()) and not (public / "index.html").is_file():
        raise ValueError(f"{public} is not empty and holds no earlier build, so it will not be cleaned")
    command = ["hugo", "build", "--cleanDestinationDir", "-d", str(public)]
    if base_url:
        command += ["--baseURL", base_url]
    env = dict(os.environ)
    if handwriting is not None:
        env["HUGO_PARAMS_HANDWRITING"] = str(handwriting).lower()
    if subprocess.run(command, cwd=SITE, env=env, check=False).returncode != 0:
        raise ValueError("Hugo build failed")


def prepare(public, catalog, base_url):
    local = public is None
    if local:
        public = WORKSPACE / "site"
        catalog = catalog or WORKSPACE / "catalog.json"
        base_url = base_url or PREVIEW_URL
    public = public.resolve()
    # The local preview is for the handwriting, so it is always on there.
    build(public, base_url, handwriting=True if local else None)
    paths = sorted(public.rglob("*.html"), key=lambda path: (path != public / "index.html", path))
    if not (public / "index.html").is_file():
        raise ValueError(f"No Hugo homepage found in {public}")
    if "js/handwriting.js" not in (public / "index.html").read_text(encoding="utf-8"):
        # params.handwriting is off: ship nothing of it.
        import shutil

        shutil.rmtree(public / MANIFEST.parent, ignore_errors=True)
        (public / "js" / "handwriting.js").unlink(missing_ok=True)
        print("Handwriting is off (params.handwriting in config.yml): built without it.")
        return
    entries = {}
    for path in paths:
        route = "/" + path.relative_to(public).as_posix().removesuffix("index.html")
        source = path.read_text(encoding="utf-8")
        page = Page(source, route)
        for identity, entry in page.entries.items():
            entries.setdefault(identity, {**entry, "pages": []})["pages"].append(route)
        marked = page.markup()
        if marked != source:
            path.write_text(marked, encoding="utf-8")
    manifest = public / MANIFEST
    if not manifest.exists():
        write_json(manifest, {"demo": False, "entries": {}})
    current = read_json(manifest)
    if catalog:
        for entry in entries.values():
            ink = current["entries"].get(entry["id"], {})
            same = ink.get("fingerprint") == entry["fingerprint"]
            # Words evicted for redrawing; words left blank on purpose are not.
            entry["redraw"] = [index for index, word in enumerate(ink.get("words", []))
                               if same and word.get("evicted")]
            entry["pending"] = current["demo"] or not same or bool(entry["redraw"])
        write_json(catalog, list(entries.values()))
    print(f"Prepared {len(paths)} HTML files and collected {len(entries)} writing prompts.")
    if local:
        print(f"Catalog: {catalog.relative_to(SITE)}\nPreview: uv run -m http.server 8321 "
              f"--bind 127.0.0.1 --directory {public.relative_to(SITE)}")


def new_worksheet_path(page):
    """handwriting-worksheets/blank/<date>-<page>.pdf, numbered rather than replacing one."""
    slug = "all" if page is None else re.sub(r"[^\w]+", "-", page).strip("-") or "home"
    stem = f"{date.today().isoformat()}-{slug}"
    path, number = WORKSPACE / "blank" / f"{stem}.pdf", 2
    while path.exists() or path.with_suffix(".json").exists():
        path, number = WORKSPACE / "blank" / f"{stem}-{number}.pdf", number + 1
    return path


def even_lines(text, min_width, max_width, split):
    """Split text into as few lines as fit max_width, with the lines as even as possible.

    Keeps the line count of a greedy split at max_width, then uses the narrowest width that
    still gives that count, so a prompt does not end on a lonely short line. min_width, the
    widest word, keeps words whole.
    """
    lines = split(text, max_width)
    low, high = min_width, max_width
    for _ in range(30):
        middle = (low + high) / 2
        if len(split(text, middle)) <= len(lines):
            high = middle
        else:
            low = middle
    return split(text, high)


def worksheet(catalog, output, page, limit, letter_height_mm, x_height_mm, text_height_mm,
              portrait):
    # Only worksheet generation needs this dependency. Hugo deployment uses stdlib.
    from reportlab.lib.units import mm
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfbase.pdfmetrics import getAscentDescent, stringWidth
    from reportlab.pdfgen import canvas

    from worksheet_map import MAP_TEXT_COLOR, TEMPLATE_COLORS, encode, map_lines

    for value in (letter_height_mm, x_height_mm, text_height_mm):
        if not isfinite(value) or value <= 0:
            raise ValueError("Letter, x- and text heights must be positive numbers of millimetres")
    if x_height_mm >= letter_height_mm:
        raise ValueError("The x-height must be smaller than the capital height")
    if catalog is None:
        # A fresh build, so prompts written since the last import are left out.
        prepare(None, None, None)
        catalog = WORKSPACE / "catalog.json"
    if output is None:
        output = new_worksheet_path(page)
    output.parent.mkdir(parents=True, exist_ok=True)
    entries = [entry for entry in read_json(catalog)
               if entry["pending"] and (page is None or page in entry["pages"])]
    if limit is not None:
        entries = entries[:limit]
    if not entries:
        raise ValueError("No pending writing prompts match this selection")

    # Landscape by default: longer lines, so prompts need fewer of them.
    width, height = RM2_PAGE_SIZE if portrait else RM2_PAGE_SIZE[::-1]
    margin = 12 * mm
    panel_width = width - 2 * margin
    font = "Helvetica"
    letter_height = letter_height_mm * mm
    # The dashed guide marks the top of small letters such as n and m. The site scales each
    # word so this height matches the x-height of its font.
    x_height = x_height_mm * mm
    # Helvetica's ascent equals its cap height (718 units per em).
    ascent, descent = getAscentDescent(font, 1)
    # Handwritten descenders reach about an x-height below the baseline, often more.
    descender_space = x_height
    panel_baseline = letter_height + 1.2 * mm
    panel_height = panel_baseline + descender_space + 0.8 * mm
    first_row_top = 20 * mm
    last_row_bottom = height - 10 * mm
    # The typed prompt is smaller than the guides, since handwriting at a given capital height
    # is narrower than Helvetica. Its line length sets how many words go in each box.
    text_height = text_height_mm * mm
    font_size = text_height / ascent
    prompt_baseline = 4 * mm + text_height
    panel_offset = prompt_baseline + abs(descent) * font_size + 1.5 * mm
    row_height = panel_offset + panel_height + 3 * mm
    if first_row_top + row_height > last_row_bottom:
        raise ValueError("The letter height is too large for the reMarkable 2 page")

    rows = []
    for entry in entries:
        longest_word = max(stringWidth(word, font, font_size) for word in entry["text"].split())
        if longest_word > panel_width - 4 * mm:
            raise ValueError(f'Use a smaller --text-height-mm for prompt {entry["id"]}; '
                             "one word is wider than the writing box")
        lines = even_lines(entry["text"], longest_word, max(panel_width * 0.9, longest_word),
                           lambda text, line_width: simpleSplit(text, font, font_size, line_width))
        rows.append((entry, lines))

    output.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(output), pagesize=(width, height))
    pdf.setTitle("Website handwriting worksheet")
    pdf.setSubject("reMarkable worksheet for the personal website")
    slots = []
    page_number = 0

    def print_map():
        """Add pages holding the whole worksheet map as small encoded text (worksheet_map.py)."""
        writing_pages = page_number
        data = encode({
            "worksheet": output.stem, "pages": writing_pages,
            "size": [round(width, 3), round(height, 3)],
            "slots": [{key: [round(v, 3) for v in value] if key == "box"
                       else round(value, 3) if isinstance(value, float) else value
                       for key, value in slot.items()} for slot in slots]})
        size, gap = 4, 5.5
        # Fill each line as far as it fits; the prefix is at most "hwmapNNN/NNN:".
        prefix = stringWidth("hwmap000/000:~", font, size)
        parts, start = [], 0
        while start < len(data):
            end = start + 1
            while end < len(data) and prefix + stringWidth(data[start:end + 1], font, size) <= panel_width:
                end += 1
            parts.append(data[start:end])
            start = end
        top = height - 30 * mm
        lines_per_page = int((top - 10 * mm) / gap)
        lines = map_lines(parts)
        for first in range(0, len(lines), lines_per_page):
            pdf.showPage()
            pdf.setFillColor("#262a35")
            pdf.setFont("Helvetica-Bold", 14)
            pdf.drawString(margin, height - 12 * mm, "Worksheet map: do not delete this page")
            pdf.setFont(font, 8)
            pdf.drawString(margin, height - 18 * mm,
                           f"The importer reads the writing boxes for pages 1 to {writing_pages} from this text.")
            pdf.setFillColor(MAP_TEXT_COLOR)
            pdf.setFont(font, size)
            for index, line in enumerate(lines[first:first + lines_per_page]):
                pdf.drawString(margin, top - index * gap, line)

    def next_page():
        nonlocal page_number
        if page_number:
            pdf.showPage()
        page_number += 1
        pdf.setFillColor("#262a35")
        pdf.setFont("Helvetica-Bold", 14)
        pdf.drawString(margin, height - 8 * mm, "Website handwriting")
        pdf.setFont(font, 8)
        pdf.drawString(margin, height - 13 * mm,
                       f"Copy one line per box on the lower rule. Small letters reach the dashed line "
                       f"({x_height_mm:g} mm), capitals the top rule ({letter_height_mm:g} mm).")
        pdf.drawRightString(width - margin, 5 * mm, f"Page {page_number}")
        return first_row_top

    top = next_page()
    rows_per_page = int((last_row_bottom - first_row_top) / row_height)
    for entry, lines in rows:
        word_start = 0
        # Keep a prompt on one page when it fits on one.
        if top + len(lines) * row_height > last_row_bottom and len(lines) <= rows_per_page:
            top = next_page()
        for index, line in enumerate(lines, 1):
            if top + row_height > last_row_bottom:
                top = next_page()
            pdf.setFillColor("#606979")
            pdf.setFont(font, 7)
            redraw = set(entry.get("redraw", [])) & set(range(word_start, word_start + len(line.split())))
            pdf.drawString(margin, height - top, f'{entry["source"]}   ·   {entry["id"]}'
                                                 + ("   ·   redraw" if redraw else ""))
            if len(lines) > 1:
                pdf.drawRightString(width - margin, height - top, f"{index}/{len(lines)}")
            pdf.setFont(font, font_size)
            pdf.setFillColor("#262a35")
            pdf.drawString(margin + 2 * mm, height - top - prompt_baseline, line)
            panel_top = top + panel_offset
            # Template lines only in TEMPLATE_COLORS: the importer takes every other path as ink.
            pdf.setStrokeColor(TEMPLATE_COLORS["box"])
            pdf.setLineWidth(0.7)
            pdf.rect(margin, height - panel_top - panel_height, panel_width, panel_height, fill=0)
            pdf.setStrokeColor(TEMPLATE_COLORS["guide"])
            pdf.setLineWidth(0.35)
            for guide in (panel_baseline - letter_height, panel_baseline):
                y = height - panel_top - guide
                pdf.line(margin, y, width - margin, y)
            pdf.setDash(2, 2)
            y = height - panel_top - panel_baseline + x_height
            pdf.line(margin, y, width - margin, y)
            pdf.setDash()
            slots.append({
                "id": entry["id"], "fingerprint": entry["fingerprint"], "text": line,
                "word_start": word_start, "page": page_number,
                "box": [margin, panel_top, panel_width, panel_height],
                "baseline": panel_baseline, "letter_height": letter_height, "x_height": x_height,
            })
            word_start += len(line.split())
            top += row_height
    print_map()
    pdf.save()
    # The map is printed on the pages; this copy is for mock-export and import-mock.
    write_json(output.with_suffix(".json"), slots)
    print(f"Wrote {output} with its coordinate map ({len(entries)} prompts, {len(slots)} lines).")


def mock_export(worksheet_map, output):
    """Simulate cropped word boxes from a tablet PDF export."""
    words = []
    for slot in read_json(worksheet_map):
        x, y, width, height = slot["box"]
        tokens = slot["text"].split()
        letter_height = slot.get("letter_height", height / 2)
        baseline = slot.get("baseline", height * 0.75)
        units = sum(map(len, tokens)) + len(tokens) - 1
        unit = min(letter_height * 0.65, (width - 10) / units)
        left, top = x + 5, y + baseline - letter_height
        for word in tokens:
            size = unit * len(word)
            words.append({"page": slot["page"], "box": [left, top, size, letter_height], "text": word})
            left += size + unit
    write_json(output, words)
    print(f"Wrote mock export with {len(words)} word boxes.")


def import_mock(worksheet_map, export, output):
    """Match simulated word boxes to worksheet slots and validate against the prompts."""
    words = read_json(export)
    entries = {}
    for slot in read_json(worksheet_map):
        x, y, width, height = slot["box"]
        matches = []
        for word in words:
            left, top, word_width, word_height = word["box"]
            if (word["page"] == slot["page"] and word_width > 0 and word_height > 0
                    and x <= left and left + word_width <= x + width
                    and y <= top and top + word_height <= y + height):
                matches.append(word)
        matches.sort(key=lambda word: (word["box"][1], word["box"][0]))
        tokens = [word["text"] for word in matches]
        if tokens != slot["text"].split():
            raise ValueError(f'Mock handwriting does not match prompt {slot["id"]}')
        entry = entries.setdefault(slot["id"], {"fingerprint": slot["fingerprint"], "words": []})
        if (slot.get("word_start", 0) != len(entry["words"])
                or slot["fingerprint"] != entry["fingerprint"]):
            raise ValueError(f'Unexpected worksheet line order for prompt {slot["id"]}')
        entry["words"].extend({"text": token} for token in tokens)
    for identity, entry in entries.items():
        if fingerprint(" ".join(word["text"] for word in entry["words"])) != entry["fingerprint"]:
            raise ValueError(f"Incomplete worksheet lines for prompt {identity}")
    write_json(output, {"demo": True, "entries": entries})
    print(f"Imported demo ink for {len(entries)} writing prompts.")


def natural_order(path):
    """Sort key so that home-2 comes before home-10."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", path.stem)]


def worksheets_to_import(names):
    """Completed worksheet PDFs for import-pdf.

    A name can be a PDF path or a file name in handwriting-worksheets/filled/. Without names,
    every PDF there, oldest worksheet first by name, so ink for a prompt redrawn on a later
    worksheet replaces the earlier ink.
    """
    if not names:
        paths = sorted((WORKSPACE / "filled").glob("*.pdf"), key=natural_order)
        if not paths:
            raise ValueError("handwriting-worksheets/filled/ has no worksheets to import")
        return paths
    paths = []
    for name in names:
        path = Path(name)
        if path.suffix != ".pdf":
            path = path.with_name(path.name + ".pdf")
        paths.append(path if path.is_file() else WORKSPACE / "filled" / path.name)
    return paths


def import_pdf(worksheets, output):
    try:
        import handwriting_pdf  # noqa: F401
    except ModuleNotFoundError as error:
        if error.name != "pymupdf":
            raise
        raise ValueError("PDF import requires PyMuPDF (uv run ops/handwriting.py ...)") from error
    from worksheet_map import NoWorksheetMap

    output = output or SITE / "static" / MANIFEST
    paths = worksheets_to_import(worksheets)
    failed = []
    for filled in paths:
        if len(paths) > 1:
            print(f"\n{filled.stem}")
        try:
            import_worksheet(filled, output)
        except NoWorksheetMap as error:
            if worksheets:
                raise
            print(f"Skipped: {error}.")
        except ValueError as error:
            if len(paths) == 1:
                raise
            print(f"Not imported: {error}")
            failed.append(filled.stem)
    if failed:
        raise ValueError(f"\n{len(failed)} of {len(paths)} worksheets failed: {', '.join(failed)}")


def update_manifest(output, assets, change):
    """Apply change(manifest) to the ink manifest, add the SVG assets, and delete unused SVGs.

    Readers see the old manifest until every SVG for the new one is in place.
    """
    import fcntl
    import os
    from tempfile import TemporaryDirectory

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as scratch:
        staging = Path(scratch)
        for name, svg in assets.items():
            (staging / name).write_text(svg, encoding="utf-8")
        directory = os.open(output.parent, os.O_RDONLY)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            current = read_json(output) if output.exists() else {"demo": False, "entries": {}}
            if current["demo"]:
                raise ValueError("Use a separate manifest path for real ink instead of the demo")
            words_dir = output.parent / "words"
            words_dir.mkdir(exist_ok=True)
            change(current)
            for name in assets:
                (staging / name).replace(words_dir / name)
            write_json(staging / "manifest.json", current)
            (staging / "manifest.json").replace(output)
            used = {Path(word["src"]).name for entry in current["entries"].values()
                    for word in entry["words"] if "src" in word}
            for svg in words_dir.glob("*.svg"):
                if svg.name not in used:
                    svg.unlink()
        finally:
            os.close(directory)


EVICTED = WORKSPACE / "filled" / "evicted.json"


def refresh_preview(output):
    """Copy the ink into the local preview build, if there is one, so a reload shows it.

    Only for the site's own manifest. The preview's HTML markers do not depend on the ink, so
    a new `prepare` is not needed.
    """
    import shutil

    preview = WORKSPACE / "site" / MANIFEST
    if output.resolve() != (SITE / "static" / MANIFEST).resolve() or not preview.parent.is_dir():
        return
    words, preview_words = output.parent / "words", preview.parent / "words"
    preview_words.mkdir(exist_ok=True)
    for svg in words.glob("*.svg"):
        if not (preview_words / svg.name).exists():
            shutil.copy2(svg, preview_words / svg.name)
    shutil.copy2(output, preview)
    for svg in preview_words.glob("*.svg"):
        if not (words / svg.name).exists():
            svg.unlink()
    print("Updated the local preview: reload the page to see it.")


def import_worksheet(filled, output):
    from handwriting_pdf import read_worksheet_ink

    if not filled.is_file():
        raise ValueError(f"{filled} does not exist")
    prompts = {}
    warnings = []
    # Word breaks read by hand for rows whose gaps are ambiguous (see ops/README.md).
    breaks_file = WORKSPACE / "filled" / "word-breaks.json"
    word_breaks = read_json(breaks_file) if breaks_file.is_file() else {}
    sheet, rows = read_worksheet_ink(filled, warnings, word_breaks)
    if sheet != filled.stem:
        print(f"Worksheet {sheet}, saved as {filled.name}.")
    # Words evicted from this worksheet's ink with `evict`, so they are not imported again.
    evicted = (read_json(EVICTED) if EVICTED.is_file() else {}).get(sheet, {})
    for slot, words, problem in rows:
        prompts.setdefault(slot["id"], []).append((slot, words))
        if problem:
            print(f'Page {slot["page"]}, prompt {slot["id"]}, '
                  f'word {slot.get("word_start", 0) + 1}: {problem}.')
    for warning in warnings:
        print(warning)

    entries = {}
    assets = {}
    blank_count = partial_count = 0
    for identity, rows in prompts.items():
        tokens = []
        digest = rows[0][0]["fingerprint"]
        for slot, _ in rows:
            if slot.get("word_start", 0) != len(tokens) or slot["fingerprint"] != digest:
                raise ValueError(f"Invalid worksheet line order for prompt {identity}")
            tokens.extend(slot["text"].split())
        if fingerprint(" ".join(tokens)) != digest:
            raise ValueError(f"The worksheet map is incomplete for prompt {identity}")
        if all(not words for _, words in rows):
            blank_count += 1
            continue
        # Rows without usable ink (left empty, or words that could not be told apart) keep
        # their words typed: those words get no image.
        partial_count += any(not words for _, words in rows)

        words = []
        for slot, row in rows:
            row_tokens = slot["text"].split()
            for token, word in zip(row_tokens, row or [None] * len(row_tokens), strict=True):
                if word is None:
                    words.append({"text": token})
                elif len(words) in evicted.get(identity, []):
                    words.append({"text": token, "evicted": True})
                else:
                    svg = word.pop("svg")
                    name = f"{identity}-{len(words) + 1}-{fingerprint(svg)[:16]}.svg"
                    assets[name] = svg
                    words.append({"text": token, "src": f"words/{name}", "sheet": sheet, **word})
        entries[identity] = {"fingerprint": digest, "words": words}

    def merged(word, before):
        """New ink wins. Otherwise keep the earlier word, unless it is this sheet's evicted ink."""
        if "src" in word:
            return word
        if "src" in before and not (word.get("evicted") and before.get("sheet") == sheet):
            return before
        return word if word.get("evicted") else before

    def change(current):
        for identity, entry in entries.items():
            earlier = current["entries"].get(identity)
            if earlier and earlier["fingerprint"] == entry["fingerprint"]:
                entry["words"] = [merged(word, before) for word, before
                                  in zip(entry["words"], earlier["words"], strict=True)]
            current["entries"][identity] = entry

    if entries:
        update_manifest(output, assets, change)
        refresh_preview(output)
    print(f"Imported {len(entries)} prompts, {partial_count} of them partly (rows without usable "
          f"ink stay typed). Skipped {blank_count} without any ink.")


def evict(words, output):
    """Turn imported words back into typed text, so they can be written again."""
    output = output or SITE / "static" / MANIFEST
    targets = []
    for spec in words:
        identity, separator, index = spec.rpartition(":")
        if not separator or not identity or not index.isdigit():
            raise ValueError(f"Expected <prompt id>:<word index>, not {spec!r}")
        targets.append((identity, int(index)))
    record = read_json(EVICTED) if EVICTED.is_file() else {}
    evicted = []

    def change(current):
        for identity, index in targets:
            entry = current["entries"].get(identity)
            if entry is None or index >= len(entry["words"]):
                raise ValueError(f"The manifest has no word {identity}:{index}")
            word = entry["words"][index]
            if "src" not in word:
                print(f'{identity}:{index} ("{word["text"]}") has no ink already.')
                continue
            # Ink imported before words recorded their worksheet cannot be imported again.
            indexes = record.setdefault(word.get("sheet", ""), {}).setdefault(identity, [])
            if index not in indexes:
                indexes.append(index)
                indexes.sort()
            entry["words"][index] = {"text": word["text"], "evicted": True}
            evicted.append(word["text"])

    update_manifest(output, {}, change)
    if evicted:
        write_json(EVICTED, record)
        refresh_preview(output)
    print(f"Evicted {len(evicted)} words: {' '.join(evicted)}. `prepare` and `worksheet` "
          "now include their prompts, with the rows to redraw marked.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser(
        "prepare", help="Build the site with Hugo and annotate it",
        description="Without PUBLIC, build a local preview into handwriting-worksheets/site for "
                    f"{PREVIEW_URL} and write handwriting-worksheets/catalog.json.")
    command.add_argument("public", type=Path, nargs="?", help="Output directory (replaced)")
    command.add_argument("--catalog", type=Path)
    command.add_argument("--base-url", help="Passed to hugo --baseURL")
    command = commands.add_parser(
        "worksheet", help="Create a worksheet PDF, its coordinate map printed on each page",
        description="Without --catalog, run prepare first. Without OUTPUT, write "
                    "handwriting-worksheets/blank/<date>-<page>.pdf.")
    command.add_argument("output", type=Path, nargs="?")
    command.add_argument("--catalog", type=Path, help="Use this catalog instead of running prepare")
    command.add_argument("--page", help="Select prompts appearing on this route, e.g. /")
    command.add_argument("--limit", type=int)
    command.add_argument("--letter-height-mm", type=float, default=7,
                         help="Capital height, the top writing guide, in millimetres (default: 7)")
    command.add_argument("--x-height-mm", type=float, default=4,
                         help="Height of small letters such as n and m, the dashed guide, in millimetres "
                              "(default: 4, where they reached on the first worksheets)")
    command.add_argument("--text-height-mm", type=float, default=7,
                         help="Capital height of the typed prompt in millimetres (default: 7). "
                              "Smaller puts more words in each box.")
    command.add_argument("--portrait", action="store_true",
                         help="Portrait pages instead of landscape (shorter lines, more of them)")
    command = commands.add_parser("mock-export", help="Simulate word boxes from the worksheet")
    command.add_argument("worksheet_map", type=Path)
    command.add_argument("output", type=Path)
    command = commands.add_parser("import-mock", help="Validate the simulated boxes and write demo ink")
    command.add_argument("worksheet_map", type=Path)
    command.add_argument("export", type=Path)
    command.add_argument("output", type=Path)
    command = commands.add_parser(
        "import-pdf", help="Import the ink from completed worksheets",
        description="Import the ink from completed worksheets (the reMarkable exports, which carry "
                    "their own map) into the manifest. Name a worksheet by its PDF, or by its file "
                    "name in handwriting-worksheets/filled/. Without names, import every worksheet "
                    "there, oldest first.")
    command.add_argument("worksheets", nargs="*", help="e.g. 2026-12-11-home")
    command.add_argument("--output", type=Path,
                         help="Destination ink.json manifest (default: static/handwriting/ink.json)")
    command = commands.add_parser(
        "evict", help="Turn imported words back into typed text, to write them again",
        description="Evict words picked in ?handwriting=debug (Copy command there). They become "
                    "typed text, their prompts go on the next worksheet with those rows marked "
                    "redraw, and handwriting-worksheets/filled/evicted.json keeps them from being "
                    "imported again from their worksheet.")
    command.add_argument("words", nargs="+", help="<prompt id>:<word index>, e.g. 8039d6c4f683fa82197e:10")
    command.add_argument("--output", type=Path,
                         help="The ink.json manifest (default: static/handwriting/ink.json)")
    args = vars(parser.parse_args())
    action = args.pop("command")
    handlers = {"prepare": prepare, "worksheet": worksheet,
                "mock-export": mock_export, "import-mock": import_mock, "import-pdf": import_pdf,
                "evict": evict}
    try:
        handlers[action](**args)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
