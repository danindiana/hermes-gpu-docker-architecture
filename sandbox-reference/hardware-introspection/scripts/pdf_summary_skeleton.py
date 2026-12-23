#!/usr/bin/env python3
"""Generate one summary-skeleton .md per PDF in a folder, plus a full-text
.txt extraction for each — so an LLM agent only has to READ the .txt and
FILL IN the "Core insights" section, instead of writing PDF-parsing code
from scratch every time (the actual failure mode this script exists to
avoid: repeated syntax errors in ad-hoc extraction code, and summaries
that never get past a placeholder header as a result).

Usage:
    python3 pdf_summary_skeleton.py <papers_dir> <summaries_dir>

Requires `pdftotext` and `pdfinfo` (poppler-utils) on PATH. Uses only
subprocess + stdlib — no PDF-parsing library needed, deliberately: a
single, correct implementation here beats re-deriving PyMuPDF calls
inline in every future execute_code turn.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_TIMEOUT_SECS = 60
_HTML_SIGNATURES = (
    "<!doctype html",
    "<!doctype",
    "<html",
    "<head>",
    "<head ",
)


def run(cmd: list[str], timeout: int = DEFAULT_TIMEOUT_SECS) -> tuple[str, bool]:
    """Run a poppler command with a bounded timeout.

    Returns ``(stdout, timed_out)``.
    """
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        return res.stdout, False
    except subprocess.TimeoutExpired:
        return "", True


def pdf_info(pdf_path: Path, timeout: int = DEFAULT_TIMEOUT_SECS) -> dict[str, str]:
    resolved = str(pdf_path.resolve())
    stdout, timed_out = run(["pdfinfo", resolved], timeout=timeout)
    if timed_out:
        return {}
    info: dict[str, str] = {}
    for line in stdout.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            info[key.strip()] = value.strip()
    return info


def pdf_text(pdf_path: Path, timeout: int = DEFAULT_TIMEOUT_SECS) -> tuple[str, bool]:
    resolved = str(pdf_path.resolve())
    return run(["pdftotext", "-layout", resolved, "-"], timeout=timeout)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "_", name).strip("._-")
    return slug or "paper"


def unique_stem(name: str, used: set[str]) -> str:
    base = slugify(name)
    candidate = base
    n = 2
    while candidate in used:
        candidate = f"{base}_{n}"
        n += 1
    used.add(candidate)
    return candidate


def is_html_text(text: str) -> bool:
    """Detect HTML error pages saved with a .pdf extension, including leading comments/XML prologs."""
    head = text.lstrip("\ufeff \t\r\n")[:512].lower()
    if head.startswith(_HTML_SIGNATURES):
        return True
    # Strip leading HTML comments or XML declaration and re-check
    cleaned = re.sub(r"^(?:<!--.*?-->|<\?xml[^>]*\?>|\s)+", "", head, flags=re.DOTALL)
    return cleaned.startswith(_HTML_SIGNATURES)


def check_dependencies() -> list[str]:
    return [tool for tool in ("pdfinfo", "pdftotext") if shutil.which(tool) is None]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(__doc__)
        return 1

    papers_dir = Path(args[0])
    summaries_dir = Path(args[1])

    if not papers_dir.is_dir():
        print(f"Error: papers directory does not exist or is not a directory: {papers_dir}", file=sys.stderr)
        return 2

    missing = check_dependencies()
    if missing:
        print(f"Error: required poppler-utils binaries not found on PATH: {', '.join(missing)}", file=sys.stderr)
        return 2

    summaries_dir.mkdir(parents=True, exist_ok=True)

    pdfs = sorted(papers_dir.glob("*.pdf"))
    if not pdfs:
        print(f"No PDFs found in {papers_dir}")
        return 0

    used_stems: set[str] = set()
    for pdf_path in pdfs:
        stem = unique_stem(pdf_path.stem, used_stems)
        info = pdf_info(pdf_path)
        text, timed_out = pdf_text(pdf_path)

        title = info.get("Title") or pdf_path.stem
        authors = info.get("Author", "(unknown)")
        pages = info.get("Pages", "?")

        txt_path = summaries_dir / f"{stem}.txt"
        txt_path.write_text(text, encoding="utf-8")

        md_path = summaries_dir / f"{stem}.md"
        is_html = is_html_text(text)
        if timed_out or len(text.strip()) < 200 or is_html:
            if timed_out:
                reason = (
                    f"pdftotext timed out after {DEFAULT_TIMEOUT_SECS}s — "
                    "possibly a malformed, adversarial, or extremely large PDF"
                )
            elif is_html:
                reason = (
                    "the file looks like an HTML page saved with a .pdf "
                    "extension (a failed download), not a real PDF"
                )
            else:
                reason = (
                    "pdftotext extracted almost no text — possibly a scanned/"
                    "image-only PDF (would need OCR) or a corrupt/truncated file"
                )
            md_path.write_text(
                f"# {pdf_path.stem}\n\n"
                f"**Source:** `{pdf_path}`\n\n"
                f"## EXTRACTION FAILED\n\n"
                f"_{reason}. Re-download or otherwise fix the source file "
                f"before writing a summary — do not fabricate insights for "
                f"a paper whose text couldn't be read._\n",
                encoding="utf-8",
            )
            print(f"{pdf_path.name} -> EXTRACTION FAILED ({reason})")
            continue

        rel_source = (
            pdf_path.relative_to(papers_dir.parent)
            if papers_dir.parent in pdf_path.parents
            else pdf_path
        )
        md_path.write_text(
            f"# {title}\n\n"
            f"**Authors:** {authors}\n\n"
            f"**Source:** `{rel_source}` ({pages} pages)\n\n"
            f"**Full extracted text:** [`{stem}.txt`]({stem}.txt)\n\n"
            "## Core insights\n\n"
            "_TODO: read the extracted text above and write the paper's key "
            "findings, method, and significance here. Do not leave this "
            "placeholder — the extraction is done; only the summary itself "
            "is left._\n",
            encoding="utf-8",
        )
        print(
            f"{pdf_path.name} -> {md_path.name} + {txt_path.name} "
            f"({len(text)} chars extracted, {pages} pages)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
