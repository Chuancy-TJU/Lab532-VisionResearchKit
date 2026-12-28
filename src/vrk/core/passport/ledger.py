"""Append-only plain-text experiment ledger (`ledger.jsonl`) for fast rebuttal & paper traceability."""
from __future__ import annotations

import dataclasses
import datetime
import json
import pathlib
import uuid
from typing import Any, Dict, List, Mapping, Optional, Sequence


@dataclasses.dataclass
class ExperimentRecord:
    """One immutable line in `ledger.jsonl`."""

    run_id: str
    timestamp: str
    name: str
    task: str = ""
    project: str = ""
    modality: str = ""
    git_commit: str = ""
    dataset_passport_sha: str = ""
    checkpoint: str = ""
    command: str = ""
    metrics: Dict[str, Any] = dataclasses.field(default_factory=dict)
    paper_ref: str = ""
    notes: str = ""

    @classmethod
    def new(
        cls,
        name: str,
        task: str = "",
        project: str = "",
        modality: str = "",
        git_commit: str = "",
        dataset_passport_sha: str = "",
        checkpoint: str = "",
        command: str = "",
        metrics: Optional[Dict[str, Any]] = None,
        paper_ref: str = "",
        notes: str = "",
        run_id: Optional[str] = None,
    ) -> "ExperimentRecord":
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return cls(
            run_id=run_id or uuid.uuid4().hex[:10],
            timestamp=ts,
            name=name,
            task=task,
            project=project,
            modality=modality,
            git_commit=git_commit,
            dataset_passport_sha=dataset_passport_sha,
            checkpoint=checkpoint,
            command=command,
            metrics=dict(metrics or {}),
            paper_ref=paper_ref,
            notes=notes,
        )

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExperimentRecord":
        valid = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in valid})


def append_record(ledger_path: str | pathlib.Path, record: ExperimentRecord) -> ExperimentRecord:
    """Append one `ExperimentRecord` as a single JSON line."""
    p = pathlib.Path(ledger_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
    return record


def load_records(ledger_path: str | pathlib.Path) -> List[ExperimentRecord]:
    """Read all valid records from a `ledger.jsonl` file."""
    p = pathlib.Path(ledger_path)
    if not p.is_file():
        return []
    out: List[ExperimentRecord] = []
    with p.open("r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)
            if isinstance(obj, dict):
                out.append(ExperimentRecord.from_dict(obj))
    return out


def query_records(
    ledger_path: str | pathlib.Path,
    project: Optional[str] = None,
    task: Optional[str] = None,
    paper_ref: Optional[str] = None,
    sort_by: Optional[str] = None,
    descending: bool = True,
) -> List[ExperimentRecord]:
    """Filter and optionally sort experiment ledger records."""
    records = load_records(ledger_path)
    if project:
        records = [r for r in records if r.project.lower() == project.lower()]
    if task:
        records = [r for r in records if r.task.lower() == task.lower()]
    if paper_ref:
        records = [r for r in records if paper_ref.lower() in r.paper_ref.lower()]
    if sort_by:
        def _key(r: ExperimentRecord):
            v = r.metrics.get(sort_by)
            if isinstance(v, (int, float)):
                return (1, float(v))
            return (0, float("-inf") if descending else float("inf"))

        records.sort(key=_key, reverse=descending)
    return records


def export_markdown_table(
    records: Sequence[ExperimentRecord],
    metric_keys: Optional[Sequence[str]] = None,
    higher_is_better: Optional[Mapping[str, bool]] = None,
) -> str:
    """Render ledger records as a clean GitHub-Flavored Markdown table (bolding best numeric values)."""
    if not records:
        return "_No experiment records found._\n"

    keys: List[str] = list(metric_keys) if metric_keys else []
    if not keys:
        seen = set()
        for r in records:
            for k in r.metrics:
                if k not in seen:
                    seen.add(k)
                    keys.append(k)

    best_vals: Dict[str, float] = {}
    hib = dict(higher_is_better or {})
    for k in keys:
        nums = [float(r.metrics[k]) for r in records if isinstance(r.metrics.get(k), (int, float))]
        if nums:
            want_max = hib.get(k, True)
            best_vals[k] = max(nums) if want_max else min(nums)

    headers = ["Name", "Task", "Paper Ref", "Passport", "Commit"] + keys
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for r in records:
        row = [
            r.name,
            r.task or "-",
            r.paper_ref or "-",
            f"`{r.dataset_passport_sha[:8]}`" if r.dataset_passport_sha else "-",
            f"`{r.git_commit[:7]}`" if r.git_commit else "-",
        ]
        for k in keys:
            v = r.metrics.get(k)
            if isinstance(v, (int, float)):
                txt = f"{float(v):.4f}" if abs(float(v)) < 1000 else f"{float(v):.2f}"
                if k in best_vals and abs(float(v) - best_vals[k]) <= 1e-9:
                    txt = f"**{txt}**"
                row.append(txt)
            elif v is None:
                row.append("-")
            else:
                row.append(str(v))
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"
