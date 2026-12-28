"""Structured Assumption-Ledger debate & 2-round circuit breaker."""
from .session import (
    CROSS_DOMAIN_LENSES,
    Assumption,
    DebateRound,
    DebateSession,
    generate_paradigm_breaks,
    init_debate,
    load_debate,
    record_round,
    render_decision_brief,
    run_external_reviewer,
    save_debate,
)

__all__ = [
    "Assumption",
    "CROSS_DOMAIN_LENSES",
    "DebateRound",
    "DebateSession",
    "generate_paradigm_breaks",
    "init_debate",
    "load_debate",
    "record_round",
    "render_decision_brief",
    "run_external_reviewer",
    "save_debate",
]
