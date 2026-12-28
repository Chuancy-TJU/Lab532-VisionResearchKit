"""Deterministic static linter for LaTeX papers, logs, tables, and PDF page limits.

Pure Python stdlib core. Optional PyMuPDF (`fitz`) is lazy-imported only when
checking PDF page limits (`max_pages` is provided and a sibling/target PDF exists).
"""
from __future__ import annotations

import json
import pathlib
import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

PathLike = Union[str, pathlib.Path]

_JARGON_PATTERNS: Tuple[Tuple[str, str], ...] = (
    (r"\bTF32\b", "Hardware precision flag 'TF32' leaked into paper text"),
    (r"\bFP16\b", "Internal precision flag 'FP16' leaked into paper text"),
    (r"\bBF16\b", "Internal precision flag 'BF16' leaked into paper text"),
    (r"\bbatch_size\b", "Code identifier 'batch_size' leaked into paper text"),
    (r"\bckpt\b", "Abbreviation 'ckpt' leaked into paper text (use 'checkpoint')"),
    (r"\bseed\b", "Training knob 'seed' leaked into prose (move to reproducibility/appendix)"),
    (r"\bM0\b", "Internal baseline code 'M0' leaked into paper text"),
    (r"\b35-split\b", "Internal split shorthand '35-split' leaked into paper text"),
    (r"\bv\d+[-_][a-zA-Z0-9]+\b", "Internal experiment tag/version leaked into paper text"),
)
_SNAKE_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_LATEX_CMD_RE = re.compile(r"\\[a-zA-Z@]+")
_LABEL_RE = re.compile(r"\\label\{([^}]+)\}")
_REF_RE = re.compile(r"\\(?:ref|eqref|autoref|cref|Cref|pageref)\{([^}]+)\}")
_CITE_RE = re.compile(r"\\cite(?:p|t|alp|alt|author|year|num|s)?\*?(?:\[[^\]]*\])*\{([^}]+)\}")
_BIB_ENTRY_RE = re.compile(r"@\w+\s*\{\s*([^,\s]+)\s*,")
_SOURCE_RE = re.compile(r"%\s*@source\s*:\s*(.+)")
_LOWER_RE = re.compile(r"%\s*@lower_is_better\s*:\s*(.+)")
_ROW_RE = re.compile(r"%\s*@row\s*:\s*(.+)")
_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_SYMBOL_RE = re.compile(r"\$([^$]+)\$")
_OVERFULL_RE = re.compile(r"Overfull \\hbox \(([0-9.]+)pt too wide\)")
_UNDEF_CITE_RE = re.compile(r"LaTeX Warning: Citation `([^']+)' on page \d+ undefined")
_UNDEF_REF_RE = re.compile(r"LaTeX Warning: Reference `([^']+)' on page \d+ undefined")


@dataclass
class LintFinding:
    code: str
    severity: str  # "error" | "warn" | "info"
    file: str
    line: int
    message: str
    excerpt: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _strip_comments(line: str) -> str:
    """Strip unescaped LaTeX comments (`%...`) while keeping `\\%`."""
    out: List[str] = []
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "\\":
            out.append(line[i : i + 2])
            i += 2
            continue
        if ch == "%":
            break
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_tex_commands(text: str) -> str:
    text = re.sub(r"\\(?:cite\w*|ref|eqref|label|autoref|cref|Cref|input|include|includegraphics|url|href)\*?(?:\[[^\]]*\])*\{[^}]*\}", " ", text)
    text = re.sub(r"\$[^$]*\$", " MATH ", text)
    text = _LATEX_CMD_RE.sub(" ", text)
    text = text.replace("{", " ").replace("}", " ").replace("~", " ")
    return re.sub(r"\s+", " ", text).strip()


def _is_in_safe_tex_arg(line: str, start: int, end: int) -> bool:
    """Ignore snake_case inside \\label{}, \\ref{}, \\cite{}, \\includegraphics{}, \\input{}, math $...$."""
    prefix = line[:start]
    # Odd number of unescaped '$' before match => inside inline math.
    unesc_dollars = len(re.findall(r"(?<!\\)\$", prefix))
    if unesc_dollars % 2 == 1:
        return True
    # Check if immediately inside {...} of a path/ref/label/cite command.
    m = re.search(r"\\(?:label|ref|eqref|autoref|cref|Cref|pageref|cite\w*|includegraphics|input|include|bibliography|bibliographystyle|url|href|path)\*?(?:\[[^\]]*\])*\{[^}]*$", prefix)
    return m is not None


def extract_tex_symbols(tex_text: str) -> Set[str]:
    """Extract normalized math symbols / LaTeX identifiers from text for figure cross-checks."""
    symbols: Set[str] = set()
    for expr in _SYMBOL_RE.findall(tex_text):
        cleaned = expr.strip()
        if cleaned:
            symbols.add(re.sub(r"\s+", "", cleaned))
        for tok in re.findall(r"\\[a-zA-Z]+|[A-Za-z]+(?:_\{?[A-Za-z0-9]+\}?)?", cleaned):
            symbols.add(tok.replace("{", "").replace("}", ""))
    return symbols


def _collect_tex_and_bib(target: pathlib.Path) -> Tuple[List[pathlib.Path], List[pathlib.Path], pathlib.Path]:
    if target.is_file():
        root = target.parent
        tex_files = [target] if target.suffix.lower() == ".tex" else []
    else:
        root = target
        tex_files = sorted(p for p in root.rglob("*.tex") if p.is_file())
    bib_files = sorted(p for p in root.rglob("*.bib") if p.is_file())
    return tex_files, bib_files, root


def _parse_bib_keys(bib_files: Sequence[pathlib.Path]) -> Set[str]:
    keys: Set[str] = set()
    for bf in bib_files:
        try:
            text = bf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in _BIB_ENTRY_RE.finditer(text):
            keys.add(m.group(1).strip())
    return keys


def _resolve_metric_value(data: Any, key_path: str) -> Optional[float]:
    cur = data
    for part in key_path.strip().split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    if isinstance(cur, (int, float)):
        return float(cur)
    return None


def _check_table_annotations(
    tex_path: pathlib.Path,
    lines: Sequence[str],
    root: pathlib.Path,
    findings: List[LintFinding],
) -> None:
    """Verify LaTeX tables annotated with `% @source: path.json`, `% @row: ...`, `% @lower_is_better: ...`."""
    pending_source: Optional[pathlib.Path] = None
    pending_source_data: Any = None
    pending_row_keys: Optional[List[str]] = None
    lower_cols: Set[int] = set()
    in_tabular = False
    table_rows: List[Tuple[int, List[str], List[Optional[float]], List[bool]]] = []
    rel = tex_path.name

    for idx, raw in enumerate(lines, start=1):
        ms = _SOURCE_RE.search(raw)
        if ms:
            src_str = ms.group(1).strip()
            cand = pathlib.Path(src_str)
            if not cand.is_absolute():
                cand = (tex_path.parent / cand)
                if not cand.exists():
                    cand = root / src_str
            pending_source = cand
            lower_cols = set()
            pending_source_data = None
            if not cand.is_file():
                findings.append(LintFinding(
                    "table_source_missing", "warn", rel, idx,
                    f"@source JSON file not found: {src_str}", raw.strip(),
                ))
            else:
                try:
                    pending_source_data = json.loads(cand.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    findings.append(LintFinding(
                        "table_source_invalid", "error", rel, idx,
                        f"Failed to parse @source JSON '{src_str}': {exc}", raw.strip(),
                    ))
            continue

        ml = _LOWER_RE.search(raw)
        if ml:
            lower_cols = set()
            for tok in re.split(r"[,\s]+", ml.group(1).strip()):
                if tok.isdigit():
                    lower_cols.add(int(tok))
            continue

        if r"\begin{tabular}" in raw:
            in_tabular = True
            table_rows = []
            continue

        if r"\end{tabular}" in raw:
            if in_tabular and table_rows:
                # Check bold_not_best per column where >= 2 rows carry numeric values.
                max_cols = max(len(r[2]) for r in table_rows)
                for col in range(max_cols):
                    col_entries = [
                        (lineno, vals[col], bolds[col])
                        for lineno, _cells, vals, bolds in table_rows
                        if col < len(vals) and vals[col] is not None
                    ]
                    if len(col_entries) < 2:
                        continue
                    best_val = min(v for _, v, _ in col_entries) if col in lower_cols else max(v for _, v, _ in col_entries)
                    for lineno, val, is_bold in col_entries:
                        if is_bold and abs(val - best_val) > 1e-9:
                            direction = "lower" if col in lower_cols else "higher"
                            findings.append(LintFinding(
                                "bold_not_best", "error", rel, lineno,
                                f"Column {col} bolds {val} but best ({direction} is better) is {best_val}",
                            ))
            in_tabular = False
            table_rows = []
            pending_source = None
            pending_source_data = None
            pending_row_keys = None
            lower_cols = set()
            continue

        if not in_tabular:
            continue

        # Support `% @row: key1,key2` either on the line immediately preceding a row or inline.
        mr = _ROW_RE.search(raw)
        code = _strip_comments(raw).strip()
        if mr and not code:
            pending_row_keys = [k.strip() for k in mr.group(1).split(",") if k.strip()]
            continue
        if not code or code.startswith(("\\toprule", "\\midrule", "\\bottomrule", "\\hline", "\\cline")):
            continue
        if "\\\\" not in code and "&" not in code:
            continue

        row_keys = [k.strip() for k in mr.group(1).split(",") if k.strip()] if mr else pending_row_keys
        pending_row_keys = None

        cells = [c.strip() for c in code.replace("\\\\", "").split("&")]
        nums: List[Optional[float]] = []
        bolds: List[bool] = []
        for cell in cells:
            is_bold = ("\\textbf" in cell) or ("\\mathbf" in cell) or ("\\bm{" in cell)
            clean_cell = re.sub(r"\\(?:textbf|mathbf|bm|underline|textit|emph)\{([^}]*)\}", r"\1", cell)
            clean_cell = clean_cell.replace("$", "").strip()
            nm = _NUM_RE.fullmatch(clean_cell)
            if nm:
                nums.append(float(nm.group(0)))
                bolds.append(is_bold)
            else:
                # Allow label + trailing number? Only treat pure numeric cells as table metrics.
                nums.append(None)
                bolds.append(False)

        if any(v is not None for v in nums):
            table_rows.append((idx, cells, nums, bolds))

        if row_keys and pending_source_data is not None:
            metric_cells = [(i, nums[i], cells[i]) for i in range(len(nums)) if nums[i] is not None]
            for (key_path, (_ci, reported, raw_cell)) in zip(row_keys, metric_cells):
                expected = _resolve_metric_value(pending_source_data, key_path)
                if expected is None:
                    findings.append(LintFinding(
                        "table_key_missing", "warn", rel, idx,
                        f"@row key '{key_path}' not found in {pending_source.name if pending_source else 'source'}",
                        raw_cell,
                    ))
                    continue
                # Infer decimal places printed in table cell.
                dec_match = re.search(r"\.(\d+)", raw_cell)
                tol = 0.5 * (10 ** (-len(dec_match.group(1)))) + 1e-9 if dec_match else 0.5 + 1e-9
                if abs(reported - expected) > tol:
                    findings.append(LintFinding(
                        "table_value_mismatch", "error", rel, idx,
                        f"Table value {reported} mismatches source '{key_path}'={expected} (tol={tol:.4g})",
                        raw.strip(),
                    ))


def _check_latex_log(log_path: pathlib.Path, findings: List[LintFinding]) -> None:
    try:
        text = log_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return
    rel = log_path.name
    for lineno, line in enumerate(text.splitlines(), start=1):
        om = _OVERFULL_RE.search(line)
        if om:
            pts = float(om.group(1))
            if pts > 4.0:
                findings.append(LintFinding(
                    "latex_log_overfull", "warn", rel, lineno,
                    f"Overfull \\hbox ({pts:.2f}pt > 4.0pt)", line.strip(),
                ))
        cm = _UNDEF_CITE_RE.search(line)
        if cm:
            findings.append(LintFinding(
                "latex_log_undef_cite", "error", rel, lineno,
                f"Undefined citation in log: '{cm.group(1)}'", line.strip(),
            ))
        rm = _UNDEF_REF_RE.search(line)
        if rm:
            findings.append(LintFinding(
                "latex_log_undef_ref", "error", rel, lineno,
                f"Undefined reference in log: '{rm.group(1)}'", line.strip(),
            ))


def _check_pdf_page_limit(pdf_path: pathlib.Path, max_pages: int, findings: List[LintFinding]) -> None:
    try:
        import fitz  # type: ignore
    except ImportError:
        findings.append(LintFinding(
            "pdf_check_skipped", "info", pdf_path.name, 0,
            "PyMuPDF (`fitz`) not installed; skipped PDF page-limit check (install extra: `[pdf]`).",
        ))
        return
    try:
        with fitz.open(str(pdf_path)) as doc:
            pages = len(doc)
    except Exception as exc:  # pragma: no cover - corrupt pdf
        findings.append(LintFinding(
            "pdf_read_error", "warn", pdf_path.name, 0, f"Could not inspect PDF: {exc}",
        ))
        return
    if pages > max_pages:
        findings.append(LintFinding(
            "pdf_page_limit", "error", pdf_path.name, 0,
            f"PDF has {pages} pages, exceeding limit of {max_pages}.",
        ))


def lint_tex(
    target_path: PathLike,
    *,
    max_pages: Optional[int] = None,
    long_sentence_words: int = 45,
) -> Dict[str, Any]:
    """Run deterministic checks on a `.tex` file or paper directory."""
    target = pathlib.Path(target_path)
    if not target.exists():
        raise FileNotFoundError(f"Path not found: {target}")

    tex_files, bib_files, root = _collect_tex_and_bib(target)
    if not tex_files and target.suffix.lower() != ".pdf":
        raise FileNotFoundError(f"No .tex files found under {target}")

    findings: List[LintFinding] = []
    label_locs: Dict[str, List[Tuple[str, int]]] = {}
    all_refs: List[Tuple[str, int, str]] = []
    all_cites: List[Tuple[str, int, str]] = []
    k_counts: Dict[str, List[Tuple[str, int]]] = {}
    bib_keys = _parse_bib_keys(bib_files)

    for tf in tex_files:
        rel = str(tf.relative_to(root)) if tf != root else tf.name
        text = tf.read_text(encoding="utf-8", errors="ignore")
        lines = text.splitlines()
        in_verbatim = False

        for idx, raw in enumerate(lines, start=1):
            if re.search(r"\\begin\{(?:verbatim|lstlisting|minted)\}", raw):
                in_verbatim = True
                continue
            if re.search(r"\\end\{(?:verbatim|lstlisting|minted)\}", raw):
                in_verbatim = False
                continue
            if in_verbatim:
                continue

            code = _strip_comments(raw)
            if not code.strip():
                continue

            # Labels / refs / cites
            for m in _LABEL_RE.finditer(code):
                lbl = m.group(1).strip()
                label_locs.setdefault(lbl, []).append((rel, idx))
            for m in _REF_RE.finditer(code):
                for r in m.group(1).split(","):
                    if r.strip():
                        all_refs.append((rel, idx, r.strip()))
            for m in _CITE_RE.finditer(code):
                for c in m.group(1).split(","):
                    if c.strip():
                        all_cites.append((rel, idx, c.strip()))

            # Jargon leaks
            for pat, msg in _JARGON_PATTERNS:
                if re.search(pat, code):
                    findings.append(LintFinding("jargon_leak", "warn", rel, idx, msg, code.strip()[:120]))

            # snake_case leaks outside safe LaTeX commands/math
            for sm in _SNAKE_RE.finditer(code):
                if not _is_in_safe_tex_arg(code, sm.start(), sm.end()):
                    findings.append(LintFinding(
                        "jargon_leak", "warn", rel, idx,
                        f"snake_case identifier '{sm.group(0)}' leaked into prose",
                        code.strip()[:120],
                    ))

            # Punctuation density
            emdashes = code.count("---") + code.count("—")
            if emdashes >= 2:
                findings.append(LintFinding(
                    "emdash_density", "warn", rel, idx,
                    f"High em-dash density ({emdashes} in one line)", code.strip()[:120],
                ))
            parens = code.count("(")
            if parens >= 4:
                findings.append(LintFinding(
                    "paren_density", "warn", rel, idx,
                    f"High parenthetical density ({parens} '(' in one line)", code.strip()[:120],
                ))

            # Repeated training detail tokens like 200k / 100k
            for km in re.finditer(r"\b\d+k\b", code):
                k_counts.setdefault(km.group(0), []).append((rel, idx))

            # Long sentence check (prose only, skip tabular/equation lines)
            if "&" not in code and not re.match(r"^\s*\\", code):
                plain = _strip_tex_commands(code)
                for sent in re.split(r"[.!?]+", plain):
                    words = [w for w in sent.split() if any(ch.isalpha() for ch in w)]
                    if len(words) > long_sentence_words:
                        findings.append(LintFinding(
                            "long_sentence", "info", rel, idx,
                            f"Long sentence ({len(words)} words > {long_sentence_words})",
                            sent.strip()[:120],
                        ))

        _check_table_annotations(tf, lines, root, findings)

    # Duplicate labels & broken refs
    for lbl, locs in sorted(label_locs.items()):
        if len(locs) > 1:
            loc_str = ", ".join(f"{f}:{ln}" for f, ln in locs)
            findings.append(LintFinding(
                "duplicate_label", "error", locs[1][0], locs[1][1],
                f"Duplicate \\label{{{lbl}}} defined at {loc_str}",
            ))
    for rel, idx, ref_name in all_refs:
        if ref_name not in label_locs:
            findings.append(LintFinding(
                "broken_ref", "error", rel, idx,
                f"Broken reference \\ref{{{ref_name}}} (no matching \\label found)",
            ))

    # Missing citations (only if at least one .bib file is available)
    if bib_keys:
        for rel, idx, cite_key in all_cites:
            if cite_key not in bib_keys:
                findings.append(LintFinding(
                    "missing_cite", "error", rel, idx,
                    f"Missing citation key '{cite_key}' (not found in scanned .bib files)",
                ))

    # Repeated detail (>= 4 occurrences)
    for tok, locs in sorted(k_counts.items()):
        if len(locs) >= 4:
            findings.append(LintFinding(
                "repeated_detail", "warn", locs[0][0], locs[0][1],
                f"Detail token '{tok}' repeated {len(locs)} times across text",
            ))

    # Sibling LaTeX .log files
    log_files: List[pathlib.Path] = []
    if target.is_file() and target.suffix.lower() == ".tex":
        cand_log = target.with_suffix(".log")
        if cand_log.is_file():
            log_files.append(cand_log)
    else:
        log_files = sorted(p for p in root.glob("*.log") if p.is_file())
    for lf in log_files:
        _check_latex_log(lf, findings)

    # PDF page limit check
    if max_pages is not None:
        pdf_cand: Optional[pathlib.Path] = None
        if target.is_file() and target.suffix.lower() == ".pdf":
            pdf_cand = target
        elif target.is_file() and target.with_suffix(".pdf").is_file():
            pdf_cand = target.with_suffix(".pdf")
        else:
            pdfs = sorted(root.glob("*.pdf"))
            if pdfs:
                pdf_cand = pdfs[0]
        if pdf_cand is not None:
            _check_pdf_page_limit(pdf_cand, max_pages, findings)
        else:
            findings.append(LintFinding(
                "pdf_missing", "info", str(target.name), 0,
                f"No PDF found to verify max_pages={max_pages}.",
            ))

    counts = {"error": 0, "warn": 0, "info": 0}
    for f in findings:
        counts[f.severity] = counts.get(f.severity, 0) + 1

    return {
        "ok": counts["error"] == 0,
        "target": str(target),
        "tex_files": [str(f) for f in tex_files],
        "bib_files": [str(f) for f in bib_files],
        "log_files": [str(f) for f in log_files],
        "errors": counts["error"],
        "warnings": counts["warn"],
        "infos": counts["info"],
        "findings": [f.to_dict() for f in findings],
    }


def render_tex_lint_md(report: Dict[str, Any]) -> str:
    """Render a `lint_tex` report dict as concise Markdown."""
    status = "PASS" if report.get("ok") else "FAIL"
    lines = [
        f"# TeX Lint Report — {status}",
        "",
        f"- Target: `{report.get('target', '')}`",
        f"- TeX files: {len(report.get('tex_files', []))}, Bib files: {len(report.get('bib_files', []))}, Logs: {len(report.get('log_files', []))}",
        f"- Summary: **{report.get('errors', 0)} error(s)**, {report.get('warnings', 0)} warning(s), {report.get('infos', 0)} info",
        "",
    ]
    findings = report.get("findings", [])
    if not findings:
        lines.append("No issues found.")
        return "\n".join(lines) + "\n"
    lines += [
        "| Severity | Code | Location | Message |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for f in findings:
        loc = f"`{f['file']}:{f['line']}`" if f.get("line") else f"`{f['file']}`"
        msg = str(f["message"]).replace("|", "\\|")
        lines.append(f"| {f['severity'].upper()} | `{f['code']}` | {loc} | {msg} |")
    return "\n".join(lines) + "\n"
