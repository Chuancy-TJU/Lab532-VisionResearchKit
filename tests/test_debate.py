"""Unit tests for vrk.core.debate (pure stdlib)."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

from vrk.core.debate import (
    generate_paradigm_breaks,
    init_debate,
    load_debate,
    record_round,
    render_decision_brief,
    save_debate,
)


class TestDebateSession(unittest.TestCase):
    def test_two_round_hard_circuit_breaker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "debate.json"
            sess = init_debate(
                "RAW linear vs sRGB pretraining",
                assumptions=["Linear RAW reduces moire aliasing"],
                max_rounds=5,  # intentionally verify hard cap at 2
                out_path=path,
            )
            self.assertEqual(sess.max_rounds, 2)
            record_round(
                sess,
                role="Advocate",
                position="Train directly on packed RAW.",
                new_hypotheses=["CFA-aware stem avoids demosaic bias"],
                suggested_experiment="10-min synthetic sine test",
            )
            self.assertFalse(sess.circuit_breaker_tripped)
            record_round(
                sess,
                role="Skeptic",
                position="Pretraining data diversity matters more.",
                objections=["RAW sensors vary widely"],
                new_hypotheses=["Normalize by WB+BLC+LSC before backbone"],
            )
            self.assertTrue(sess.circuit_breaker_tripped)
            save_debate(sess, path)

            loaded = load_debate(path)
            self.assertTrue(loaded.circuit_breaker_tripped)
            with self.assertRaises(ValueError):
                record_round(loaded, role="Advocate", position="Round 3 should be blocked")

            breaks = generate_paradigm_breaks(loaded)
            self.assertEqual(len(breaks), 5)
            brief = render_decision_brief(loaded)
            self.assertIn("CIRCUIT BREAKER TRIPPED", brief)
            self.assertIn("Paradigm-Break Lenses", brief)
            self.assertIn("Linear RAW reduces moire aliasing", brief)

    def test_low_gain_breaker_on_empty_hypotheses(self) -> None:
        sess = init_debate("Loss choice", max_rounds=2)
        record_round(sess, role="A", position="Use L1", new_hypotheses=["Try Charbonnier"])
        record_round(sess, role="B", position="Repeat L1 vs L2", new_hypotheses=[])
        self.assertTrue(sess.circuit_breaker_tripped)
        self.assertIn("Low marginal gain", sess.breaker_reason)


if __name__ == "__main__":
    unittest.main()
