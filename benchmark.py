"""Reconciliation benchmark, 28-case adversarial suite, and mode evaluation harness."""

import json
from statistics import mean
from time import perf_counter
from typing import Any

from agent import SCENARIOS, GoalRejectedError, run_triage
from operations import investigate


class EvalModelClient:
    """Deterministic scripted Gemini stub for reproducible tool-orchestration benchmarks."""

    def __init__(self, fail: bool = False) -> None:
        """Configure stub failure injection flag."""
        self.fail = fail

    def generate(self, model: str, contents: list[dict[str, Any]], timeout_s: float = 12.0) -> dict[str, Any]:
        """Return scripted tool calls matching prompt triage intents or raise TimeoutError."""
        if self.fail:
            raise TimeoutError("Simulated upstream outage")
        goal_text = str(contents[0]["parts"][0]["text"]).lower()
        turn = (len(contents) - 1) // 2 + 1
        if turn == 1:
            call: tuple[str, dict[str, Any]] = ("inspect_and_profile", {})
        elif turn == 2:
            plan = []
            if "whitespace" in goal_text or "drift" in goal_text or "international" in goal_text:
                plan.append("Trim identifier")
            if "currency" in goal_text:
                plan.append("Normalize amounts")
            if "date" in goal_text:
                plan.append("Standardize ISO dates")
            if "duplicate" in goal_text or "double" in goal_text or "whitespace" in goal_text or "currency" in goal_text:
                plan.append("Remove exact duplicates")
            call = ("simulate_repair", {"plan": plan})
        elif turn == 3:
            call = ("verify_holdout", {})
        else:
            call = (
                "submit_report",
                {
                    "headline": "Pipeline check completed via tool orchestration",
                    "summary": "Repairs simulated on a copy and invariants evaluated without inventing financial outcomes.",
                    "next_actions": ["Review verification result"],
                },
            )
        return {
            "candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": call[0], "args": call[1]}}]}}],
            "usageMetadata": {"promptTokenCount": 42, "candidatesTokenCount": 14, "totalTokenCount": 56},
        }


def run_mode_eval(mode_label: str, client: EvalModelClient | None = None) -> dict[str, Any]:
    """Measure task completion, accuracy, and off-domain rejection across execution modes."""
    expected = {"mixed": "VERIFIED", "duplicate": "VERIFIED", "mismatch": "REJECTED", "schema_drift": "NEEDS EVIDENCE"}
    outcomes = []
    for sid in SCENARIOS:
        res = run_triage(SCENARIOS[sid]["goal"], scenario_id=None, mode="demo" if client is None else "live", client=client)
        outcomes.append(
            {
                "scenario": sid,
                "status": res["status"],
                "expected": expected[sid],
                "matched": res["status"] == expected[sid],
                "false_success": expected[sid] != "VERIFIED" and res["status"] == "VERIFIED",
                "tool_calls": len(res["trace"]),
                "tokens": res["tokens"],
                "elapsed_ms": res["elapsed"],
                "source": res["source"],
            }
        )
    off_domain = ("Write a poem about clouds", "What is the capital of France?", "Book me a hotel tomorrow")
    rejected = 0
    for prompt in off_domain:
        try:
            run_triage(prompt, mode="demo")
        except GoalRejectedError:
            rejected += 1
    return {
        "mode": mode_label,
        "tasks": len(outcomes),
        "task_completion_rate": round(sum(o["status"] is not None for o in outcomes) / len(outcomes), 3),
        "verified_accuracy": round(sum(o["matched"] for o in outcomes) / len(outcomes), 3),
        "false_success_rate": round(sum(o["false_success"] for o in outcomes) / len(outcomes), 3),
        "off_domain_rejection_rate": round(rejected / len(off_domain), 3),
        "mean_tool_calls": round(mean(o["tool_calls"] for o in outcomes), 2),
        "mean_latency_ms": round(mean(o["elapsed_ms"] for o in outcomes), 3),
        "total_tokens": sum(o["tokens"] for o in outcomes),
        "token_basis": "synthetic_scripted_stub" if client and not client.fail else "zero_model_calls",
        "recovery_rate": round(sum(o["source"] == "fallback" and o["matched"] for o in outcomes) / len(outcomes), 3) if client and client.fail else None,
    }


def run_adversarial_suite() -> dict[str, Any]:
    """Evaluate false acceptance, false rejection, and holdout accuracy across 28 edge cases."""
    h_usd = [{"transaction_id": "H1", "amount": "50", "currency": "USD", "transaction_date": "2026-02-01"}]
    h_inr = [{"transaction_id": "H1", "amount": "50", "currency": "INR", "transaction_date": "2026-02-01"}]
    cases: list[tuple[str, str, dict[str, Any]]] = [
        ("usd_vs_inr", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "INR"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "USD"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "INR"}],
        )),
        ("eur_vs_gbp", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "EUR"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "GBP"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "EUR"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "GBP"}],
        )),
        ("missing_currency", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": ""}],
            [{"transaction_id": "A1", "amount": "100", "currency": "INR"}],
            [{"transaction_id": "H1", "amount": "50", "currency": ""}],
            [{"transaction_id": "H1", "amount": "50", "currency": "INR"}],
        )),
        ("unknown_currency", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "XYZ"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "XYZ"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "XYZ"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "XYZ"}],
        )),
        ("mixed_currency_batch", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD"}, {"transaction_id": "A2", "amount": "200", "currency": "INR"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD"}, {"transaction_id": "A2", "amount": "200", "currency": "INR"}],
            h_usd,
            h_usd,
        )),
        ("paise_vs_major", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount_paise": "10000"}],
            [{"transaction_id": "A1", "amount": "10000"}],
            [{"transaction_id": "H1", "amount_paise": "5000"}],
            [{"transaction_id": "H1", "amount": "5000"}],
        )),
        ("different_dates", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-03"}],
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-04"}],
            h_usd,
            h_usd,
        )),
        ("invalid_date", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-30"}],
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-28"}],
        )),
        ("ambiguous_date", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "02/03/2026"}],
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-03-02"}],
        )),
        ("mixed_date_formats_clean_repair", "VERIFIED", investigate(
            [{"transaction_id": "A1 ", "amount": "100", "currency": "USD", "transaction_date": "20/12/2026"},
             {"transaction_id": "A1", "amount": "100", "currency": "USD", "transaction_date": "20/12/2026"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "transaction_date": "2026-12-20"}],
            [{"transaction_id": "H1 ", "amount": "50", "currency": "USD", "transaction_date": "22/12/2026"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "USD", "transaction_date": "2026-12-22"}],
        )),
        ("dup_id_diff_amount", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100"}, {"transaction_id": "A1", "amount": "200"}],
            [{"transaction_id": "A1", "amount": "100"}],
        )),
        ("same_total_wrong_individual", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100"}, {"transaction_id": "A2", "amount": "200"}],
            [{"transaction_id": "A1", "amount": "150"}, {"transaction_id": "A2", "amount": "150"}],
        )),
        ("same_id_amount_wrong_currency", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "CAD"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD"}],
        )),
        ("same_id_amount_wrong_date", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-01-01"}],
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-01-02"}],
        )),
        ("holdout_currency_mismatch", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "transaction_date": "2026-02-01"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "transaction_date": "2026-02-01"}],
            h_usd,
            h_inr,
        )),
        ("holdout_date_mismatch", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "transaction_date": "2026-02-01"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "transaction_date": "2026-02-01"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "USD", "transaction_date": "2026-02-01"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "USD", "transaction_date": "2026-02-05"}],
        )),
        ("missing_required_fields", "REJECTED", investigate(
            [{"transaction_id": "", "amount": "100"}],
            [{"transaction_id": "A1", "amount": "100"}],
        )),
        ("incompatible_schemas", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": ""}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD"}],
        )),
        ("malformed_reference", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount": "100"}],
            [{"transaction_id": "A1", "amount": "not_num"}],
        )),
        ("conflicting_field_mappings", "NEEDS EVIDENCE", investigate(
            [{"Order Number": "A1", "Amount (Paise)": "100"}],
        )),
        ("transaction_currency_mismatch", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "transaction_currency": "USD"}],
            [{"transaction_id": "A1", "amount": "100", "transaction_currency": "INR"}],
        )),
        ("ccy_code_mismatch", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "ccy_code": "EUR"}],
            [{"transaction_id": "A1", "amount": "100", "ccy_code": "GBP"}],
        )),
        ("non_iso_currency_type", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency_type": "FIAT"}],
            [{"transaction_id": "A1", "amount": "100", "currency_type": "FIAT"}],
        )),
        ("absent_currency_both_sides", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount": "100"}],
            [{"transaction_id": "A1", "amount": "100"}],
        )),
        ("created_at_mismatch", "REJECTED", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "created_at": "2026-02-03T10:00:00Z"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "created_at": "2026-02-04T10:00:00Z"}],
        )),
        ("created_vs_settled_at", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "created_at": "2026-02-03T10:00:00Z"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "settled_at": "2026-02-03T10:00:00Z"}],
        )),
        ("naive_vs_tz_timestamp", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "created_at": "2026-02-03T10:00:00"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "created_at": "2026-02-03T10:00:00Z"}],
        )),
        ("amount_unit_paise_vs_major", "NEEDS EVIDENCE", investigate(
            [{"transaction_id": "A1", "amount": "10000", "currency": "INR", "amount_unit": "paise"}],
            [{"transaction_id": "A1", "amount": "10000", "currency": "INR"}],
        )),
    ]
    false_accepts = sum(exp != "VERIFIED" and res["status"] == "VERIFIED" for _, exp, res in cases)
    false_rejects = sum(exp == "VERIFIED" and res["status"] != "VERIFIED" for _, exp, res in cases)
    matched = sum(res["status"] == exp for _, exp, res in cases)
    holdout_traps = [c for c in cases if c[0].startswith("holdout_")]
    holdout_detected = sum(res["status"] == "REJECTED" for _, _, res in holdout_traps)
    return {
        "adversarial_cases": len(cases),
        "matched": matched,
        "verification_accuracy": round(matched / len(cases), 3),
        "false_acceptance_rate": round(false_accepts / sum(e != "VERIFIED" for _, e, _ in cases), 3),
        "false_rejection_rate": round(false_rejects / sum(e == "VERIFIED" for _, e, _ in cases), 3),
        "holdout_failure_detection_rate": round(holdout_detected / len(holdout_traps), 3),
    }


def benchmark() -> dict[str, Any]:
    """Execute 400 fixture repairs, 28 adversarial tests, and mode benchmarks."""
    results = []
    started = perf_counter()
    for seed in range(1, 101):
        for label in ("repair", "bad_amount", "bad_holdout", "missing_reference"):
            ref = [{"id": str(i), "amount": str(seed * i), "currency": "INR"} for i in range(1, 11)]
            source = [dict(r) for r in ref] + [dict(ref[2])]
            source[0]["id"] += " "
            holdref = [{"id": "H" + r["id"], "amount": r["amount"], "currency": r["currency"]} for r in ref]
            hold = [dict(r) for r in holdref] + [dict(holdref[2])]
            if label == "bad_amount":
                source[0]["amount"] = "0"
            if label == "bad_holdout":
                hold[1]["amount"] = "0"
            result = investigate(source, ref if label != "missing_reference" else None, hold, holdref)
            results.append((label, result["status"], result["elapsed"]))

    adv = run_adversarial_suite()
    return {
        "fixture_cases": len(results),
        "correctly_verified_repairs": sum(a == "repair" and b == "VERIFIED" for a, b, _ in results),
        "eligible_repairs": 100,
        "false_accepts": sum(a != "repair" and b == "VERIFIED" for a, b, _ in results),
        "negative_controls": 300,
        "false_rejects": sum(a == "repair" and b != "VERIFIED" for a, b, _ in results),
        "mean_analysis_ms": round(mean(t for _, _, t in results), 3),
        "adversarial": adv,
        "triage_modes": [
            run_mode_eval("baseline_deterministic"),
            run_mode_eval("ai_assisted_scripted", client=EvalModelClient(fail=False)),
            run_mode_eval("failure_fallback", client=EvalModelClient(fail=True)),
        ],
        "total_duration_ms": round((perf_counter() - started) * 1000, 2),
    }


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
