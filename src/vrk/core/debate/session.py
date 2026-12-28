"""Structured Assumption-Ledger debate session with a hard 2-round circuit breaker.

Designed to prevent circular dual-AI debates: after 2 rounds (or when net new
hypotheses stop growing), the session trips a circuit breaker and generates
paradigm-shift prompts for human judgment instead of arguing indefinitely.

Pure Python stdlib.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Union

PathLike = Union[str, pathlib.Path]

CROSS_DOMAIN_LENSES: List[Dict[str, str]] = [
    {
        "id": "invert_assumption",
        "title": "Invert the Core Assumption",
        "prompt": "If the premise we treat as fixed were strictly false, what mechanism or representation would replace it?",
    },
    {
        "id": "representation_shift",
        "title": "Switch Domain / Representation",
        "prompt": "Could the failure disappear by moving to a different domain (RAW linear vs sRGB, frequency/wavelet, phase, event voxel, or residual)?",
    },
    {
        "id": "drop_constraint",
        "title": "Remove One Hidden Constraint",
        "prompt": "Which implicit constraint (end-to-end joint training, single-frame input, isotropic kernel, exact invertibility) is forcing a suboptimal compromise?",
    },
    {
        "id": "physics_first",
        "title": "Physics / Imaging First-Principles",
        "prompt": "What physical acquisition artifact (sensor BLC/LSC, CFA aliasing, rolling shutter, motion blur, quantization) explains the residual error directly?",
    },
    {
        "id": "minimal_counterexample",
        "title": "Construct the Smallest Counterexample",
        "prompt": "What synthetic 1-parameter test case cleanly separates competing hypotheses in under 5 minutes without a full training run?",
    },
]


@dataclass
class Assumption:
    id: str
    statement: str
    evidence: str = ""
    status: str = "open"  # "open" | "supported" | "falsified"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DebateRound:
    round_num: int
    role: str
    position: str
    objections: List[str] = field(default_factory=list)
    new_hypotheses: List[str] = field(default_factory=list)
    suggested_experiment: str = ""
    created_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DebateSession:
    topic: str
    max_rounds: int = 2
    assumptions: List[Assumption] = field(default_factory=list)
    rounds: List[DebateRound] = field(default_factory=list)
    circuit_breaker_tripped: bool = False
    breaker_reason: str = ""
    created_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "topic": self.topic,
            "max_rounds": self.max_rounds,
            "assumptions": [a.to_dict() for a in self.assumptions],
            "rounds": [r.to_dict() for r in self.rounds],
            "circuit_breaker_tripped": self.circuit_breaker_tripped,
            "breaker_reason": self.breaker_reason,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DebateSession":
        return cls(
            topic=str(data.get("topic", "")),
            max_rounds=int(data.get("max_rounds", 2)),
            assumptions=[Assumption(**a) for a in data.get("assumptions", [])],
            rounds=[DebateRound(**r) for r in data.get("rounds", [])],
            circuit_breaker_tripped=bool(data.get("circuit_breaker_tripped", False)),
            breaker_reason=str(data.get("breaker_reason", "")),
            created_at=str(data.get("created_at", "")),
        )


def init_debate(
    topic: str,
    assumptions: Optional[Sequence[str]] = None,
    *,
    max_rounds: int = 2,
    out_path: Optional[PathLike] = None,
) -> DebateSession:
    """Create a new assumption-ledger debate session (hard-capped at `max_rounds`, default 2)."""
    capped = max(1, min(int(max_rounds), 2))
    items = [Assumption(id=f"A{i+1}", statement=s.strip()) for i, s in enumerate(assumptions or ()) if s.strip()]
    sess = DebateSession(topic=topic.strip(), max_rounds=capped, assumptions=items)
    if out_path is not None:
        save_debate(sess, out_path)
    return sess


def save_debate(session: DebateSession, path: PathLike) -> pathlib.Path:
    out = pathlib.Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(session.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def load_debate(path: PathLike) -> DebateSession:
    p = pathlib.Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Debate session file not found: {p}")
    return DebateSession.from_dict(json.loads(p.read_text(encoding="utf-8")))


def record_round(
    session: DebateSession,
    *,
    role: str,
    position: str,
    objections: Optional[Sequence[str]] = None,
    new_hypotheses: Optional[Sequence[str]] = None,
    suggested_experiment: str = "",
) -> DebateRound:
    """Append a debate round unless the 2-round / low-gain circuit breaker has tripped."""
    if session.circuit_breaker_tripped:
        raise ValueError(
            f"Circuit breaker already tripped ({session.breaker_reason}). "
            "Stop debating and review `render_decision_brief(session)` for human paradigm break."
        )
    if len(session.rounds) >= session.max_rounds:
        session.circuit_breaker_tripped = True
        session.breaker_reason = f"Reached hard limit of {session.max_rounds} rounds."
        raise ValueError(
            f"Hard round limit ({session.max_rounds}) reached. "
            "Refusing to start another round; escalate to human intuition with paradigm-break lenses."
        )

    rnd = DebateRound(
        round_num=len(session.rounds) + 1,
        role=role.strip(),
        position=position.strip(),
        objections=[o.strip() for o in (objections or ()) if o.strip()],
        new_hypotheses=[h.strip() for h in (new_hypotheses or ()) if h.strip()],
        suggested_experiment=suggested_experiment.strip(),
    )
    session.rounds.append(rnd)

    # Low-gain trigger: round >= 2 produced zero new hypotheses, or round cap hit.
    if len(session.rounds) >= 2 and not rnd.new_hypotheses:
        session.circuit_breaker_tripped = True
        session.breaker_reason = "Low marginal gain: round produced zero new hypotheses."
    elif len(session.rounds) >= session.max_rounds:
        session.circuit_breaker_tripped = True
        session.breaker_reason = f"Reached hard limit of {session.max_rounds} rounds."

    return rnd


def generate_paradigm_breaks(session: DebateSession) -> List[Dict[str, str]]:
    """Build targeted cross-domain paradigm-shift prompts grounded in the session's assumptions."""
    anchor = session.assumptions[0].statement if session.assumptions else session.topic
    out: List[Dict[str, str]] = []
    for lens in CROSS_DOMAIN_LENSES:
        out.append({
            "id": lens["id"],
            "title": lens["title"],
            "question": f"{lens['prompt']} (Focus: {anchor})",
        })
    return out


def render_decision_brief(session: DebateSession) -> str:
    """Render a concise Markdown decision brief for the human researcher."""
    status = "CIRCUIT BREAKER TRIPPED — HUMAN DECISION REQUIRED" if session.circuit_breaker_tripped else "IN PROGRESS"
    lines = [
        f"# Decision Brief: {session.topic}",
        "",
        f"- Status: **{status}**",
        f"- Rounds recorded: {len(session.rounds)} / {session.max_rounds}",
    ]
    if session.breaker_reason:
        lines.append(f"- Trigger: {session.breaker_reason}")
    lines += ["", "## Assumption Ledger", ""]
    if session.assumptions:
        lines += ["| ID | Status | Statement | Evidence |", "| :--- | :--- | :--- | :--- |"]
        for a in session.assumptions:
            lines.append(f"| `{a.id}` | {a.status} | {a.statement} | {a.evidence or '-'} |")
    else:
        lines.append("_No explicit assumptions recorded yet._")

    lines += ["", "## Round Summaries", ""]
    if session.rounds:
        for r in session.rounds:
            lines.append(f"### Round {r.round_num} — {r.role}")
            lines.append(f"- Position: {r.position}")
            if r.objections:
                lines.append("- Objections:")
                for obj in r.objections:
                    lines.append(f"  - {obj}")
            if r.new_hypotheses:
                lines.append("- New hypotheses:")
                for hyp in r.new_hypotheses:
                    lines.append(f"  - {hyp}")
            if r.suggested_experiment:
                lines.append(f"- Fastest discriminating experiment: {r.suggested_experiment}")
            lines.append("")
    else:
        lines.append("_No rounds recorded yet._")

    lines += ["## Paradigm-Break Lenses (Human Breakthrough Prompts)", ""]
    for item in generate_paradigm_breaks(session):
        lines.append(f"- **{item['title']}**: {item['question']}")
    return "\n".join(lines) + "\n"


def run_external_reviewer(cmd: Sequence[str], prompt_text: str, *, timeout_sec: int = 120) -> Dict[str, Any]:
    """Opt-in helper to invoke an external reviewer CLI over stdin."""
    if not cmd:
        raise ValueError("External reviewer command must be non-empty.")
    proc = subprocess.run(
        list(cmd),
        input=prompt_text,
        text=True,
        capture_output=True,
        timeout=timeout_sec,
        check=False,
    )
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }
