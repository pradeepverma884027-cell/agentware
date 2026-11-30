"""Minimal valid in-memory PDF generators (%PDF-1.4) with zero third-party deps."""

from __future__ import annotations


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_minimal_pdf(text: str = "Medical Receipt Balance Due: $285.00") -> bytes:
    """Build a valid single-page %PDF-1.4 document containing visible text."""
    escaped = _escape_pdf_text(text)
    stream_body = f"BT\n/F1 12 Tf\n72 720 Td\n({escaped}) Tj\nET\n".encode("latin-1", errors="replace")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_body)} >>\nstream\n".encode("ascii")
            + stream_body
            + b"endstream\nendobj\n"
        ),
    ]

    return _assemble_pdf(objects)


def build_acroform_pdf(
    field_names: tuple[str, ...] = ("claimant_name", "address", "claim_amount"),
    header_text: str = "Insurance Claim Form",
) -> bytes:
    """Build a valid %PDF-1.4 document with AcroForm text fields and visible text."""
    escaped_header = _escape_pdf_text(header_text)
    stream_body = f"BT\n/F1 12 Tf\n72 740 Td\n({escaped_header}) Tj\nET\n".encode(
        "latin-1", errors="replace"
    )

    annot_refs = []
    field_objects = []
    base_obj_num = 6
    for idx, name in enumerate(field_names):
        obj_num = base_obj_num + idx
        annot_refs.append(f"{obj_num} 0 R")
        y_top = 700 - idx * 35
        y_bot = y_top - 20
        safe_name = _escape_pdf_text(name)
        field_obj = (
            f"{obj_num} 0 obj\n"
            f"<< /Type /Annot /Subtype /Widget /FT /Tx /T ({safe_name}) "
            f"/V () /Rect [72 {y_bot} 360 {y_top}] /F 4 /P 3 0 R >>\n"
            f"endobj\n"
        ).encode("latin-1", errors="replace")
        field_objects.append(field_obj)

    refs_str = " ".join(annot_refs)
    acroform_obj_num = base_obj_num + len(field_names)

    objects = [
        f"1 0 obj\n<< /Type /Catalog /Pages 2 0 R /AcroForm {acroform_obj_num} 0 R >>\nendobj\n".encode(
            "ascii"
        ),
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R /Annots [{refs_str}] >>\nendobj\n"
        ).encode("ascii"),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_body)} >>\nstream\n".encode("ascii")
            + stream_body
            + b"endstream\nendobj\n"
        ),
        *field_objects,
        f"{acroform_obj_num} 0 obj\n<< /Fields [{refs_str}] /DA (/Helv 12 Tf 0 g) >>\nendobj\n".encode(
            "ascii"
        ),
    ]

    return _assemble_pdf(objects)


def _assemble_pdf(objects: list[bytes]) -> bytes:
    header = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    chunks = [header]
    offsets = [0]
    cursor = len(header)

    for obj in objects:
        offsets.append(cursor)
        chunks.append(obj)
        cursor += len(obj)

    xref_offset = cursor
    xref_lines = [f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii")]
    for off in offsets[1:]:
        xref_lines.append(f"{off:010d} 00000 n \n".encode("ascii"))

    trailer = (
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")

    return b"".join(chunks + xref_lines + [trailer])
