# -*- coding: utf-8 -*-
"""Таймауты SSH, один повтор и карточка, которая не пропадает при сбое фона."""
import unittest

import amnezia_monitor as am
import poll_policy


class TimeoutPolicy(unittest.TestCase):
    def test_floor_and_single_retry(self):
        self.assertEqual(poll_policy.timeouts(10), (20, 30))
        self.assertEqual(poll_policy.timeouts(45), (45, 45))
        self.assertTrue(poll_policy.should_retry(0, True, TimeoutError("timed out")))
        self.assertTrue(poll_policy.should_retry(0, False, TimeoutError("timed out")))
        self.assertFalse(poll_policy.should_retry(1, True, TimeoutError("timed out")))

        class Auth(Exception):
            pass
        Auth.__name__ = "AuthenticationException"
        self.assertFalse(poll_policy.should_retry(0, True, Auth("no")))

        class Mismatch(Exception):
            pass
        Mismatch.__name__ = "HostKeyMismatch"
        self.assertFalse(poll_policy.should_retry(0, True, Mismatch("key")))

    def test_failed_poll_keeps_last_good_card(self):
        latest = {"ssh_ok": 0, "error": "SSH: timeout", "tcp_ms": None, "ts": 200,
                  "cpu": None, "mem": None, "peers_online": None, "peers_total": None,
                  "rx_bps": None, "tx_bps": None}
        previous = {"ssh_ok": 1, "error": None, "tcp_ms": 38, "ts": 100,
                    "cpu": 12, "mem": 40, "peers_online": 2, "peers_total": 4,
                    "rx_bps": 10, "tx_bps": 20}
        shown = poll_policy.present_poll(latest, previous)
        self.assertEqual(shown["status"], "up")
        self.assertTrue(shown["stale"])
        self.assertEqual(shown["peers_online"], 2)
        self.assertEqual(shown["cpu"], 12)
        self.assertEqual(shown["stale_error"], "SSH: timeout")
        fresh = poll_policy.present_poll(dict(previous, ts=300), None)
        self.assertFalse(fresh["stale"])
        self.assertEqual(fresh["status"], "up")


class _BoomDns:
    def run(self, cmd):
        if "unbound" in cmd or "conntrack" in cmd or "nsenter" in cmd or "show all" in cmd:
            raise TimeoutError("timed out")
        if cmd.startswith("cat /proc/uptime"):
            return 0, "100.0 1\n", ""
        if cmd.startswith("cat /proc/loadavg"):
            return 0, "0.1 0.1 0.1 1/1 1\n", ""
        if cmd.strip() == "nproc":
            return 0, "2\n", ""
        if cmd.startswith("cat /proc/meminfo"):
            return 0, "MemTotal: 1000 kB\nMemAvailable: 500 kB\n", ""
        if "proc/stat" in cmd:
            return 0, "cpu 10 0 10 70 0 0 0 0\n", ""
        if cmd.startswith("cat /proc/net/dev"):
            return 0, "eth0: 1 1 0 0 0 0 0 0 1 1 0 0 0 0 0 0\n", ""
        if "docker ps" in cmd:
            return 0, "amnezia-awg|Up|amnezia-awg\n", ""
        return 0, "", ""

    def close(self):
        pass


class OptionalFailure(unittest.TestCase):
    def test_dns_timeout_does_not_mark_server_down(self):
        srv = am.ServerCfg(name="test1", host="203.0.113.10", password="x")
        res = am.collect(srv, lambda _s: _BoomDns(), 1_700_000_000, {}, 180, probe=lambda _s: (12.0, None))
        self.assertTrue(res.ssh_ok, res.error)
        self.assertIsNone(res.error)
        self.assertEqual(res.nproc, 2)
        self.assertEqual(res.peers, [])


if __name__ == "__main__":
    unittest.main()
