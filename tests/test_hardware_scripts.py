#!/usr/bin/env python3
"""Unit tests for hardware-introspection helper scripts."""

from __future__ import annotations

import importlib.util
import io
import os
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "sandbox-reference/hardware-introspection/scripts"


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS_DIR / filename))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pdf_mod = _load("pdf_summary_skeleton", "pdf_summary_skeleton.py")
irq_mod = _load("irq_report", "irq_report.py")


class PdfSummarySkeletonTests(unittest.TestCase):
    def test_slugify_and_collision_deduplication(self):
        self.assertEqual(pdf_mod.slugify("-leading-dash"), "leading-dash")
        self.assertEqual(pdf_mod.slugify("..."), "paper")
        used: set[str] = set()
        self.assertEqual(pdf_mod.unique_stem("foo bar", used), "foo_bar")
        self.assertEqual(pdf_mod.unique_stem("foo_bar", used), "foo_bar_2")
        self.assertEqual(pdf_mod.unique_stem("foo@bar", used), "foo_bar_3")

    def test_is_html_text_catches_comments_and_xml_prolog(self):
        self.assertTrue(pdf_mod.is_html_text("<!DOCTYPE html><html><body>403</body></html>"))
        self.assertTrue(pdf_mod.is_html_text("  <!-- proxy error -->\n<html><body>Denied</body></html>"))
        self.assertTrue(pdf_mod.is_html_text('<?xml version="1.0"?>\n<!DOCTYPE html><html></html>'))
        self.assertFalse(pdf_mod.is_html_text("Abstract: We analyze GPU PCIe topology across dual-socket hosts."))

    def test_missing_papers_dir_returns_error(self):
        err = io.StringIO()
        with redirect_stderr(err):
            rc = pdf_mod.main(["/nonexistent_papers_dir_xyz", "/tmp/out"])
        self.assertEqual(rc, 2)
        self.assertIn("does not exist", err.getvalue())

    def test_timeout_handling_marks_extraction_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            papers = Path(tmp) / "papers"
            out = Path(tmp) / "out"
            papers.mkdir()
            # Leading dash filename tests resolved-path flag safety as well
            (papers / "-weird.pdf").write_bytes(b"%PDF-1.4")

            def fake_run(cmd, timeout=60):
                # Ensure resolved absolute path was passed (never bare '-weird.pdf')
                self.assertTrue(cmd[1].startswith("/") or cmd[2].startswith("/"), f"Non-resolved path in {cmd}")
                if cmd[0] == "pdftotext":
                    return "", True
                return "Title: Test\n", False

            buf = io.StringIO()
            with (
                mock.patch.object(pdf_mod, "check_dependencies", return_value=[]),
                mock.patch.object(pdf_mod, "run", side_effect=fake_run),
                redirect_stdout(buf),
            ):
                rc = pdf_mod.main([str(papers), str(out)])

            self.assertEqual(rc, 0)
            md = (out / "weird.md").read_text(encoding="utf-8")
            self.assertIn("EXTRACTION FAILED", md)
            self.assertIn("timed out", md)

    def test_collision_does_not_overwrite_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            papers = Path(tmp) / "papers"
            out = Path(tmp) / "out"
            papers.mkdir()
            (papers / "paper a.pdf").write_bytes(b"%PDF-1.4")
            (papers / "paper_a.pdf").write_bytes(b"%PDF-1.4")
            long_text = "A" * 300

            with (
                mock.patch.object(pdf_mod, "check_dependencies", return_value=[]),
                mock.patch.object(pdf_mod, "pdf_info", return_value={"Title": "T", "Author": "A", "Pages": "5"}),
                mock.patch.object(pdf_mod, "pdf_text", return_value=(long_text, False)),
                redirect_stdout(io.StringIO()),
            ):
                rc = pdf_mod.main([str(papers), str(out)])

            self.assertEqual(rc, 0)
            self.assertTrue((out / "paper_a.md").is_file())
            self.assertTrue((out / "paper_a_2.md").is_file())
            self.assertTrue((out / "paper_a.txt").is_file())
            self.assertTrue((out / "paper_a_2.txt").is_file())


class IrqReportTests(unittest.TestCase):
    def test_irq_report_formats_fake_pci_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp) / "0000:01:00.0"
            dev.mkdir()
            (dev / "irq").write_text("42\n", encoding="utf-8")
            (dev / "vendor").write_text("0x10de\n", encoding="utf-8")
            (dev / "device").write_text("0x2684\n", encoding="utf-8")
            (dev / "class").write_text("0x030000\n", encoding="utf-8")
            (dev / "numa_node").write_text("0\n", encoding="utf-8")

            buf = io.StringIO()
            with (
                mock.patch.object(irq_mod, "PCI_ROOT", tmp),
                mock.patch.object(irq_mod, "irq_action", return_value="nvidia"),
                mock.patch.object(irq_mod, "irq_affinity", return_value="0-15"),
                redirect_stdout(buf),
            ):
                irq_mod.main()

            out = buf.getvalue()
            self.assertIn("0000:01:00.0", out)
            self.assertIn("nvidia", out)
            self.assertIn("1 PCI devices with an assigned interrupt line", out)


if __name__ == "__main__":
    unittest.main()
