# -*- coding: utf-8 -*-
"""Риск бана, лучший сервер и зашифрованный перенос. Только плейсхолдеры."""
import unittest

import best_server
import risk_alert
import settings_backup


class RiskTests(unittest.TestCase):
    def test_threshold_and_high_risk_and_dedup(self):
        hit = risk_alert.assess("Иван", "us", 34, 100, ["max.ru", "sber.ru"], 20)
        self.assertIsNotNone(hit)
        self.assertIn("34% РФ-трафика", hit["reason"])
        self.assertIn("MAX", hit["hits"])
        self.assertIn("Сбер", hit["hits"])
        self.assertIn("Иван", risk_alert.message("USA", hit))
        self.assertIsNone(risk_alert.assess("Иван", "ru", 90, 100, ["sber.ru"], 20))
        self.assertIsNone(risk_alert.assess("127.0.0.1", "de", 90, 100, ["sber.ru"], 20))
        only = risk_alert.assess("Мама", "nl", 1, 100, ["www.nalog.gov.ru"], 20)
        self.assertEqual(only["hits"], ["Налоги"])
        self.assertNotIn("%", only["reason"])
        self.assertTrue(risk_alert.allow_event(None, 1_000))
        self.assertFalse(risk_alert.allow_event(1_000, 1_000 + 60))
        self.assertTrue(risk_alert.allow_event(1_000, 1_000 + risk_alert.COOLDOWN_SEC))
        self.assertEqual(
            risk_alert.ru_domain_lines(["a.sber.ru", "sber.ru", "example.com", "www.max.ru"]),
            ["sber.ru", "max.ru"],
        )


class BestTests(unittest.TestCase):
    def test_skips_down_and_blocked(self):
        rows = [
            {"name": "USA", "status": "up", "verdict": "blocked_ru", "tcp_ms": 10, "cpu": 1, "mem": 1},
            {"name": "Sweden", "status": "up", "verdict": "ok", "tcp_ms": 38, "cpu": 12, "mem": 40},
            {"name": "Piter", "status": "down", "verdict": "ok", "tcp_ms": 5, "cpu": 1, "mem": 1},
            {"name": "Vienna", "status": "up", "verdict": "ok", "tcp_ms": 80, "cpu": 4, "mem": 4},
        ]
        best = best_server.recommend(rows)
        self.assertEqual(best["name"], "Sweden")
        self.assertIn("38 мс", best["text"])
        self.assertIn("40%", best["text"])
        self.assertIn("без блокировок", best["text"])
        self.assertIsNone(best_server.recommend([{"name": "x", "status": "down"}]))


class BackupTests(unittest.TestCase):
    def test_round_trip_and_wrong_password(self):
        payload = {"servers": [{"name": "test1", "host": "203.0.113.10", "password": "secret-demo"}]}
        doc = settings_backup.seal(payload, "correct-phrase")
        self.assertNotIn("secret-demo", settings_backup.dumps(doc))
        self.assertEqual(settings_backup.open_backup(doc, "correct-phrase")["servers"][0]["host"], "203.0.113.10")
        with self.assertRaises(settings_backup.BackupError):
            settings_backup.open_backup(doc, "wrong-phrase")
        with self.assertRaises(settings_backup.BackupError):
            settings_backup.seal(payload, "short")
        salt = b"0123456789abcdef"
        nonce = b"0123456789ab"
        fixed = settings_backup.seal({"n": 1}, "correct-phrase", salt=salt, nonce=nonce)
        self.assertEqual(settings_backup.open_backup(fixed, "correct-phrase")["n"], 1)


if __name__ == "__main__":
    unittest.main()
