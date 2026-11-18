"""Shared helpers for PDF document inputs."""

from __future__ import annotations

from pathlib import Path


def render_pdf_pages(
    pdf_path: str | Path,
    output_dir: str | Path,
    *,
    dpi: int = 300,
) -> tuple[Path, ...]:
    """Render every PDF page to a PNG and return the paths in page order."""
    try:
        import pymupdf
    except ImportError as exc:
        raise OSError(
            "PDF input requires pymupdf; install project requirements"
        ) from exc

    source = Path(pdf_path)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    scale = dpi / 72.0
    matrix = pymupdf.Matrix(scale, scale)
    pages: list[Path] = []
    with pymupdf.open(source) as document:
        for index, page in enumerate(document):
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            output = destination / f"page-{index + 1}.png"
            pixmap.save(output)
            pages.append(output)
    return tuple(pages)
