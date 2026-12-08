"""A small one-font-family PDF writer (standard library only) for one-page letter sheets.

Coordinates are points measured from the top left of a US Letter page. Text uses the built-in
Helvetica faces, so nothing is embedded and no outside library is needed in the Gateway.
"""

import zlib

PAGE_WIDTH, PAGE_HEIGHT = 612, 792

# Advance widths (per 1000 units) for characters 32 to 126 of the standard Helvetica faces.
_REGULAR = (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 556 278 278 584 584 584 556 "
    "1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 "
    "333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 556 556 333 500 278 556 500 722 500 500 500 334 260 334 584"
)
_BOLD = (
    "278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 556 333 333 584 584 584 611 "
    "975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778 667 778 722 667 611 722 667 944 667 667 611 333 278 333 584 556 "
    "333 556 611 556 611 556 333 611 611 278 278 556 278 889 611 611 611 611 389 556 333 611 556 778 556 556 500 389 280 389 584"
)
WIDTHS = {False: tuple(int(n) for n in _REGULAR.split()), True: tuple(int(n) for n in _BOLD.split())}


def encode(text):
    return str(text).encode("cp1252", "replace")


def text_width(text, size, bold=False):
    table = WIDTHS[bold]
    return sum(table[byte - 32] if 32 <= byte <= 126 else 556 for byte in encode(text)) * size / 1000


def wrap(text, size, width, bold=False, max_lines=None):
    """Break on spaces to fit the width; the last allowed line ends with an ellipsis when text remains."""
    lines, current = [], ""
    words = []
    for word in " ".join(str(text).split()).split(" "):
        while word and text_width(word, size, bold) > width:  # one token wider than the line is cut to fit
            cut = max(1, next((index for index in range(1, len(word) + 1) if text_width(word[:index], size, bold) > width), len(word)) - 1)
            words.append(word[:cut])
            word = word[cut:]
        words.append(word)
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and text_width(candidate, size, bold) > width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and text_width(last + "...", size, bold) > width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "..."
    return lines


def rgb(color):
    return tuple(int(color[index : index + 2], 16) / 255 for index in (1, 3, 5))


class Page:
    def __init__(self):
        self.ops = []

    def rect(self, x, top, width, height, fill):
        r, g, b = rgb(fill)
        self.ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg {x:.2f} {PAGE_HEIGHT - top - height:.2f} {width:.2f} {height:.2f} re f")

    def text(self, x, baseline, text, size, bold=False, color="#000000", align="left"):
        if align == "right":
            x -= text_width(text, size, bold)
        r, g, b = rgb(color)
        self.ops.append(
            f"BT /{'F2' if bold else 'F1'} {size:.2f} Tf {r:.3f} {g:.3f} {b:.3f} rg {x:.2f} {PAGE_HEIGHT - baseline:.2f} Td <{encode(text).hex()}> Tj ET"
        )

    def paragraph(self, x, baseline, text, size, width, leading, bold=False, color="#000000", max_lines=None):
        """Draw wrapped lines and return the baseline after the last one."""
        for line in wrap(text, size, width, bold, max_lines):
            self.text(x, baseline, line, size, bold, color)
            baseline += leading
        return baseline


def document(pages, title="Document"):
    """Assemble pages into a PDF 1.4 file."""
    objects = [
        b"",
        b"",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    kids = []
    for page in pages:
        stream = zlib.compress("\n".join(page.ops).encode("ascii"))
        content_number = len(objects) + 2
        kids.append(len(objects) + 1)
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_number} 0 R >>"
            ).encode()
        )
        objects.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream")
    info_number = len(objects) + 1
    objects.append(b"<< /Title <" + encode(title).hex().encode() + b"> /Producer (Placement desk) >>")
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(f'{kid} 0 R' for kid in kids)}] >>".encode()
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info {info_number} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
