# -*- coding: utf-8 -*-
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import local_vpn  # noqa: E402


NL = {
    "success": True,
    "ip": "203.0.113.10",
    "country": "Netherlands",
    "country_code": "NL",
    "city": "Amsterdam",
}


class Detect(unittest.TestCase):
    def test_names_and_routes(self):
        self.assertTrue(local_vpn.is_vpn_name("tun0"))
        self.assertTrue(local_vpn.is_vpn_name("awg0"))
        self.assertTrue(local_vpn.is_vpn_name("wg0"))
        self.assertTrue(local_vpn.is_vpn_name("AmneziaVPN"))
        self.assertTrue(local_vpn.is_vpn_name("Unknown adapter AmneziaVPN"))
        self.assertTrue(local_vpn.is_vpn_name("TAP-Windows Adapter V9"))
        self.assertTrue(local_vpn.is_vpn_name("WireGuard Tunnel"))
        self.assertFalse(local_vpn.is_vpn_name("docker0"))
        self.assertFalse(local_vpn.is_vpn_name("eth0"))
        self.assertFalse(local_vpn.is_vpn_name("wlan0"))
        self.assertFalse(local_vpn.is_vpn_name("utun0"))
        self.assertFalse(local_vpn.is_vpn_name(""))

        off = local_vpn.detect_active([
            {"name": "eth0", "up": True, "addresses": ["192.168.1.5"]},
            {"name": "docker0", "up": True, "addresses": ["172.17.0.1"]},
            {"name": "tun0", "up": False, "addresses": ["10.8.0.2"]},
            {"name": "utun0", "up": True, "addresses": []},
        ])
        self.assertFalse(off["active"])
        self.assertIsNone(off.get("country"))

        split = local_vpn.detect_active([
            {"name": "eth0", "up": True, "addresses": ["192.168.1.5"]},
            {"name": "tun0", "up": True, "addresses": ["10.8.0.2"]},
        ], ["eth0"])
        self.assertTrue(split["active"])
        self.assertEqual(split["iface"], "tun0")
        self.assertFalse(split["via_route"])

        routed = local_vpn.detect_active([
            {"name": "utun3", "up": True, "addresses": []},
            {"name": "en0", "up": True, "addresses": ["192.168.1.8"]},
        ], ["utun3"])
        self.assertTrue(routed["active"])
        self.assertEqual(routed["iface"], "utun3")

        soft = local_vpn.detect_active([
            {"name": "utun4", "up": True, "addresses": ["10.8.0.2"]},
        ])
        self.assertTrue(soft["active"])
        self.assertEqual(soft["iface"], "utun4")

    def test_parsers(self):
        route = "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n" \
                "eth0 00000000 0100A8C0 0003 0 0 100 00000000 0 0 0\n" \
                "tun0 00000000 00000000 0003 0 0 0 00000000 0 0 0\n"
        self.assertEqual(local_vpn.parse_proc_route(route), ["eth0", "tun0"])
        self.assertTrue(local_vpn.iface_up("unknown", "0x1003"))
        self.assertFalse(local_vpn.iface_up("down", "0x1003"))
        self.assertEqual(local_vpn.parse_ip_addr("5: tun0    inet 10.8.0.2/32 scope global tun0\n"),
                         {"tun0": ["10.8.0.2"]})

        ipconfig = "\n".join([
            "Wireless LAN adapter Wi-Fi:",
            "   IPv4 Address. . . . . . . . . . . : 192.168.1.20",
            "",
            "Unknown adapter AmneziaVPN:",
            "   IPv4 Address. . . . . . . . . . . : 10.8.0.8",
            "",
            "Unknown adapter OldTunnel:",
            "   Media State . . . . . . . . . . . : Media disconnected",
        ])
        found = {i["name"]: i for i in local_vpn.parse_ipconfig(ipconfig)}
        self.assertTrue(found["Unknown adapter AmneziaVPN"]["up"])
        self.assertEqual(found["Unknown adapter AmneziaVPN"]["addresses"], ["10.8.0.8"])
        self.assertFalse(found["Unknown adapter OldTunnel"]["up"])
        active = local_vpn.detect_active(local_vpn.parse_ipconfig(ipconfig))
        self.assertTrue(active["active"])
        self.assertIn("Amnezia", active["iface"])

        ifconfig = "\n".join([
            "utun0: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1380",
            "\tinet6 fe80::1%utun0 prefixlen 64",
            "utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1500",
            "\tinet 10.8.0.2 --> 10.8.0.2 netmask 0xffffffff",
        ])
        mac = local_vpn.detect_active(local_vpn.parse_ifconfig(ifconfig))
        self.assertEqual(mac["iface"], "utun4")
        self.assertEqual(local_vpn.parse_route_get("   interface: utun4\n"), ["utun4"])

    def test_linux_sysfs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tun = root / "tun0"
            eth = root / "eth0"
            tun.mkdir()
            eth.mkdir()
            (tun / "operstate").write_text("unknown\n", encoding="utf-8")
            (tun / "flags").write_text("0x1003\n", encoding="utf-8")
            (eth / "operstate").write_text("up\n", encoding="utf-8")
            (eth / "flags").write_text("0x1003\n", encoding="utf-8")
            route = "Iface Destination Gateway Flags\neth0 0003A8C0 00000000 0001\ntun0 00000000 00000000 0003\n"
            addr = "2: eth0    inet 192.168.1.5/24\n5: tun0    inet 10.8.0.2/32\n"
            found = local_vpn.collect_linux(root, route, addr)
            self.assertTrue(found["active"])
            self.assertEqual(found["iface"], "tun0")
            self.assertEqual(found["addresses"], ["10.8.0.2"])


class Geo(unittest.TestCase):
    def test_parse_and_fallback(self):
        parsed = local_vpn.parse_exit(NL, 10)
        self.assertEqual(parsed["country_code"], "NL")
        self.assertEqual(parsed["country"], "Нидерланды")
        self.assertEqual(parsed["flag"], "🇳🇱")
        self.assertTrue(parsed["flag_url"].endswith("/nl.svg"))
        self.assertEqual(local_vpn.russian_name("zz", "Exampleland"), "Exampleland")
        self.assertEqual(local_vpn.flag_emoji("n"), "")
        self.assertIsNone(local_vpn.parse_exit({"success": False}, 1))
        self.assertIsNone(local_vpn.parse_exit({"error": True, "ip": "203.0.113.10"}, 1))

        calls = []

        def fetch(url):
            calls.append(url)
            if "ipwho" in url:
                raise TimeoutError("slow")
            if "ipapi" in url:
                return {"error": True, "reason": "RateLimited"}
            return {
                "ip": "203.0.113.20", "country": "Germany", "country_code": "DE",
                "city": "Berlin", "organization": "Example",
            }

        got = local_vpn.lookup_exit(fetch, 20)
        self.assertEqual([u for u in local_vpn.EXIT_URLS], calls)
        self.assertTrue(all(u.startswith("https://") for u in calls))
        self.assertEqual(got["country"], "Германия")
        self.assertEqual(got["city"], "Berlin")
        self.assertEqual(got["ip"], "203.0.113.20")

    def test_cache_and_clear(self):
        calls = []

        def fetch(url):
            calls.append(url)
            if "ipwho" in url:
                return dict(NL)
            raise RuntimeError("next")

        state = {"active": True, "iface": "tun0", "addresses": ["10.8.0.2"]}
        watch = local_vpn.Watch(collect=lambda: dict(state), fetch=fetch, now=lambda: 1_000.0, ttl=90)
        watch.refresh_now()
        watch.refresh_now()
        snap = watch.snapshot(kick=False)
        self.assertEqual(len(calls), 1)
        self.assertTrue(snap["active"])
        self.assertEqual(snap["country"]["country"], "Нидерланды")
        self.assertIsNone(snap["error"])

        state = {"active": True, "iface": "wg0", "addresses": ["10.0.0.2"]}
        watch.collect = lambda: dict(state)
        watch.refresh_now()
        self.assertEqual(len(calls), 2)
        self.assertEqual(watch.snapshot(kick=False)["iface"], "wg0")

        state = {"active": False, "iface": "", "addresses": []}
        watch.collect = lambda: dict(state)
        watch.refresh_now()
        off = watch.snapshot(kick=False)
        self.assertFalse(off["active"])
        self.assertIsNone(off["country"])
        self.assertNotIn("SECRET", json.dumps(off))

    def test_snapshot_does_not_block(self):
        started = threading.Event()

        def fetch(url):
            started.set()
            time.sleep(0.4)
            return dict(NL)

        watch = local_vpn.Watch(
            collect=lambda: {"active": True, "iface": "tun0", "addresses": []},
            fetch=fetch, now=lambda: 50.0,
        )
        t0 = time.time()
        snap = watch.snapshot()
        self.assertLess(time.time() - t0, 0.3)
        self.assertIsNone(snap["country"])
        self.assertTrue(started.wait(2))
        self.assertTrue(watch.wait(2))
        done = watch.snapshot(kick=False)
        self.assertTrue(done["active"])
        self.assertEqual(done["country"]["country_code"], "NL")


if __name__ == "__main__":
    unittest.main()


class ExitTheme(unittest.TestCase):
    def test_exit_country_gets_theme(self):
        import local_vpn
        e = local_vpn.parse_exit({"ip": "203.0.113.5", "country_code": "JP", "country_name": "Japan"}, 1.0)
        self.assertEqual(e["theme"]["key"], "jp")
        self.assertEqual(e["theme"]["heroine"], "/theme/heroines/heroine_jp.webp")
        self.assertEqual(e["theme"]["background"], "/theme/backgrounds/bg_jp.webp")
