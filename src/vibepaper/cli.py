"""Command-line entry point for vibepaper."""

import argparse
import logging
import sys
import urllib.error
import urllib.request
from pathlib import Path

from . import version as VIBEPAPER_VERSION
from .build import (
    ConfigError,
    PdfToolchainError,
    load_config,
    load_json_data,
    load_sections_file,
    minimal_config,
    pdf_toolchain_error,
    run_build,
)
from .render import TemplateRenderError


def main():
    parser = argparse.ArgumentParser(
        prog="vibepaper",
        description="Data-bound Markdown-to-Word builder for scientific papers.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version", "-V", action="version",
        version=f"%(prog)s {VIBEPAPER_VERSION}",
    )
    subparsers = parser.add_subparsers(dest="command")

    # -- build (default) ----------------------------------------------------
    build_parser = subparsers.add_parser(
        "build",
        help="Build a Word document from Markdown paper sections.",
        description=(
            "Build a Word document from Markdown paper sections.\n\n"
            "Three ways to specify which files to build:\n"
            "  1. paper.toml config file (default, if present)\n"
            "  2. --sections-file order.txt  (plain text list of .md files)\n"
            "  3. vibepaper build intro.md methods.md results.md  (positional args)"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_build_args(build_parser)

    # -- fetch-csl ----------------------------------------------------------
    fetch_csl_parser = subparsers.add_parser(
        "fetch-csl",
        help="Download a CSL citation style from zotero.org/styles.",
        description=(
            "Download a CSL citation style file from zotero.org/styles "
            "and save it to your paper directory.\n\n"
            "Example:\n"
            "  vibepaper fetch-csl vancouver\n"
            "  vibepaper fetch-csl nature\n"
            "  vibepaper fetch-csl biomed-central\n\n"
            "Browse all available styles at https://www.zotero.org/styles"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    fetch_csl_parser.add_argument(
        "style",
        help="Style name as it appears in the Zotero URL (e.g. vancouver, nature, apa).",
    )
    fetch_csl_parser.add_argument(
        "--output", "-o", metavar="FILE",
        help="Output path (default: paper/<style>.csl).",
    )

    # -- wrap ---------------------------------------------------------------
    wrap_parser = subparsers.add_parser(
        "wrap",
        help="Wrap long lines in Markdown files.",
        description=(
            "Wrap long lines in Markdown files without breaking template expressions.\n\n"
            "Treats {{ ... }} template expressions as atomic tokens that are never\n"
            "split across lines. Preserves headings, blank lines, list items, and\n"
            "indentation."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    wrap_parser.add_argument(
        "files", nargs="+", type=Path, help="Markdown files to wrap",
    )
    wrap_parser.add_argument(
        "-w", "--width", type=int, default=88, help="Max line width (default: 88)",
    )
    wrap_parser.add_argument(
        "--check", action="store_true", help="Check only; exit 1 if changes needed",
    )

    # -- diff ---------------------------------------------------------------
    diff_parser = subparsers.add_parser(
        "diff",
        help="Show paragraph-level changes since last build.",
        description=(
            "Compare the current rendered output against the cached previous\n"
            "render and show which facts changed (by name, with where the paper\n"
            "uses them), which sentences use a changed fact beside claim words\n"
            "that no word filter or assert checks (see 'vibepaper lint'), and\n"
            "which paragraphs changed. Run 'vibepaper build' first to establish\n"
            "a baseline."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    diff_parser.add_argument(
        "--config", default="paper.toml", metavar="FILE",
        help="paper.toml config file (default: paper.toml in cwd).",
    )
    diff_parser.add_argument(
        "--facts-dir", metavar="DIR",
        help="Facts directory (overrides paper.toml).",
    )
    against = diff_parser.add_mutually_exclusive_group()
    against.add_argument(
        "--against", metavar="REF",
        help="Compare the facts with those committed at git REF (e.g. main, HEAD~1) "
             "instead of the last build: a before/after table for a re-run PR.",
    )
    against.add_argument(
        "--against-dir", metavar="DIR",
        help="Compare the facts with another facts directory (e.g. a second run, "
             "to expose non-determinism).",
    )
    diff_parser.add_argument(
        "--format", choices=["text", "md"], default="text",
        help="Output format for --against/--against-dir (md: a Markdown table).",
    )

    # -- lint ---------------------------------------------------------------
    lint_parser = subparsers.add_parser(
        "lint",
        help="List claim words next to facts that no word filter or assert checks.",
        description=(
            "List every sentence that references a {{ fact }} and contains a claim\n"
            "word (rises, falls, within, nearly, all, every, dominated, ...) that\n"
            "nothing covers: no word filter (approx, within_pct, fold, ...) on a fact\n"
            "the word is about (one in its clause, else the nearest), and no\n"
            "{% assert %} in the paragraph that reads one or quotes the word in its\n"
            "message. Add {# lint-ok: reason #} to a sentence to accept its\n"
            "wording as-is ({# lint-ok(word): ... #} accepts one word in the\n"
            "paragraph, {# lint-ok-paragraph: ... #} the whole paragraph).\n\n"
            "When facts are available, also flags facts that round to 100.0 / 0.0\n"
            "beside a totality word ('every', 'none').\n\n"
            "A section's claims sidecar (results.claims.toml beside results.md)\n"
            "covers the claim words its quotes span; a quote that no longer matches\n"
            "one sentence is flagged. [limits] in paper.toml (journal word limits)\n"
            "are checked too.\n\n"
            "Lints the sections in paper.toml, or the FILE.md arguments."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    lint_parser.add_argument(
        "files", nargs="*", type=Path, metavar="FILE.md",
        help="Markdown files to lint (default: sections in paper.toml).",
    )
    lint_parser.add_argument(
        "--config", default="paper.toml", metavar="FILE",
        help="paper.toml config file (default: paper.toml in cwd).",
    )
    lint_parser.add_argument(
        "--facts-dir", metavar="DIR",
        help="Facts directory for the rounding check (overrides paper.toml).",
    )
    lint_parser.add_argument(
        "--numbers", action="store_true",
        help="Also flag result-like numbers (decimals, 12%%, 0.3 pp, 4-fold, 100x) typed "
             "into prose and tables (headings and code are skipped). Accept design values with [lint] "
             "allowed_numbers in paper.toml or {# lint-ok #}.",
    )
    lint_parser.add_argument(
        "--unused", action="store_true",
        help="Also list facts the paper never references (skip some with [lint] unused_ok "
             "in paper.toml).",
    )
    lint_parser.add_argument(
        "--check", action="store_true",
        help="Exit 1 if anything is flagged (for CI). Notes do not fail.",
    )
    lint_parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="List every hand-typed table cell and every unused fact, instead of a "
             "summary per table and per facts file.",
    )

    # -- check --------------------------------------------------------------
    check_parser = subparsers.add_parser(
        "check",
        help="Evaluate every {%% assert %%} against the facts that exist, without a build.",
        description=(
            "Evaluate every {% assert %} in the sections against the facts that\n"
            "exist now, without rendering the paper. Each is reported as PASS,\n"
            "FAIL (with the fact values it reads), MISSING (its facts file or\n"
            "field isn't there yet) or ERROR. Useful while slow analysis rules\n"
            "are still running, and in CI with partial facts.\n\n"
            "Asserts in {% include %}d files are not checked.\n\n"
            "Checks the sections in paper.toml, or the FILE.md arguments."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    check_parser.add_argument(
        "files", nargs="*", type=Path, metavar="FILE.md",
        help="Markdown files to check (default: sections in paper.toml).",
    )
    check_parser.add_argument(
        "--config", default="paper.toml", metavar="FILE",
        help="paper.toml config file (default: paper.toml in cwd).",
    )
    check_parser.add_argument(
        "--facts-dir", metavar="DIR",
        help="Facts directory (overrides paper.toml).",
    )
    check_parser.add_argument(
        "--check", action="store_true",
        help="Exit 1 if any assert is FAIL or ERROR (MISSING does not fail).",
    )

    # -- claims -------------------------------------------------------------
    claims_parser = subparsers.add_parser(
        "claims",
        help="Show or create claims sidecars (results.claims.toml beside results.md).",
        description=(
            "Claims sidecars keep a section's asserts and lint-oks beside it\n"
            "instead of inside the prose. Each [[claim]] quotes the wording it\n"
            "checks; lint matches the quote to one sentence of the section.\n\n"
            "  vibepaper claims show [FILE.md ...]     prose with its checks interleaved\n"
            "  vibepaper claims extract [FILE.md ...]  move inline {% assert %} and\n"
            "                                          {# lint-ok #} tags into the sidecar\n\n"
            "extract lints each section before and after, and refuses to write if the\n"
            "result has more findings (use --force to write anyway)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    claims_parser.add_argument("action", choices=["show", "extract"])
    claims_parser.add_argument(
        "files", nargs="*", type=Path, metavar="FILE.md",
        help="Sections (default: sections in paper.toml).",
    )
    claims_parser.add_argument(
        "--config", default="paper.toml", metavar="FILE",
        help="paper.toml config file (default: paper.toml in cwd).",
    )
    claims_parser.add_argument(
        "--facts-dir", metavar="DIR",
        help="Facts directory (overrides paper.toml).",
    )
    claims_parser.add_argument(
        "--dry-run", action="store_true",
        help="extract: print the sidecar entries and change nothing.",
    )
    claims_parser.add_argument(
        "--force", action="store_true",
        help="extract: write even if lint finds more after than before.",
    )

    # -- wordcount ----------------------------------------------------------
    wordcount_parser = subparsers.add_parser(
        "wordcount",
        help="Count the words of each section and check [limits] in paper.toml.",
        description=(
            "Count the words of each section as the paper renders it (facts and\n"
            "word filters filled in), leaving out headings, tables, code,\n"
            "citations and figure captions. Then check each [limits] entry of\n"
            "paper.toml, e.g.\n\n"
            "  [limits]\n"
            "  abstract = { file = \"paper/abstract.md\", max_words = 250 }\n"
            "  legends  = { files = [\"paper/figures.md\"], max_words = 300, each = \"figure\" }"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    wordcount_parser.add_argument(
        "files", nargs="*", type=Path, metavar="FILE.md",
        help="Sections to count (default: sections in paper.toml).",
    )
    wordcount_parser.add_argument(
        "--config", default="paper.toml", metavar="FILE",
        help="paper.toml config file (default: paper.toml in cwd).",
    )
    wordcount_parser.add_argument(
        "--facts-dir", metavar="DIR",
        help="Facts directory (overrides paper.toml).",
    )
    wordcount_parser.add_argument(
        "--check", action="store_true",
        help="Exit 1 if a [limits] entry is exceeded.",
    )

    # -- freeze -------------------------------------------------------------
    freeze_parser = subparsers.add_parser(
        "freeze",
        help="Keep facts at their current values through later re-runs.",
        description=(
            "Record facts that are deliberately not re-measured (a benchmark\n"
            "against a remote service, results from cached responses, a table\n"
            "frozen at submission) in paper/frozen_facts.csv, with a reason.\n"
            "Every command applies that file on top of the facts CSVs, so the\n"
            "values survive re-runs. Commit the file with the paper.\n\n"
            "Example:\n"
            "  vibepaper freeze benchmark.uta_remote_tps benchmark.uta_remote_n \\\n"
            "      --reason 'public UTA, measured 2025-06; not re-run'\n"
            "  vibepaper freeze --remove benchmark.uta_remote_n\n"
            "  vibepaper freeze literature.kit_lod --value 0.003 --type fraction \\\n"
            "      --reason 'Smith 2020, Table 2'"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    freeze_parser.add_argument("facts", nargs="+", metavar="NS.FIELD", help="Facts to freeze.")
    freeze_parser.add_argument("--reason", default="", help="Why the value is kept (recommended).")
    freeze_parser.add_argument(
        "--value", metavar="VALUE",
        help="Record this value instead of the current one, for a fact no facts CSV has "
             "(e.g. a value cited from another paper). One fact at a time.")
    freeze_parser.add_argument(
        "--type", dest="fact_type", default="", metavar="TYPE",
        help="Type the frozen value: fraction, fraction_delta, percent, pvalue, count, ratio or text.")
    freeze_parser.add_argument("--remove", action="store_true",
                               help="Unfreeze: drop the facts from the frozen file.")
    freeze_parser.add_argument(
        "--config", default="paper.toml", metavar="FILE",
        help="paper.toml config file (default: paper.toml in cwd).",
    )
    freeze_parser.add_argument(
        "--facts-dir", metavar="DIR",
        help="Facts directory to take current values from (overrides paper.toml).",
    )

    # -- sync ---------------------------------------------------------------
    sync_parser = subparsers.add_parser(
        "sync",
        help="Sync changes to a Google Doc as suggestions.",
        description=(
            "Push paragraph-level changes to a Google Doc as tracked-change\n"
            "suggestions. On first run, creates a new Google Doc. On subsequent\n"
            "runs, computes a diff against the last-synced version and pushes\n"
            "only changed paragraphs.\n\n"
            "Requires .vibepaper/credentials.json: an OAuth client secret of type\n"
            "'Desktop app' from Google Cloud Console, with the Google Docs API\n"
            "enabled. Will open a browser for authentication on first use.\n"
            ".vibepaper/ holds secrets — keep it out of git.\n"
            "Setup: https://github.com/SACGF/vibepaper#setting-up-google-docs-sync\n\n"
            "Install sync dependencies:  pip install vibepaper[sync]"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sync_parser.add_argument(
        "--config", default="paper.toml", metavar="FILE",
        help="paper.toml config file (default: paper.toml in cwd).",
    )
    sync_parser.add_argument(
        "--dry-run", action="store_true",
        help="Show what would be synced without making changes.",
    )
    sync_parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Print detailed progress.",
    )

    # -- Parse --------------------------------------------------------------
    # If the first arg doesn't look like a subcommand, treat it as a build.
    # This keeps `vibepaper paper.toml` and `vibepaper intro.md` working.
    known_commands = {"build", "fetch-csl", "wrap", "diff", "lint", "check", "claims",
                      "wordcount", "freeze", "sync",
                      "-h", "--help", "-V", "--version"}
    if len(sys.argv) > 1 and sys.argv[1] not in known_commands:
        args = build_parser.parse_args(sys.argv[1:])
        args.command = "build"
    else:
        args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        sys.exit(0)

    try:
        _dispatch(args)
    except (ConfigError, TemplateRenderError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)


def _dispatch(args):
    if args.command == "build":
        _run_build(args)
    elif args.command == "fetch-csl":
        _run_fetch_csl(args)
    elif args.command == "wrap":
        _run_wrap(args)
    elif args.command == "diff":
        _run_diff(args)
    elif args.command == "lint":
        _run_lint(args)
    elif args.command == "check":
        _run_check(args)
    elif args.command == "claims":
        _run_claims(args)
    elif args.command == "wordcount":
        _run_wordcount(args)
    elif args.command == "freeze":
        _run_freeze(args)
    elif args.command == "sync":
        _run_sync(args)


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

def _add_build_args(parser):
    """Register arguments shared by the build subcommand."""
    # --- Input ---
    parser.add_argument(
        "sections", nargs="*", metavar="FILE.md",
        help="Markdown files to build in order. Skips paper.toml sections list.",
    )
    parser.add_argument(
        "--sections-file", metavar="FILE",
        help="Plain text file listing .md paths in order, one per line.",
    )
    parser.add_argument(
        "--config", default="paper.toml", metavar="FILE",
        help="paper.toml config file (default: paper.toml in cwd).",
    )

    # --- Data ---
    parser.add_argument(
        "--data", metavar="JSON",
        help=(
            "Extra template context as a JSON file path or inline JSON dict. "
            "Merged on top of facts CSVs. "
            "Example: --data '{\"n\": 100}' or --data stats.json"
        ),
    )
    parser.add_argument(
        "--facts-dir", metavar="DIR",
        help="Directory of facts CSVs (overrides paper.toml / default).",
    )

    # --- Output ---
    parser.add_argument(
        "--output-dir", metavar="DIR",
        help="Directory for output .docx files.",
    )
    parser.add_argument(
        "--name", metavar="NAME",
        help="Output filename stem, e.g. 'my_paper' produces my_paper_2025-01-01.docx.",
    )
    parser.add_argument(
        "--combined", action="store_true",
        help="Append supplementary into the main document instead of a separate file.",
    )
    parser.add_argument(
        "--pdf", action="store_true",
        help="Also produce a PDF alongside each .docx (errors if the toolchain is missing).",
    )
    parser.add_argument(
        "--pdf-if-available", action="store_true",
        help="Produce a PDF when the weasyprint toolchain is present; otherwise warn and skip it.",
    )
    parser.add_argument(
        "--is-pdf-available", action="store_true",
        help="Probe whether the PDF toolchain is usable; print yes/no and exit (0 if yes, 1 if no).",
    )
    parser.add_argument(
        "--md", action="store_true",
        help="Also write rendered markdown (all templates resolved) alongside each .docx.",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Print detailed progress (section rendering, pandoc invocation, etc.).",
    )


def _run_build(args):
    level = logging.DEBUG if args.verbose else logging.WARNING
    logging.basicConfig(level=level, format="%(message)s")

    # --- Probe mode: report PDF toolchain availability and exit ---
    if args.is_pdf_available:
        reason = pdf_toolchain_error()
        if reason is None:
            print("yes")
            sys.exit(0)
        print(f"no: {reason}", file=sys.stderr)
        sys.exit(1)

    # --- Determine sections and project_root ---
    if args.sections:
        sections = [str(Path(s).resolve()) for s in args.sections]
        project_root = Path.cwd()
        config = minimal_config(sections, name=args.name)

    elif args.sections_file:
        sections_path = Path(args.sections_file).resolve()
        sections = load_sections_file(sections_path)
        project_root = Path.cwd()
        config = minimal_config(sections, name=args.name)

    else:
        config_path = Path(args.config).resolve()
        if not config_path.exists():
            print(
                f"error: {config_path} not found.\n"
                "Pass .md files directly, use --sections-file, or create a paper.toml.",
                file=sys.stderr,
            )
            sys.exit(1)
        config = load_config(config_path)
        project_root = config_path.parent
        if args.name:
            config["name"] = args.name

    if args.facts_dir:
        # Relative to the working directory, as lint/check/diff take it (issue #49)
        config["facts_dir"] = str(Path(args.facts_dir).resolve())

    output_dir = (
        Path(args.output_dir).resolve()
        if args.output_dir
        else project_root / config["output_dir"]
    )

    extra_context = load_json_data(args.data) if args.data else None

    try:
        run_build(config, project_root, output_dir, combined=args.combined,
                  extra_context=extra_context, pdf=args.pdf, md=args.md,
                  pdf_if_available=args.pdf_if_available)
    except (PdfToolchainError, TemplateRenderError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# fetch-csl
# ---------------------------------------------------------------------------

def _run_fetch_csl(args):
    style = args.style
    output = Path(args.output) if args.output else Path(f"paper/{style}.csl")
    url = f"https://www.zotero.org/styles/{style}"

    print(f"Fetching {url} ...")
    try:
        with urllib.request.urlopen(url) as response:
            content = response.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            print(
                f"error: style '{style}' not found.\n"
                "Browse available styles at https://www.zotero.org/styles",
                file=sys.stderr,
            )
            sys.exit(1)
        raise

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(content)
    print(f"Saved {output} — commit this to your repo.")


# ---------------------------------------------------------------------------
# wrap
# ---------------------------------------------------------------------------

def _run_wrap(args):
    from .wrap_markdown import wrap_file

    would_change = False
    for path in args.files:
        original = path.read_text()
        wrapped = wrap_file(original, args.width)
        if original != wrapped:
            would_change = True
            if args.check:
                print(f"would wrap: {path}")
            else:
                path.write_text(wrapped)
                print(f"wrapped: {path}")
        else:
            if not args.check:
                print(f"unchanged: {path}")

    if args.check and would_change:
        sys.exit(1)


# ---------------------------------------------------------------------------
# diff
# ---------------------------------------------------------------------------

def _facts_context(facts_dir: Path, config: dict | None = None,
                   project_root: Path | None = None) -> dict:
    """Template context from a facts directory, as ``build`` assembles it:
    the facts CSVs, then the paper's frozen facts on top (issue #14)."""
    from .frozen import apply_frozen
    from .render import load_facts

    context: dict = {"facts_dir": str(facts_dir)}
    if facts_dir.exists():
        context.update(load_facts(facts_dir))
    if config is not None:
        try:
            apply_frozen(context, _frozen_path(config, project_root))
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    return context


def _frozen_path(config: dict, project_root: Path) -> Path:
    p = Path(config.get("frozen_facts", "paper/frozen_facts.csv"))
    return p if p.is_absolute() else project_root / p


def _paper_env(project_root: Path, config: dict, facts_dir: Path):
    from .render import make_jinja_env
    from .words import DEFAULT_SPELL_OUT_UP_TO

    return make_jinja_env(
        project_root,
        extra_search_paths=[facts_dir] if facts_dir.exists() else None,
        spell_out_up_to=config.get("spell_out_up_to", DEFAULT_SPELL_OUT_UP_TO),
        claims=config.get("claims"),
    )


def _source_texts(project_root: Path, sections: list[str]) -> dict[str, str]:
    texts = {}
    for section in sections:
        path = Path(section) if Path(section).is_absolute() else project_root / section
        if path.exists():
            try:
                name = str(path.relative_to(project_root))
            except ValueError:
                name = str(path)
            texts[name] = path.read_text()
    return texts


def _run_diff(args):
    from .diff import (
        load_cache, concatenate_sections, diff_paragraphs, format_diff,
        load_facts_cache, flatten_facts, diff_facts, find_fact_references,
        format_fact_changes, format_stale_wording,
    )
    from .lint import lint_files
    from .render import render_file as render_jinja
    from .tables import process_file as render_tables

    config_path = Path(args.config).resolve()
    if not config_path.exists():
        print(f"error: {config_path} not found.", file=sys.stderr)
        sys.exit(1)

    config = load_config(config_path)
    project_root = config_path.parent
    build_dir = project_root / config["build_dir"]
    build_paper = build_dir / "paper"
    if args.facts_dir:
        facts_dir = Path(args.facts_dir).resolve()
    else:
        facts_dir = project_root / config["facts_dir"]
    all_sections = config["sections"] + config["supplementary"]

    if args.against or args.against_dir:
        _diff_against(args, config, project_root, facts_dir, all_sections)
        return

    old_text = load_cache(build_dir)
    if old_text is None:
        print(
            "No cached render found. Run 'vibepaper build' at least once first.",
            file=sys.stderr,
        )
        sys.exit(1)
    old_facts = load_facts_cache(build_dir)

    # Re-render current state (Jinja2 + tables, no pandoc)
    build_jinja = build_dir / "jinja" / "paper"

    context = _facts_context(facts_dir, config, project_root)
    jinja_env = _paper_env(project_root, config, facts_dir)

    try:
        for section in all_sections:
            section_path = project_root / section
            render_jinja(section_path, build_jinja, context, jinja_env)
    except TemplateRenderError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    for section in all_sections:
        section_name = Path(section).name
        render_tables(build_jinja / section_name, build_paper, project_root)

    # Which facts changed, by name, and where the paper uses them
    if old_facts is not None:
        fact_changes = diff_facts(old_facts, flatten_facts(context))
        find_fact_references(fact_changes, _source_texts(project_root, all_sections))
        report = format_fact_changes(fact_changes)
        if report:
            print(report)
        _print_provenance_changes(old_facts, flatten_facts(context))
        if fact_changes:
            paths = [project_root / s for s in all_sections]
            stale = format_stale_wording(lint_files(paths, project_root), fact_changes)
            if stale:
                print(stale)

    new_text = concatenate_sections(build_paper, all_sections)
    changes = diff_paragraphs(old_text, new_text)
    print(format_diff(changes))


def _print_provenance_changes(old_flat: dict, new_flat: dict):
    from .provenance import provenance_changes

    changes = provenance_changes(old_flat, new_flat)
    if changes:
        print(f"Provenance changed for {len(changes)} facts file(s):")
        print("\n".join("  " + c for c in changes) + "\n")


def _diff_against(args, config, project_root, facts_dir, all_sections):
    """``diff --against REF`` / ``--against-dir DIR``: before/after facts table."""
    import tempfile
    from .diff import compare_facts, diff_facts, flatten_facts, format_compare, \
        format_stale_wording, facts_at_ref
    from .lint import lint_files

    with tempfile.TemporaryDirectory() as tmp:
        if args.against:
            try:
                old_dir = facts_at_ref(facts_dir, args.against, Path(tmp))
            except ValueError as e:
                print(f"error: {e}", file=sys.stderr)
                sys.exit(1)
            label = args.against
        else:
            old_dir = Path(args.against_dir).resolve()
            if not old_dir.is_dir():
                print(f"error: {old_dir} is not a directory.", file=sys.stderr)
                sys.exit(1)
            label = args.against_dir
        old_context = _facts_context(old_dir, config, project_root)

    new_context = _facts_context(facts_dir, config, project_root)
    env = _paper_env(project_root, config, facts_dir)
    sources = _source_texts(project_root, all_sections)
    changed, same, unreferenced = compare_facts(old_context, new_context, sources, env)
    print(format_compare(changed, same, unreferenced, label, args.format))
    _print_provenance_changes(flatten_facts(old_context), flatten_facts(new_context))
    if args.format == "text" and changed:
        fact_changes = [c for c in diff_facts(flatten_facts(old_context), flatten_facts(new_context))
                        if c.name in {r.name for r in changed}]
        stale = format_stale_wording(
            lint_files([project_root / s for s in all_sections], project_root), fact_changes)
        if stale:
            print(stale)


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------

def _section_inputs(args):
    """(config, project_root, section paths, facts_dir) for lint and check:
    the FILE.md arguments or paper.toml's sections, and --facts-dir or
    paper.toml's facts_dir."""
    config_path = Path(args.config).resolve()
    if config_path.exists():
        config = load_config(config_path)
        project_root = config_path.parent
    else:
        if not args.files:
            print(
                f"error: {config_path} not found. Pass .md files or create a paper.toml.",
                file=sys.stderr,
            )
            sys.exit(1)
        config = minimal_config([str(f) for f in args.files])
        project_root = Path.cwd()

    if args.files:
        paths = [f.resolve() for f in args.files]
    else:
        paths = [
            Path(s) if Path(s).is_absolute() else project_root / s
            for s in config["sections"] + config["supplementary"]
        ]

    facts_dir = Path(args.facts_dir) if args.facts_dir else Path(config["facts_dir"])
    if not facts_dir.is_absolute():
        facts_dir = (Path.cwd() if args.facts_dir else project_root) / facts_dir
    return config, project_root, paths, facts_dir


def _run_lint(args):
    from .lint import format_findings, line_ending_issues, lint_files, unused_facts

    config, project_root, paths, facts_dir = _section_inputs(args)
    env = context = None
    if facts_dir.exists():
        context = _facts_context(facts_dir, config, project_root)
        env = _paper_env(project_root, config, facts_dir)

    allowed = config.get("lint_allowed_numbers", [])
    matched: set = set()
    findings = lint_files(paths, project_root, env, context, numbers=args.numbers,
                          allowed_numbers=allowed, verbose=args.verbose, matched_allowed=matched)
    findings.extend(_limit_findings(config, project_root, env, context, args.files))
    print(format_findings(findings))
    notes = []
    if facts_dir.exists():
        endings = line_ending_issues(facts_dir, project_root)
        if endings:
            print(
                "\nFacts CSVs with inconsistent line endings (a regenerated file "
                "then diffs on every line;\nwrite with csv.writer(f, "
                "lineterminator=\"\\n\") or pandas to_csv):"
            )
            print("\n".join("  " + e for e in endings))
        notes.extend(_missing_namespace_notes(paths, project_root, env, context))
        notes.extend(_provenance_notes(context))
    else:
        notes.append(f"facts directory {_rel(facts_dir, project_root)} not found: the rounding, "
                     "type, provenance and stale lint-ok checks did not run")
    if args.numbers:
        from .lint import _normalise_number
        stale = [a for a in allowed if _normalise_number(a) not in matched]
        if stale:
            notes.append("[lint] allowed_numbers entries that match no number in the paper "
                         "(remove them): " + ", ".join(repr(a) for a in stale))
    unused = []
    if args.unused:
        if context is None:
            print(f"\n--unused needs facts; {facts_dir} not found.", file=sys.stderr)
        else:
            unused_ok = config.get("lint_unused_ok", [])
            unused = unused_facts(context, paths, project_root, facts_dir, unused_ok)
            if unused:
                print(f"\n{len(unused)} fact(s) the paper never references "
                      "(use them, or list them under [lint] unused_ok in paper.toml):")
                print(_format_unused(unused, context, args.verbose))
            else:
                print("\nEvery fact is referenced.")
            stale_globs, unloaded = _stale_unused_ok(unused_ok, context)
            if stale_globs:
                notes.append("[lint] unused_ok patterns that match no fact (remove them): "
                             + ", ".join(repr(g) for g in stale_globs))
            if unloaded:
                notes.append("[lint] unused_ok patterns not checked, as no facts CSV for "
                             "their namespace is loaded: "
                             + ", ".join(repr(g) for g in unloaded))
    if notes:
        print("\nNotes (these do not fail --check):")
        print("\n".join("  " + n for n in notes))
    if args.check and (findings or unused):
        sys.exit(1)


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _limit_findings(config, project_root, env, context, files) -> list:
    """[limits] exceeded, as lint findings (issue #47). Skipped when lint is
    given FILE.md arguments."""
    from .limits import count_limits
    from .lint import Finding

    if files or not config.get("limits"):
        return []
    out = []
    for c in count_limits(config["limits"], project_root, env, context):
        if not c.ok:
            out.append(Finding(c.file, c.line, "limit", c.limit.name, detail=c.format()))
    return out


def _missing_namespace_notes(paths, project_root, env, context) -> list[str]:
    """Facts namespaces the sections use that the facts directory lacks
    (issue #45). ``check`` and ``build`` report them as MISSING / errors."""
    from jinja2 import meta

    missing: dict = {}
    for path in paths:
        if not path.exists():
            continue
        try:
            names = meta.find_undeclared_variables(env.parse(path.read_text()))
        except Exception:
            continue
        for n in names - set(context):
            missing.setdefault(n, []).append(_rel(path, project_root))
    return [f"'{n}' is used in {', '.join(sorted(set(files)))} but there is no {n}.csv in the "
            "facts directory" for n, files in sorted(missing.items())]


def _provenance_notes(context) -> list[str]:
    namespaces = [v for k, v in context.items() if isinstance(v, dict)]
    if namespaces and not any("_prov" in v for v in namespaces):
        return ["no facts file has a .provenance.json sidecar, so the mixed-tool-version "
                "check did not run (see the README's \"Facts provenance\")"]
    return []


def _stale_unused_ok(globs, context) -> tuple[list[str], list[str]]:
    """``(stale, unloaded)``: globs that match no fact, and globs whose
    namespace part (before the first ".") matches no loaded facts file. An
    unloaded glob isn't stale: its CSV may just not be produced yet (a local
    checkout without the slow producers, CI with no facts), and removing it
    brings back --unused findings after a full run (issue #57). A glob with no
    "." can match any namespace, so it is checked against every fact."""
    import fnmatch

    namespaces = [ns for ns, v in context.items() if isinstance(v, dict)]
    names = [f"{ns}.{f}" for ns in namespaces for f in context[ns]]
    stale, unloaded = [], []
    for g in globs:
        if any(fnmatch.fnmatchcase(n, g) for n in names):
            continue
        ns_glob, dot, _ = g.partition(".")
        if dot and not any(fnmatch.fnmatchcase(ns, ns_glob) for ns in namespaces):
            unloaded.append(g)
        else:
            stale.append(g)
    return stale, unloaded


def _format_unused(unused: list[str], context: dict, verbose: bool) -> str:
    """One line per facts file with its unused count, listing the facts when
    there are few; every fact with -v (issue #45)."""
    if verbose:
        return "\n".join("  " + u for u in unused)
    by_ns: dict = {}
    for u in unused:
        ns, _, f = u.partition(".")
        by_ns.setdefault(ns, []).append(f)
    lines = []
    for ns, fields in by_ns.items():
        total = sum(1 for k in context.get(ns, {}) if not str(k).startswith("_"))
        if len(fields) <= 3:
            lines.append(f"  {ns}: " + ", ".join(fields))
        else:
            lines.append(f"  {ns}: {len(fields)} of {total} unused ({', '.join(fields[:3])}, ...)")
    if len(by_ns) < len(unused):
        lines.append("  (-v lists every fact)")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def _run_check(args):
    from .check import check_files, format_results

    config, project_root, paths, facts_dir = _section_inputs(args)
    if not facts_dir.exists():
        print(f"warning: facts directory {facts_dir} not found; every assert will be MISSING.",
              file=sys.stderr)
    context = _facts_context(facts_dir, config, project_root)
    env = _paper_env(project_root, config, facts_dir)
    results = check_files(paths, project_root, env, context)
    print(format_results(results))
    if args.check and any(r.status in ("FAIL", "ERROR") for r in results):
        sys.exit(1)


# ---------------------------------------------------------------------------
# claims
# ---------------------------------------------------------------------------

def _run_claims(args):
    from .extract import extract, show, write
    from .lint import lint_files

    config, project_root, paths, facts_dir = _section_inputs(args)
    if args.action == "show":
        for path in paths:
            if path.exists():
                print(show(path, project_root))
                print()
        return

    context = _facts_context(facts_dir, config, project_root) if facts_dir.exists() else None
    env = _paper_env(project_root, config, facts_dir)
    allowed = config.get("lint_allowed_numbers", [])
    total = {"claims": 0, "checks": 0, "oks": 0}
    for path in paths:
        if not path.exists():
            continue
        before = lint_files([path], project_root, env, context, numbers=True, allowed_numbers=allowed)
        res = extract(path, project_root, env, context, allowed)
        if not res.toml and not res.dropped:
            print(f"{res.file}: no inline asserts or lint-oks")
            continue
        for t in res.kept:
            print(f"{res.file}:{t.line}: left inline (inside a {{% for %}} loop)")
        for t in res.dropped:
            print(f"{res.file}:{t.line}: dropped a lint-ok that accepts nothing: {' '.join(t.text.split())}")
        if args.dry_run:
            print(f"# {res.sidecar}\n{res.toml}")
            continue
        from .sidecar import sidecar_path
        old_text = path.read_text()
        side = sidecar_path(path)
        old_side = side.read_text() if side.exists() else None
        write(res, path)
        after = lint_files([path], project_root, env, context, numbers=True, allowed_numbers=allowed)
        # Any finding that wasn't there before blocks the write, even when
        # dropped stale lint-oks keep the total level (issue #51).
        new = _new_findings(before, after)
        if new and not args.force:
            path.write_text(old_text)
            if old_side is None:
                side.unlink(missing_ok=True)
            else:
                side.write_text(old_side)
            print(f"{res.file}: not written: {len(new)} finding(s) that were not there before "
                  "(--dry-run shows the entries, --force writes anyway):")
            from .lint import format_findings
            print(format_findings(new))
            continue
        print(f"{res.file}: {res.claims} claim(s), {res.checks} check(s), {res.oks} ok(s) → "
              f"{res.sidecar}; lint findings {len(before)} → {len(after)}")
        for k in total:
            total[k] += getattr(res, k)
    if not args.dry_run:
        print(f"Moved {total['claims']} claim(s), {total['checks']} check(s) and {total['oks']} ok(s). "
              "Review the quotes, then run vibepaper lint and vibepaper check.")


def _new_findings(before: list, after: list) -> list:
    """Findings in ``after`` with no counterpart in ``before``, matched by
    kind, words and sentence text (lines move when tags are removed)."""
    import re as _re
    from collections import Counter

    def key(f):
        text = _re.sub(r"\{#.*?#\}|\{%.*?%\}", "", f.sentence, flags=_re.S)
        text = _re.sub(r"\s+(?=[,.;:!?)\]])|(?<=[(\[])\s+", "", " ".join(text.split()))
        return (f.kind, tuple(f.words), text if f.kind in ("unchecked", "number", "rounding") else f.detail)

    seen = Counter(key(f) for f in before if f.kind not in ("lint-ok", "claims"))
    out = []
    for f in after:
        k = key(f)
        if seen[k]:
            seen[k] -= 1
        else:
            out.append(f)
    return out


# ---------------------------------------------------------------------------
# wordcount
# ---------------------------------------------------------------------------

def _run_wordcount(args):
    from .limits import count_limits, count_sections

    config, project_root, paths, facts_dir = _section_inputs(args)
    env = context = None
    if facts_dir.exists():
        context = _facts_context(facts_dir, config, project_root)
        env = _paper_env(project_root, config, facts_dir)
    counts = count_sections(paths, project_root, env, context)
    width = max((len(c.file) for c in counts), default=10)
    for c in counts:
        figs = f"   ({len(c.figures)} figure caption(s))" if c.figures else ""
        print(f"{c.file:<{width}}  {'~' if c.estimate else ' '}{c.words:>7,}{figs}")
    total = sum(c.words for c in counts)
    print(f"{'total':<{width}}  {'~' if any(c.estimate for c in counts) else ' '}{total:>7,}")
    if any(c.estimate for c in counts):
        print("~ estimate: the section could not be rendered (facts missing), so each {{ fact }} "
              "counted as one word")
    limits = count_limits(config.get("limits", []), project_root, env, context)
    if limits:
        print("\nLimits ([limits] in paper.toml):")
        for c in limits:
            print(("  ok    " if c.ok else "  OVER  " if c.over > 0 else "  UNDER ") + c.format())
    if args.check and any(not c.ok for c in limits):
        sys.exit(1)


# ---------------------------------------------------------------------------
# freeze
# ---------------------------------------------------------------------------

def _run_freeze(args):
    from .frozen import freeze, unfreeze

    config_path = Path(args.config).resolve()
    if not config_path.exists():
        print(f"error: {config_path} not found.", file=sys.stderr)
        sys.exit(1)
    config = load_config(config_path)
    project_root = config_path.parent
    path = _frozen_path(config, project_root)
    try:
        if args.remove:
            messages = unfreeze(path, args.facts)
        else:
            facts_dir = Path(args.facts_dir).resolve() if args.facts_dir \
                else project_root / config["facts_dir"]
            # Current values from the CSVs, not from the frozen file
            messages = freeze(path, _facts_context(facts_dir), args.facts, args.reason,
                              args.value, args.fact_type)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    for m in messages:
        print(m)
    print(f"Wrote {path} — commit it with the paper.")


# ---------------------------------------------------------------------------
# sync
# ---------------------------------------------------------------------------

def _run_sync(args):
    import hashlib
    from .diff import load_cache, diff_paragraphs, format_diff
    from .gdocs import (
        get_docs_service, create_doc, sync_to_doc,
        SyncState, save_synced_render, load_synced_render,
        credentials_tracked_by_git,
    )

    level = logging.DEBUG if args.verbose else logging.WARNING
    logging.basicConfig(level=level, format="%(message)s")

    config_path = Path(args.config).resolve()
    if not config_path.exists():
        print(f"error: {config_path} not found.", file=sys.stderr)
        sys.exit(1)

    config = load_config(config_path)
    project_root = config_path.parent
    build_dir = project_root / config["build_dir"]

    # Load current rendered markdown from build cache
    current_text = load_cache(build_dir)
    if current_text is None:
        print(
            "No cached render found. Run 'vibepaper build' first.",
            file=sys.stderr,
        )
        sys.exit(1)

    state = SyncState.load(project_root)

    if credentials_tracked_by_git(project_root):
        print(
            "WARNING: .vibepaper/ is not gitignored. It holds your OAuth client\n"
            "secret (credentials.json) and refresh token (token.json) — add\n"
            "'/.vibepaper/' to your project's .gitignore before committing.",
            file=sys.stderr,
        )

    try:
        service = get_docs_service(project_root)
    except (FileNotFoundError, ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)

    current_hash = hashlib.sha256(current_text.encode()).hexdigest()

    if state.doc_id is None:
        # First sync: create new Google Doc
        if args.dry_run:
            print("(dry run) Would create a new Google Doc.")
            return

        print("Creating new Google Doc...")
        title = f"{config['name']} — vibepaper sync"
        doc_id = create_doc(service, title, current_text)
        state.doc_id = doc_id
        state.doc_url = f"https://docs.google.com/document/d/{doc_id}/edit"
        state.save(project_root)
        save_synced_render(current_text, project_root)
        print(f"Created: {state.doc_url}")
        print("Share this doc with your collaborators.")
        return

    # Subsequent sync: diff against last-synced version
    old_text = load_synced_render(project_root)
    if old_text is None:
        print(
            "Last-synced render not found. The sync state may be corrupt.\n"
            "Delete .vibepaper/sync_state.json and re-sync to fix.",
            file=sys.stderr,
        )
        sys.exit(1)

    old_hash = hashlib.sha256(old_text.encode()).hexdigest()
    if old_hash == current_hash:
        print("No changes since last sync.")
        return

    changes = diff_paragraphs(old_text, current_text)
    if not changes:
        print("No paragraph-level changes detected.")
        save_synced_render(current_text, project_root)
        return

    print(format_diff(changes))

    if args.dry_run:
        print("(dry run — no changes pushed to Google Docs)")
        return

    print(f"Pushing {len(changes)} change(s) as suggestions...")
    applied = sync_to_doc(service, state.doc_id, changes)
    print(f"Applied {applied} suggestion(s) to {state.doc_url}")

    save_synced_render(current_text, project_root)
    print("Sync complete.")
