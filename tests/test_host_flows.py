# -*- coding: utf-8 -*-
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import amnezia_monitor as am  # noqa: E402
import conntrack_setup  # noqa: E402
import host_flows  # noqa: E402

EXTENDED = "\n".join([
    "ipv4     2 udp      17 29 src=10.8.1.2 dst=172.17.0.3 sport=40000 dport=53 packets=1 bytes=70 "
    "src=172.17.0.3 dst=10.8.1.2 sport=53 dport=40000 packets=1 bytes=90 mark=0 use=1",
    "ipv4     2 tcp      6 100 src=10.8.1.2 dst=203.0.113.50 sport=44000 dport=443 packets=4 bytes=800 "
    "src=203.0.113.50 dst=10.8.1.2 sport=443 dport=44000 packets=3 bytes=400 [ASSURED] mark=0 use=1",
    "ipv4     2 tcp      6 20 src=127.0.0.1 dst=203.0.113.50 sport=1 dport=443 packets=1 bytes=40 "
    "src=203.0.113.50 dst=127.0.0.1 sport=443 dport=1 packets=1 bytes=40",
])
TCPDUMP = "\n".join([
    "12:00:00.000000 IP 10.8.1.2.40000 > 172.17.0.3.53: 12345+ A? www.example.ru. (32)",
    "12:00:00.100000 IP 10.8.1.3.40001 > 172.17.0.3.53: 9+ A? www.example.com. (32)",
    "12:00:01.000000 IP 10.8.1.2.44000 > 203.0.113.50.443: Flags [S], seq 1, win 64, length 0",
    "12:00:01.100000 IP 127.0.0.1.9 > 203.0.113.50.443: Flags [S], seq 1, win 1, length 0",
])


class Parse(unittest.TestCase):
    def test_extended_conntrack_and_tcpdump(self):
        dns = am.parse_conntrack_dns(EXTENDED)
        self.assertEqual(dns, {"10.8.1.2": 1})
        flows = am.parse_conntrack_flows(EXTENDED)
        self.assertEqual([(f["src"], f["dst"], f["dport"], f["bytes"]) for f in flows],
                         [("10.8.1.2", "203.0.113.50", 443, 800)])
        queries = host_flows.parse_tcpdump_dns(TCPDUMP)
        self.assertEqual(queries, [
            {"ip": "10.8.1.2", "domain": "www.example.ru"},
            {"ip": "10.8.1.3", "domain": "www.example.com"},
        ])
        syn = host_flows.parse_tcpdump_syn(TCPDUMP)
        self.assertEqual([(s["src"], s["dst"], s["dport"]) for s in syn], [
            ("10.8.1.2", "203.0.113.50", 443),
            ("127.0.0.1", "203.0.113.50", 443),
        ])
        blob = EXTENDED + TCPDUMP
        self.assertNotIn("BEGIN ", blob)
        self.assertNotIn("password", blob.lower())

    def test_attribute_fresh_docker_dns(self):
        now = 1_000_000.0
        entries = [
            {"ip": "172.17.0.4", "client": "172.17.0.4", "domain": "www.example.ru", "ts": now - 10},
            {"ip": "172.17.0.4", "client": "172.17.0.4", "domain": "www.example.com", "ts": now - 10},
            {"ip": "127.0.0.1", "client": "127.0.0.1", "domain": "www.example.ru", "ts": now - 5},
            {"ip": "172.17.0.4", "client": "172.17.0.4", "domain": "www.example.ru", "ts": now - 500},
        ]
        names = {"10.8.1.2": "Мама", "10.8.1.3": "Телефон"}
        host_flows.attribute_domains(entries, host_flows.parse_tcpdump_dns(TCPDUMP),
                                     lambda ip: names.get(ip, ip), am.ip_is_nat, now)
        self.assertEqual(entries[0]["client"], "Мама")
        self.assertEqual(entries[1]["client"], "Телефон")
        self.assertEqual(entries[2]["client"], "127.0.0.1")
        self.assertEqual(entries[3]["client"], "172.17.0.4")


class Probe(unittest.TestCase):
    def _assert_allowed(self, cmd):
        self.assertTrue(am._ALLOWED_RE.match(cmd), cmd)

    def test_host_conntrack_then_stop(self):
        calls = []

        def run(cmd):
            calls.append(cmd)
            self._assert_allowed(cmd)
            if "inspect" in cmd:
                return 0, "4242\n", ""
            if "conntrack -L -o extended" in cmd:
                return 0, EXTENDED, ""
            return 1, "", "not found"

        info = host_flows.probe(run, "docker", "amnezia-awg2", "awg0")
        self.assertEqual(info["method"], "host_conntrack")
        self.assertFalse(info["install"])
        self.assertFalse(any("tcpdump" in c for c in calls))
        self.assertIn("amnezia-awg2", info["note"])

    def test_proc_when_binary_missing(self):
        def run(cmd):
            self._assert_allowed(cmd)
            if "inspect" in cmd:
                return 0, "4242\n", ""
            if "conntrack -L" in cmd:
                return 127, "", "nsenter: failed to execute conntrack: No such file or directory"
            if "nf_conntrack" in cmd:
                return 0, EXTENDED, ""
            return 1, "", "not found"

        info = host_flows.probe(run, "sudo -n docker", "cascade-awg", "awg0")
        self.assertEqual(info["method"], "proc")
        self.assertIn("/proc", info["note"])

    def test_tcpdump_when_neither_table(self):
        calls = []

        def run(cmd):
            calls.append(cmd)
            self._assert_allowed(cmd)
            if "inspect" in cmd:
                return 0, "7\n", ""
            if "conntrack" in cmd or "nf_conntrack" in cmd:
                return 127, "", "conntrack: not found"
            if "udp port 53" in cmd:
                return 0, TCPDUMP, ""
            if "tcp[13]" in cmd:
                return 124, TCPDUMP, ""
            return 1, "", "not found"

        info = host_flows.probe(run, "docker", "amnezia-awg2", "awg0")
        self.assertEqual(info["method"], "tcpdump")
        self.assertFalse(info["install"])
        self.assertTrue(any("tcpdump" in c for c in calls))

    def test_install_offered_when_no_tools(self):
        def run(cmd):
            self._assert_allowed(cmd)
            if "inspect" in cmd:
                return 0, "7\n", ""
            return 127, "", "sh: conntrack: not found\nsh: tcpdump: not found"

        info = host_flows.probe(run, "docker", "amnezia-awg2", "awg0")
        self.assertEqual(info["method"], "none")
        self.assertTrue(info["install"])
        self.assertIn("tcpdump", info["note"])

    def test_bad_names_rejected(self):
        info = host_flows.probe(lambda c: (0, "", ""), "docker", "amnezia-awg; rm", "awg0")
        self.assertEqual(info["method"], "none")
        self.assertFalse(am._ALLOWED_RE.match("nsenter -t 1 -n conntrack -L -o extended; rm -rf /"))
        self.assertFalse(am._ALLOWED_RE.match("docker inspect -f '{{.State.Pid}}' bad name"))


class InstallCommands(unittest.TestCase):
    def test_only_package_install(self):
        for cmd in conntrack_setup.allowed_commands():
            low = cmd.lower()
            self.assertNotIn("docker", low)
            self.assertNotIn("iptables", low)
            self.assertNotIn("wg ", low)
            self.assertNotIn("restart", low)
        self.assertEqual(
            conntrack_setup.install_command("/usr/bin/apt-get", False),
            "sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y conntrack")
        self.assertEqual(
            conntrack_setup.install_command("/usr/bin/dnf", True),
            "dnf install -y conntrack-tools")
