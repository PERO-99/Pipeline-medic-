import json
from statistics import mean
from time import perf_counter
from typing import Any

from agent import SCENARIOS, GoalRejectedError, run_triage
from operations import investigate


class EvalModelClient:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def generate(self, model: str, contents: list[dict[str, Any]], timeout_s: float = 12.0) -> dict[str, Any]:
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
                    "summary": "Repairs simulated on a copy and checked against available ledgers.",
                    "next_actions": ["Review verification result"],
                },
            )
        return {
            "candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": call[0], "args": call[1]}}]}}],
            "usageMetadata": {"promptTokenCount": 42, "candidatesTokenCount": 14, "totalTokenCount": 56},
        }


def run_mode_eval(mode_label: str, client: EvalModelClient | None = None) -> dict[str, Any]:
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


def benchmark() -> dict[str, Any]:
    results = []
    started = perf_counter()
    for seed in range(1, 101):
        for label in ("repair", "bad_amount", "bad_holdout", "missing_reference"):
            ref = [{"id": str(i), "amount": str(seed * i)} for i in range(1, 11)]
            source = [dict(r) for r in ref] + [dict(ref[2])]
            source[0]["id"] += " "
            holdref = [{"id": "H" + r["id"], "amount": r["amount"]} for r in ref]
            hold = [dict(r) for r in holdref] + [dict(holdref[2])]
            if label == "bad_amount":
                source[0]["amount"] = "0"
            if label == "bad_holdout":
                hold[1]["amount"] = "0"
            result = investigate(source, ref if label != "missing_reference" else None, hold, holdref)
            results.append((label, result["status"], result["elapsed"]))

    return {
        "fixture_cases": len(results),
        "correctly_verified_repairs": sum(a == "repair" and b == "VERIFIED" for a, b, _ in results),
        "eligible_repairs": 100,
        "false_accepts": sum(a != "repair" and b == "VERIFIED" for a, b, _ in results),
        "negative_controls": 300,
        "false_rejects": sum(a == "repair" and b != "VERIFIED" for a, b, _ in results),
        "mean_analysis_ms": round(mean(t for _, _, t in results), 3),
        "triage_modes": [
            run_mode_eval("baseline_deterministic"),
            run_mode_eval("ai_assisted_scripted", client=EvalModelClient(fail=False)),
            run_mode_eval("failure_fallback", client=EvalModelClient(fail=True)),
        ],
        "total_duration_ms": round((perf_counter() - started) * 1000, 2),
    }


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
