# -*- coding: utf-8 -*-
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tune_plan  # noqa: E402


def plan_ready():
    return tune_plan.facts_to_plan(
        [{"name": "s", "reachable": True, "dns_on": True, "conntrack_ok": True,
          "conntrack_missing": False}],
        True, True, 7433, True)


def plan_needed():
    return tune_plan.facts_to_plan(
        [{"name": "s", "reachable": True, "dns_on": False, "conntrack_ok": False,
          "conntrack_missing": True},
         {"name": "down", "reachable": False, "dns_on": False, "conntrack_ok": False,
          "conntrack_missing": False, "error": "нет опроса"}],
        False, False, 0, False)


class Plan(unittest.TestCase):
    def test_idempotent_skips_done_work(self):
        plan = plan_ready()
        steps = tune_plan.steps_from_choice(
            plan, {"s": ["dns", "conntrack"]}, ["watch", "ru_list", "blocks"])
        calls = []
        logs = []
        results = tune_plan.execute(steps, lambda step: calls.append(step["id"]),
                                    lambda server, msg: logs.append((server, msg)))
        self.assertEqual(calls, ["ru_list"])
        statuses = { (r["id"], r["status"]) for r in results }
        self.assertIn(("dns", "skip"), statuses)
        self.assertIn(("conntrack", "skip"), statuses)
        self.assertIn(("watch", "skip"), statuses)
        self.assertIn(("blocks", "skip"), statuses)
        self.assertIn(("ru_list", "ok"), statuses)
        self.assertTrue(any("пропуск" in m for _, m in logs))
        again = tune_plan.execute(
            [r for r in results if r["id"] != "ru_list"],
            lambda step: calls.append("again"),
            lambda server, msg: None)
        self.assertEqual(calls, ["ru_list"])
        self.assertTrue(all(r["status"] == "skip" for r in again))

    def test_only_checked_needed_steps_run(self):
        plan = plan_needed()
        self.assertEqual(plan["servers"][1]["items"], [])
        steps = tune_plan.steps_from_choice(plan, {"s": ["dns"], "down": ["dns", "conntrack"]}, ["watch"])
        calls = []
        tune_plan.execute(steps, lambda step: calls.append((step["server"], step["id"])),
                          lambda server, msg: None)
        self.assertEqual(calls, [("s", "dns"), ("", "watch")])

    def test_error_is_recorded_and_rest_continues(self):
        plan = plan_needed()
        steps = tune_plan.steps_from_choice(plan, {"s": ["dns", "conntrack"]}, [])

        def action(step):
            if step["id"] == "dns":
                raise RuntimeError("контейнер DNS не найден")

        results = tune_plan.execute(steps, action, lambda server, msg: None)
        by = {r["id"]: r["status"] for r in results}
        self.assertEqual(by["dns"], "error")
        self.assertIn("не найден", results[0]["error"])
        self.assertEqual(by["conntrack"], "ok")

    def test_placeholders_only(self):
        text = str(plan_needed())
        self.assertNotIn("password", text)
        self.assertNotIn("PRIVATE", text)
