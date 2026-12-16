"""DOCX and PDF share a default font; the PDF's is configurable (issue #60)."""

import re
import subprocess
import zipfile

import pytest

from vibepaper import build
from vibepaper.build import DEFAULT_FONT, build_pdf, default_reference_doc, load_config


def _theme_fonts(docx):
    with zipfile.ZipFile(docx) as z:
        theme = z.read("word/theme/theme1.xml").decode()
    return re.findall(r'<a:(major|minor)Font>\s*<a:latin typeface="([^"]*)"', theme)


def test_default_reference_doc_uses_default_font(tmp_path):
    ref = default_reference_doc(tmp_path / "build")
    assert _theme_fonts(ref) == [("major", DEFAULT_FONT), ("minor", DEFAULT_FONT)]
    # Still a docx pandoc accepts as a reference.
    md = tmp_path / "a.md"
    md.write_text("# Title\n\nBody.\n")
    out = tmp_path / "a.docx"
    subprocess.run(build.pandoc_args([str(md)], out, ref), check=True)
    assert _theme_fonts(out) == [("major", DEFAULT_FONT), ("minor", DEFAULT_FONT)]


def _paper(tmp_path, toml_extra=""):
    (tmp_path / "paper").mkdir(parents=True)
    (tmp_path / "paper" / "results.md").write_text("# Results\n\nWe saw {{ r.n }} samples.\n")
    (tmp_path / "output" / "facts").mkdir(parents=True)
    (tmp_path / "output" / "facts" / "r.csv").write_text("field,value\nn,12\n")
    (tmp_path / "paper.toml").write_text(
        '[paper]\nsections = ["paper/results.md"]\nname = "t"\n' + toml_extra)
    return load_config(tmp_path / "paper.toml")


def _docx(tmp_path):
    [docx] = (tmp_path / "output").glob("t_*.docx")
    return docx


def test_build_without_reference_doc_uses_default_font(tmp_path):
    config = _paper(tmp_path)
    build.run_build(config, tmp_path, tmp_path / "output")
    assert _theme_fonts(_docx(tmp_path)) == [("major", DEFAULT_FONT), ("minor", DEFAULT_FONT)]


def test_project_reference_doc_wins(tmp_path):
    config = _paper(tmp_path)
    ref = tmp_path / "paper" / "reference.docx"
    ref.write_bytes(subprocess.run(
        [build.pandoc_path(), "--print-default-data-file", "reference.docx"],
        capture_output=True, check=True).stdout)
    build.run_build(config, tmp_path, tmp_path / "output")
    assert DEFAULT_FONT not in dict(_theme_fonts(_docx(tmp_path))).values()


@pytest.fixture
def captured_html(monkeypatch):
    """Capture the HTML build_pdf hands to weasyprint instead of rendering it."""
    weasyprint = pytest.importorskip("weasyprint")
    seen = []

    class FakeHTML:
        def __init__(self, string):
            seen.append(string)

        def write_pdf(self, target):
            pass

    monkeypatch.setattr(weasyprint, "HTML", FakeHTML)
    return seen


def test_pdf_gets_default_font_then_project_css(tmp_path, captured_html):
    md = tmp_path / "a.md"
    md.write_text("Body.\n")
    build_pdf([str(md)], tmp_path / "a.pdf", tmp_path)
    assert '"Times New Roman"' in captured_html[0] and "12pt" in captured_html[0]

    css = tmp_path / "pdf.css"
    css.write_text("body { font-family: Custom-Face; }\n")
    build_pdf([str(md)], tmp_path / "b.pdf", tmp_path, css=css)
    html = captured_html[1]
    # Both stylesheets are embedded, the project's after the default so it wins.
    assert html.index('"Times New Roman"') < html.index("Custom-Face")


def test_pdf_css_config(tmp_path, captured_html):
    config = _paper(tmp_path)
    assert config["pdf_css"] == "paper/pdf.css"
    (tmp_path / "paper" / "pdf.css").write_text("body { font-family: Custom-Face; }\n")
    build.run_build(config, tmp_path, tmp_path / "output", pdf=True)
    assert "Custom-Face" in captured_html[0]

    config = _paper(tmp_path / "other", 'pdf_css = "style/print.css"\n')
    (tmp_path / "other" / "style").mkdir()
    (tmp_path / "other" / "style" / "print.css").write_text("h1 { font-family: Other-Face; }\n")
    build.run_build(config, tmp_path / "other", tmp_path / "other" / "output", pdf=True)
    assert "Other-Face" in captured_html[1]
