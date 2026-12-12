# -*- coding: utf-8 -*-
import json
import logging
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.getLogger("paramiko").setLevel(logging.CRITICAL + 1)
import amnezia_monitor as am  # noqa: E402
import dashboard  # noqa: E402
import dashboard_api as api  # noqa: E402
import demo_data  # noqa: E402

NOW = 1_800_000_000.0


class DNSParsing(unittest.TestCase):
    def test_adguard_and_unbound(self):
        text = "\n".join([
            '{"T":"2026-10-31T19:00:00+03:00","QH":"rr3.sn-4g5e.googlevideo.com","QT":"A","IP":"10.8.1.2"}',
            "[1800000000] unbound[1:0] info: 10.8.1.3 www.bbc.co.uk. A IN",
            "Oct 31 19:00:01 unbound[1:0]: info: 10.8.1.3 github.com. AAAA IN",
            "[1800000000] unbound[1:0] info: 10.8.1.3 1.0.8.10.in-addr.arpa. PTR IN",   # служебное — пропуск
            "[1800000000] unbound[1:0] info: start of service",                          # не запрос
            "garbage",
        ])
        e = am.parse_dns_log(text)
        self.assertEqual([x["domain"] for x in e], ["rr3.sn-4g5e.googlevideo.com", "www.bbc.co.uk", "github.com"])
        self.assertEqual(e[0]["ip"], "10.8.1.2")
        self.assertEqual(e[1]["ts"], 1800000000.0)
        self.assertIsNone(e[2]["ts"])
        self.assertEqual(am.root_domain("rr3.sn-4g5e.googlevideo.com"), "googlevideo.com")
        self.assertEqual(am.root_domain("www.bbc.co.uk"), "bbc.co.uk")
        self.assertEqual(am.root_domain("github.com"), "github.com")

    def test_ip_mapping_and_dedup(self):
        cfg = am.Config(servers=[am.ServerCfg(name="s", host="203.0.113.1")])
        store = am.Store(":memory:")
        peers = [{"pubkey": "K1=", "allowed_ips": "10.8.1.2/32", "client": "Телефон", "online": True,
                  "handshake": int(NOW) - 10, "rx": 1, "tx": 2, "endpoint": None, "container": "amnezia-awg"}]
        log1 = "[%d] u info: 10.8.1.2 a.example.com. A IN\n[%d] u info: 10.8.1.9 b.example.org. A IN\n" % (
            int(NOW) - 10, int(NOW) - 5)
        r = am.PollResult(server="s", ts=NOW, ssh_ok=True, reachable=True, tcp_ms=1, peers=peers)
        am.attach_dns(r, log1)
        am.process(store, cfg, r)
        # второй опрос: tail вернул старые строки + одну новую — старые не должны задвоиться
        r2 = am.PollResult(server="s", ts=NOW + 60, ssh_ok=True, reachable=True, tcp_ms=1, peers=peers)
        am.attach_dns(r2, log1 + "[%d] u info: 10.8.1.2 c.example.com. A IN\n" % (int(NOW) + 50))
        am.process(store, cfg, r2)
        rows = store.db.execute("SELECT client, site FROM dns ORDER BY id").fetchall()
        self.assertEqual([(x[0], x[1]) for x in rows],
                         [("Телефон", "example.com"), ("10.8.1.9", "example.org"), ("Телефон", "example.com")])

    def test_no_log_status(self):
        r = am.PollResult(server="s", ts=NOW)
        am.attach_dns(r, "   \n")
        self.assertEqual(r.dns_status, "no_log")

    def test_epoch_unbound_line(self):
        e = am.parse_dns_log("[1793965136] unbound[1:0] info: 10.8.1.2 example.com. A IN\n")
        self.assertEqual(len(e), 1)
        self.assertEqual(e[0]["ts"], 1793965136.0)
        self.assertEqual(e[0]["ip"], "10.8.1.2")
        self.assertEqual(e[0]["domain"], "example.com")
        self.assertEqual(e[0]["qtype"], "A")

    def test_read_paths_statuses_and_rotation(self):
        cmd = am.READ_ONLY_COMMANDS["dns_log"].format(docker="docker", c="amnezia-dns", n=3000)
        self.assertIn("/opt/unbound/etc/unbound/unbound.log", cmd)
        self.assertIn("/opt/unbound/etc/unbound/log-archive/unbound-*.log", cmd)
        self.assertIn("/opt/adguardhome/work/data/querylog.json", cmd)
        self.assertTrue(am._ALLOWED_RE.match(cmd))
        self.assertLessEqual(am.DNS_READ_BYTES * (1 + am.DNS_ARCHIVE_FILES), 50 * 1024 * 1024)
        now = 1_793_965_200.0
        missing = "AMNEZIA_DNS_ACTIVE_MISSING\n"
        self.assertEqual(am.interpret_dns_capture(missing, 0, now)["status"], "no_log")
        self.assertEqual(am.interpret_dns_capture("", 1, now)["status"], "unreadable")
        self.assertEqual(am.interpret_dns_capture("\n", 0, now)["status"], "empty")
        self.assertEqual(am.interpret_dns_capture("AMNEZIA_DNS_ACTIVE_MISSING\nAMNEZIA_DNS_FILE\n", 0, now)["status"], "empty")
        garbage = "AMNEZIA_DNS_FILE\nthis is not a dns line\n"
        self.assertEqual(am.interpret_dns_capture(garbage, 0, now)["status"], "unsupported")
        fresh = "[1793965136] unbound[1:0] info: 10.8.1.2 example.com. A IN"
        old = "[1793000000] unbound[1:0] info: 10.8.1.2 old.example.net. A IN"
        cap = "AMNEZIA_DNS_FILE\n%s\n%s\n" % (old, fresh)
        info = am.interpret_dns_capture(cap, 0, now)
        self.assertEqual(info["status"], "ok")
        self.assertEqual([x["domain"] for x in info["entries"]], ["example.com"])
        self.assertLess(info["coverage_sec"], 24 * 3600)
        self.assertIn("не достраивает", info["note"])
        # повторное чтение архива не удваивает уже сохранённые строки
        cfg = am.Config(servers=[am.ServerCfg(name="s", host="203.0.113.1")])
        store = am.Store(":memory:")
        peers = [{"pubkey": "K1=", "allowed_ips": "10.8.1.2/32", "client": "Телефон", "online": True,
                  "handshake": int(now) - 10, "rx": 1, "tx": 2, "endpoint": None, "container": "amnezia-awg"}]
        r = am.PollResult(server="s", ts=now, ssh_ok=True, reachable=True, tcp_ms=1, peers=peers)
        am.apply_dns_result(r, info)
        am.process(store, cfg, r)
        r2 = am.PollResult(server="s", ts=now + 60, ssh_ok=True, reachable=True, tcp_ms=1, peers=peers)
        again = am.interpret_dns_capture(cap + "[1793965180] unbound[1:0] info: 10.8.1.2 news.example.org. A IN\n",
                                         0, now + 60)
        am.apply_dns_result(r2, again)
        am.process(store, cfg, r2)
        rows = store.db.execute("SELECT domain FROM dns ORDER BY ts").fetchall()
        self.assertEqual([x[0] for x in rows], ["example.com", "news.example.org"])

    def test_whitelist_dns(self):
        c = am.READ_ONLY_COMMANDS["dns_log"].format(docker="docker", c="amnezia-dns", n=3000)
        self.assertTrue(am._ALLOWED_RE.match(c))
        c = am.READ_ONLY_COMMANDS["dns_docker_logs"].format(docker="sudo -n docker", c="amnezia-dns", n=3000)
        self.assertTrue(am._ALLOWED_RE.match(c))
        self.assertFalse(am._ALLOWED_RE.match("docker logs --tail 10 amnezia-dns; rm -rf /"))


OLD_DB = """
CREATE TABLE polls (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, reachable INTEGER, ssh_ok INTEGER,
  tcp_ms REAL, ping_ms REAL, uptime_s REAL, load1 REAL, nproc INTEGER, cpu_pct REAL,
  mem_pct REAL, mem_used INTEGER, mem_total INTEGER, rx_bps REAL, tx_bps REAL,
  peers_total INTEGER, peers_online INTEGER, error TEXT);
CREATE TABLE containers (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, name TEXT, type TEXT, up INTEGER, status TEXT);
CREATE TABLE peers (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, container TEXT, pubkey TEXT, client TEXT,
  endpoint TEXT, handshake INTEGER, rx INTEGER, tx INTEGER, online INTEGER);
CREATE TABLE events (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, kind TEXT, subject TEXT, message TEXT);
CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE dns (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, client TEXT, ip TEXT, domain TEXT, site TEXT, qtype TEXT);
CREATE INDEX idx_dns ON dns(server, ts);
"""


def _old_db(path, *, with_column=False):
    db = sqlite3.connect(path)
    db.executescript(OLD_DB)
    db.execute("INSERT INTO polls(ts, server, reachable, ssh_ok, peers_online) VALUES (1700000000, 'srv', 1, 1, 1)")
    db.execute("INSERT INTO containers(ts, server, name, type, up, status) VALUES (1700000000, 'srv', 'amnezia-dns', 'dns', 1, 'Up')")
    db.execute("INSERT INTO peers(ts, server, container, pubkey, client, online) VALUES (1700000000, 'srv', 'amnezia-awg', 'K=', 'phone', 1)")
    db.execute("INSERT INTO events(ts, server, kind, subject, message) VALUES (1700000000, 'srv', 'note', 'srv', 'kept')")
    db.execute("INSERT INTO state(key, value) VALUES ('srv:srv', ?)",
               (json.dumps({"dns_status": "ok", "interval_note": "keep-me"}),))
    db.execute("INSERT INTO dns(ts, server, client, ip, domain, site, qtype) VALUES (?,?,?,?,?,?,?)",
               (1700000100, "srv", "phone", "10.8.1.2", "example.com", "example.com", "A"))
    db.execute("INSERT INTO dns(ts, server, client, ip, domain, site, qtype) VALUES (?,?,?,?,?,?,?)",
               (1700000200, "srv", "phone", "10.8.1.2", "example.org", "example.org", "AAAA"))
    if with_column:
        db.execute("ALTER TABLE dns ADD COLUMN line_key TEXT")
    db.commit()
    db.close()


class LegacyDatabase(unittest.TestCase):
    def _counts(self, path):
        db = sqlite3.connect(path)
        out = {table: db.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
               for table in ("polls", "containers", "peers", "events", "state", "dns")}
        domains = [r[0] for r in db.execute("SELECT domain FROM dns ORDER BY id")]
        state = db.execute("SELECT value FROM state WHERE key='srv:srv'").fetchone()[0]
        cols = [r[1] for r in db.execute("PRAGMA table_info(dns)")]
        idx = [r[1] for r in db.execute("PRAGMA index_list(dns)")]
        db.close()
        return out, domains, state, cols, idx

    def test_old_db_migrates_without_losing_rows(self):
        path = os.path.join(tempfile.mkdtemp(), "old.db")
        _old_db(path)
        before = self._counts(path)
        store = am.Store(path)
        store.db.close()
        after, domains, state, cols, idx = self._counts(path)
        self.assertEqual(before[0], after)
        self.assertEqual(domains, ["example.com", "example.org"])
        self.assertIn("keep-me", state)
        self.assertIn("line_key", cols)
        self.assertTrue(any("idx_dns_line" in name for name in idx))
        # повторный запуск ничего не дублирует и не стирает
        am.Store(path).db.close()
        again, domains2, state2, _, _ = self._counts(path)
        self.assertEqual(again, after)
        self.assertEqual(domains2, domains)
        self.assertEqual(state2, state)

    def test_partial_column_without_index_is_idempotent(self):
        path = os.path.join(tempfile.mkdtemp(), "partial.db")
        _old_db(path, with_column=True)
        am.Store(path).db.close()
        am.Store(path).db.close()
        counts, domains, state, cols, idx = self._counts(path)
        self.assertEqual(counts["dns"], 2)
        self.assertEqual(counts["polls"], 1)
        self.assertEqual(domains, ["example.com", "example.org"])
        self.assertIn("keep-me", state)
        self.assertEqual(cols.count("line_key"), 1)
        self.assertTrue(any("idx_dns_line" in name for name in idx))


class Aggregation(unittest.TestCase):
    def test_bucketize(self):
        pts = [(0, 1), (10, 3), (55, 5), (99, None)]
        self.assertEqual(api.bucketize(pts, 0, 100, 2), [2.0, 5.0])
        self.assertEqual(api.bucketize(pts, 0, 100, 2, "sum"), [4, 5])
        self.assertEqual(api.bucketize([], 0, 100, 3), [None, None, None])

    def test_peer_deltas_and_reset(self):
        rows = [{"pubkey": "A", "ts": 0, "tx": 100, "rx": 10}, {"pubkey": "A", "ts": 60, "tx": 700, "rx": 70},
                {"pubkey": "A", "ts": 120, "tx": 50, "rx": 5}]   # сброс счётчиков
        d = api.peer_deltas(rows)["A"]
        self.assertEqual(d[0], (60, 600, 60, 60))
        self.assertEqual(d[1], (120, 50, 5, 60))

    def test_demo_snapshot(self):
        path, cfg, now = demo_data.demo_store(now=NOW)
        store = am.Store(path)
        servers = api.api_servers(store, cfg, now)
        self.assertEqual([s["name"] for s in servers], ["test1", "test2", "test3", "test4"])
        t3 = {s["name"]: s for s in servers}["test3"]
        self.assertTrue(t3["stale"])
        self.assertEqual(t3["status"], "up")
        self.assertIsNotNone(t3["peers_online"])
        d1 = api.api_server(store, cfg, "test1", now)
        self.assertEqual(d1["current"]["status"], "up")
        self.assertEqual(len(d1["series"]["down_bytes"]), 48)
        names = {u["client"]: u for u in d1["users"]}
        self.assertTrue(names["Иван — ноутбук"]["online"])
        self.assertFalse(names["Иван — телефон"]["online"])
        self.assertGreater(names["Иван — ноутбук"]["rate_down"], 0)
        self.assertGreater(names["Иван — ноутбук"]["down_24h"], 0)
        self.assertTrue(len(names["Мама"]["spark"]) > 5)
        self.assertEqual(d1["dns"]["status"], "ok")
        self.assertIn("youtube.com", [x["site"] for x in d1["dns"]["top"]])
        self.assertIn("Мама", [u["client"] for u in d1["dns"]["per_user"]])
        mama = next(c for c in d1["dns"]["clients"] if c["client"] == "Мама")
        self.assertTrue(mama["mapped"])
        self.assertGreater(mama["total"], 0)
        self.assertTrue(mama["domains"])
        self.assertIsNotNone(mama["domains"][0]["last_ts"])
        self.assertTrue(any(c["client"] == "Мама" for d in d1["dns"]["domains"] for c in d["clients"]))
        self.assertTrue(any("xray" in e["message"] for e in d1["events"]))
        d2 = api.api_server(store, cfg, "test2", now)
        self.assertEqual(d2["dns"]["status"], "no_log")
        self.assertIn("не найден", d2["dns"]["note"])
        d3 = api.api_server(store, cfg, "test3", now)
        self.assertEqual(d3["current"]["status"], "up")
        self.assertTrue(d3["current"]["stale"])
        self.assertTrue(d3["current"]["stale_error"])
        self.assertEqual(d3["dns"]["status"], "no_container")
        snap = api.api_snapshot(store, cfg, now)
        json.dumps(snap, ensure_ascii=False)          # сериализуется
        html = dashboard.render_html(snap, demo=True)
        self.assertIn("window.__DATA__", html)
        self.assertNotIn("CHANGE_ME", html)            # пароли не утекают в панель


class DnsActivity(unittest.TestCase):
    def test_client_and_reverse_domain(self):
        cfg = am.Config(servers=[am.ServerCfg(name="s", host="203.0.113.10")])
        store = am.Store(":memory:")
        now = NOW
        store.db.execute(
            "INSERT INTO polls(ts, server, reachable, ssh_ok, peers_online) VALUES (?,?,1,1,1)",
            (now, "s"))
        rows = [
            (now - 100, "s", "Телефон", "10.8.1.2", "www.example.com", "example.com", "A"),
            (now - 40, "s", "Телефон", "10.8.1.2", "www.example.com", "example.com", "AAAA"),
            (now - 10, "s", "Телефон", "10.8.1.2", "api.example.com", "example.com", "A"),
            (now - 20, "s", "Ноутбук", "10.8.1.3", "www.example.com", "example.com", "A"),
            (now - 5, "s", "10.8.1.9", "10.8.1.9", "news.example.org", "example.org", "A"),
        ]
        for r in rows:
            store.db.execute(
                "INSERT INTO dns(ts, server, client, ip, domain, site, qtype) VALUES (?,?,?,?,?,?,?)", r)
        store.commit()
        dns = api.api_server(store, cfg, "s", now)["dns"]
        self.assertEqual(dns["status"], "ok")
        by = {c["client"]: c for c in dns["clients"]}
        self.assertEqual(by["Телефон"]["total"], 3)
        self.assertTrue(by["Телефон"]["mapped"])
        self.assertEqual(by["Телефон"]["ips"], ["10.8.1.2"])
        phone = {x["domain"]: x for x in by["Телефон"]["domains"]}
        self.assertEqual(phone["www.example.com"]["n"], 2)
        self.assertEqual(phone["www.example.com"]["last_ts"], now - 40)
        self.assertEqual(phone["www.example.com"]["site"], "example.com")
        self.assertFalse(by["10.8.1.9"]["mapped"])
        self.assertEqual(dns["unmapped_queries"], 1)
        rev = {x["domain"]: x for x in dns["domains"]}
        who = {c["client"]: c["n"] for c in rev["www.example.com"]["clients"]}
        self.assertEqual(who, {"Телефон": 2, "Ноутбук": 1})
        self.assertEqual(rev["www.example.com"]["last_ts"], now - 20)
        self.assertTrue(any(x["site"] == "example.com" for x in dns["top"]))
        self.assertIn("Телефон", [u["client"] for u in dns["per_user"]])
        self.assertFalse(api.client_name_mapped("10.8.1.9"))
        self.assertFalse(api.client_name_mapped("fd00::2"))
        self.assertTrue(api.client_name_mapped("Телефон"))

    def test_long_list_keeps_frequent_and_recent(self):
        groups = []
        for i in range(150):
            groups.append({
                "client": "А", "ip": "10.8.1.2", "domain": "d%d.example.com" % i,
                "site": "example.com", "n": 150 - i, "last_ts": 1_000_000 + i,
            })
        old_client, old_dom = api.DNS_DOMAINS_PER_CLIENT, api.DNS_DOMAIN_CAP
        api.DNS_DOMAINS_PER_CLIENT = 10
        api.DNS_DOMAIN_CAP = 10
        try:
            act = api.dns_activity_from_groups(groups)
        finally:
            api.DNS_DOMAINS_PER_CLIENT = old_client
            api.DNS_DOMAIN_CAP = old_dom
        c = act["clients"][0]
        self.assertTrue(c["truncated"])
        self.assertEqual(c["domains_total"], 150)
        self.assertEqual(len(c["domains"]), 10)
        domains = {d["domain"] for d in c["domains"]}
        self.assertIn("d0.example.com", domains)       # самый частый
        self.assertIn("d149.example.com", domains)     # самый свежий
        self.assertTrue(act["domains_truncated"])
        self.assertEqual(act["domains_total"], 150)
        rev = {d["domain"] for d in act["domains"]}
        self.assertEqual(len(rev), 10)
        self.assertIn("d0.example.com", rev)
        self.assertIn("d149.example.com", rev)


class ExposureAndCorrelation(unittest.TestCase):
    SECRET = "SECRET-KEY-VALUE"
    HEADER_SECRET = "HEADER-SECRET-VALUE"

    def test_dump_conf_and_show_do_not_keep_secrets(self):
        old = "awg0\t%s\tPUB\t42000\toff\t4\t40\t70\t0\t0\t1\t2\t3\t4" % self.SECRET
        new = "awg0\t%s\tPUB\t51820\t7\t50\t80\t15\t18\t0\t0\t111\t222\t333\t444\t(null)\t(null)\t(null)\t(null)\t(null)\t%s\toff\n" % (
            self.SECRET, self.HEADER_SECRET)
        for text in (old, new):
            params = am.parse_awg_dump_params(text)
            blob = repr(params)
            self.assertNotIn(self.SECRET, blob)
            self.assertNotIn(self.HEADER_SECRET, blob)
        self.assertEqual(am.parse_awg_dump_params(old)["jc"], 4)
        self.assertEqual(am.parse_awg_dump_params(old)["h1"], "1")
        self.assertEqual(am.parse_awg_dump_params(new)["h4"], "444")
        self.assertEqual(am.parse_awg_dump_params(new)["s1"], 15)
        conf = "[Interface]\nPrivateKey = %s\nJc = 0\nS1 = 0\nS2 = 0\nH1 = 1\nH2 = 2\nH3 = 3\nH4 = 4\n[Peer]\nPresharedKey = %s\n" % (
            self.SECRET, self.HEADER_SECRET)
        parsed = am.parse_awg_conf(conf)
        self.assertNotIn(self.SECRET, repr(parsed))
        self.assertNotIn(self.HEADER_SECRET, repr(parsed))
        self.assertEqual(am.classify_exposure("awg", parsed)["exposure"], "plain")
        show = "interface: awg0\n  private key: %s\n  jc: 4\n  h1: 111-111\n  h2: 222\n  h3: 333\n  h4: 444\n" % self.SECRET
        shown = am.parse_awg_show(show)
        self.assertNotIn(self.SECRET, repr(shown))
        self.assertEqual(am.classify_exposure("awg", shown)["exposure"], "awg")
        hidden = am.parse_awg_show("interface: awg0\n  public key: PUB\n  listening port: 51820\n")
        self.assertTrue(hidden.get("_headers_omitted"))
        self.assertEqual(am.classify_exposure("awg", hidden)["exposure"], "plain")
        self.assertEqual(am.classify_exposure("awg", {"jc": 4, "s1": 0, "s2": 0, "_headers_omitted": True})["exposure"], "headers")
        fresh_key = "HEADER-SECRET-PLACEHOLDER"
        fresh = "\n".join([
            "[Interface]",
            "PrivateKey = %s" % self.SECRET,
            "Jc = 4", "Jmin = 10", "Jmax = 50",
            "S1 = 12", "S2 = 12", "S3 = 12", "S4 = 12",
            "H1 = 1", "H2 = 2", "H3 = 3", "H4 = 4",
            "HeaderProtectionKey = %s" % fresh_key,
            "RekeyAfterTime = 100-120",
            "RandomTrailers = on",
            "DisableCookies = on",
            "PersistentKeepalive = 25-35",
        ])
        parsed_fresh = am.parse_awg_conf(fresh)
        self.assertNotIn(fresh_key, repr(parsed_fresh))
        self.assertNotIn(self.SECRET, repr(parsed_fresh))
        self.assertTrue(parsed_fresh.get("_header_protection"))
        verdict = am.classify_exposure("awg", parsed_fresh)
        self.assertEqual(verdict["exposure"], "protected")
        self.assertNotIn(fresh_key, repr(verdict))
        self.assertIn("норма", verdict["note"])
        show_fresh = "interface: awg0\n  header protection key: %s\n  jc: 4\n  s3: 12\n" % fresh_key
        shown_fresh = am.parse_awg_show(show_fresh)
        self.assertNotIn(fresh_key, repr(shown_fresh))
        self.assertEqual(am.classify_exposure("awg", shown_fresh)["exposure"], "protected")
        self.assertEqual(am.classify_exposure("wireguard", {})["exposure"], "plain")
        self.assertEqual(am.classify_exposure("awg", {})["exposure"], "unknown")
        meta = show + am._AWG_SPLIT + "\n" + conf
        merged = am.awg_params_from_sources("", meta)
        self.assertNotIn(self.SECRET, repr(merged))
        self.assertEqual(merged["h1"], "111-111")

    def test_correlation_points_at_recent_client(self):
        now = NOW
        blocks = [
            {"ts": now - 6 * 3600, "verdict": "ok"},
            {"ts": now - 600, "verdict": "blocked_ru"},
        ]
        events = [
            {"client": "Мама", "ts": now - 600 - 400, "kind": "handshake"},
            {"client": "Офис", "ts": now - 5 * 3600, "kind": "dns"},
            {"client": "Чужой", "ts": now - 8 * 3600, "kind": "handshake"},
        ]
        corr = api.build_correlation(blocks, events, now - 24 * 3600, now)
        self.assertEqual(len(corr["matches"]), 1)
        hits = corr["matches"][0]["hits"]
        self.assertEqual(hits[0]["client"], "Мама")
        self.assertTrue(hits[0]["soon"])
        self.assertIn("Офис", [h["client"] for h in hits])
        self.assertFalse(next(h["soon"] for h in hits if h["client"] == "Офис"))
        self.assertNotIn("Чужой", [h["client"] for h in hits])
        self.assertNotIn("111", corr["note"])

    def test_api_exposes_iface_flag_without_params(self):
        cfg = am.Config(servers=[am.ServerCfg(name="s", host="203.0.113.10")])
        store = am.Store(":memory:")
        store.db.execute(
            "INSERT INTO polls(ts, server, reachable, ssh_ok) VALUES (?,?,1,1)", (NOW, "s"))
        store.db.execute(
            "INSERT INTO peers(ts, server, container, pubkey, client, handshake, rx, tx, online) "
            "VALUES (?,?,?,?,?,?,?,?,1)",
            (NOW, "s", "amnezia-wireguard", "K=", "Телефон", NOW - 400, 1, 2))
        store.db.execute(
            "INSERT INTO block_checks(ts, server, verdict, data) VALUES (?,?,?,?)",
            (NOW - 6 * 3600, "s", "ok", "{}"))
        store.db.execute(
            "INSERT INTO block_checks(ts, server, verdict, data) VALUES (?,?,?,?)",
            (NOW - 200, "s", "blocked_ru", "{}"))
        store.set_state("srv:s", {"awg_ifaces": {"amnezia-wireguard": {
            "exposure": "plain", "note": "Контейнер WireGuard, не AmneziaWG."}}, "dns_status": "no_log"})
        store.commit()
        d = api.api_server(store, cfg, "s", NOW)
        self.assertEqual(d["users"][0]["exposure"], "plain")
        self.assertNotIn(self.SECRET, json.dumps(d))
        self.assertEqual(d["correlation"]["matches"][0]["hits"][0]["client"], "Телефон")
        self.assertTrue(d["correlation"]["matches"][0]["hits"][0]["soon"])


class NatAndOverview(unittest.TestCase):
    def test_conntrack_and_nat_warning(self):
        text = "\n".join([
            "ipv4 2 udp 17 20 src=10.8.1.2 dst=172.17.0.3 sport=40000 dport=53 src=172.17.0.3 dst=172.17.0.2 sport=53 dport=40000",
            "ipv4 2 udp 17 20 src=127.0.0.1 dst=1.1.1.1 sport=1111 dport=53 src=1.1.1.1 dst=127.0.0.1 sport=53 dport=1111",
            "ipv4 2 tcp 6 20 src=10.8.1.2 dst=172.17.0.3 sport=1 dport=53 src=172.17.0.3 dst=10.8.1.2 sport=53 dport=1",
        ])
        got = am.parse_conntrack_dns(text)
        self.assertEqual(got, {"10.8.1.2": 1})
        self.assertTrue(am.ip_is_nat("127.0.0.1"))
        self.assertTrue(am.ip_is_nat("172.17.0.4"))
        self.assertFalse(am.ip_is_nat("10.8.1.2"))
        import host_flows
        cmd = host_flows.proc_command("", "4242")
        self.assertTrue(am._ALLOWED_RE.match(cmd), cmd)
        self.assertIn("nf_conntrack", cmd)
        self.assertTrue(am._ALLOWED_RE.match(host_flows.conntrack_command("sudo -n ", "4242")))
        entries = [{"ip": "172.17.0.4", "client": "172.17.0.4", "ts": NOW - 10, "domain": "www.example.com"}]
        am.attribute_nat_dns(entries, [{"client": "Телефон", "ip": "10.8.1.2", "flows": 1}], NOW)
        self.assertEqual(entries[0]["client"], "Телефон")
        loop = [{"ip": "127.0.0.1", "client": "127.0.0.1", "ts": NOW - 5, "domain": "cloudflare.com"}]
        am.attribute_nat_dns(loop, [{"client": "Телефон", "ip": "10.8.1.2", "flows": 1}], NOW)
        self.assertEqual(loop[0]["client"], "127.0.0.1")
        cfg = am.Config(servers=[am.ServerCfg(name="s", host="203.0.113.10")])
        store = am.Store(":memory:")
        store.db.execute("INSERT INTO polls(ts, server, reachable, ssh_ok) VALUES (?,?,1,1)", (NOW, "s"))
        store.db.execute(
            "INSERT INTO dns(ts, server, client, ip, domain, site, qtype) VALUES (?,?,?,?,?,?,?)",
            (NOW - 30, "s", "172.17.0.4", "172.17.0.4", "www.example.com", "example.com", "A"))
        store.db.execute(
            "INSERT INTO dns_flows(ts, server, client, ip, flows) VALUES (?,?,?,?,?)",
            (NOW - 20, "s", "Телефон", "10.8.1.2", 1))
        store.set_state("srv:s", {"dns_status": "ok", "awg_ifaces": {
            "amnezia-awg": {"exposure": "plain", "note": "Контейнер без обфускации."}}})
        store.commit()
        ov = api.api_overview(store, cfg, NOW)
        self.assertTrue(ov["dns"]["nat_warn"])
        self.assertIn("NAT", ov["dns"]["nat_note"])
        self.assertEqual(ov["dns"]["conntrack"][0]["client"], "Телефон")
        self.assertEqual(api.api_servers(store, cfg, NOW)[0]["exposure"], "plain")
        blob = json.dumps(ov)
        self.assertNotIn("SECRET", blob)
        self.assertNotIn("10.8.1.2", ov["dns"]["nat_note"])


class HTTPServerTest(unittest.TestCase):
    def test_endpoints(self):
        path, cfg, _ = demo_data.demo_store()
        from http.server import ThreadingHTTPServer
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.make_handler(lambda: am.Store(path), cfg, True))
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{port}"
            page = urllib.request.urlopen(base + "/").read().decode()
            self.assertIn("Amnezia Monitor", page)
            self.assertIn('id="localVpn"', page)
            self.assertIn("Российский трафик по клиентам", page)
            self.assertIn('"demo": true', page)
            srv = json.loads(urllib.request.urlopen(base + "/api/servers").read())
            self.assertEqual(len(srv), 4)
            d = json.loads(urllib.request.urlopen(base + "/api/server?name=test1").read())
            self.assertEqual(d["name"], "test1")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(base + "/api/server?name=nope")
            self.assertEqual(cm.exception.code, 404)
            calls = []

            def fake(refresh=False):
                calls.append(bool(refresh))
                return {"active": True, "iface": "tun0", "country": {
                    "country": "Нидерланды", "country_code": "NL", "flag": "🇳🇱",
                    "city": "Amsterdam", "ip": "203.0.113.10",
                }, "error": None, "pending": False}

            old = dashboard.local_vpn_status
            dashboard.local_vpn_status = fake
            try:
                body = json.loads(urllib.request.urlopen(base + "/api/local-vpn?refresh=1").read())
            finally:
                dashboard.local_vpn_status = old
            self.assertEqual(calls, [True])
            self.assertTrue(body["active"])
            self.assertEqual(body["country"]["country"], "Нидерланды")
            self.assertNotIn("SECRET", json.dumps(body))
        finally:
            httpd.shutdown()
            httpd.server_close()


class RuTraffic(unittest.TestCase):
    SECRET = "HeaderProtectionKeySECRET"

    def test_domains_and_ripe_placeholders(self):
        import ru_traffic
        self.assertTrue(ru_traffic.domain_is_ru("www.example.ru"))
        self.assertTrue(ru_traffic.domain_is_ru("vk.com"))
        self.assertTrue(ru_traffic.domain_is_ru("sub.yandex.ru"))
        self.assertFalse(ru_traffic.domain_is_ru("example.com"))
        self.assertFalse(ru_traffic.domain_is_ru(""))
        text = "\n".join([
            "ripencc|RU|ipv4|203.0.113.0|256|20200101|allocated",
            "ripencc|US|ipv4|198.51.100.0|256|20200101|allocated",
            "ripencc|RU|ipv4|203.0.113.0|256|20200101|reserved",
        ])
        nets = ru_traffic.RuNets(ru_traffic.parse_ripe_delegated(text))
        self.assertTrue(nets.contains("203.0.113.10"))
        self.assertFalse(nets.contains("198.51.100.1"))
        self.assertNotIn(self.SECRET, text)

    def test_flows_skip_private_and_nat(self):
        text = "\n".join([
            "ipv4 2 tcp 6 20 src=10.8.1.2 dst=203.0.113.50 sport=1 dport=443 packets=4 bytes=800 src=203.0.113.50 dst=10.8.1.2 sport=443 dport=1",
            "ipv4 2 tcp 6 20 src=127.0.0.1 dst=203.0.113.50 sport=1 dport=443 packets=1 bytes=1",
            "ipv4 2 tcp 6 20 src=10.8.1.3 dst=172.17.0.3 sport=1 dport=80 packets=1 bytes=1",
            "ipv4 2 udp 17 20 src=10.8.1.2 dst=198.51.100.9 sport=9 dport=53 packets=2 bytes=90",
        ])
        flows = am.parse_conntrack_flows(text)
        self.assertEqual([(f["src"], f["dst"], f["dport"]) for f in flows], [
            ("10.8.1.2", "203.0.113.50", 443),
            ("10.8.1.2", "198.51.100.9", 53),
        ])
        self.assertEqual(flows[0]["bytes"], 800)
        self.assertNotIn(self.SECRET, json.dumps(flows))

    def test_watch_off_by_default_and_overview(self):
        cfg = am.Config(servers=[am.ServerCfg(name="s", host="203.0.113.10")])
        self.assertFalse(cfg.ru_watch)
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "amnezia_monitor.db")
            Path(td, "ru-delegated.txt").write_text(
                "ripencc|RU|ipv4|203.0.113.0|256|20200101|allocated\n", encoding="utf-8")
            store = am.Store(db)
            r = am.PollResult(server="s", ts=NOW, ssh_ok=True, reachable=True, ru_watch=True, ru_flows=[{
                "client": "Мама", "src": "10.8.1.2", "dst": "203.0.113.50", "dport": 443,
                "proto": "tcp", "packets": 4, "bytes": 800,
            }, {
                "client": "Мама", "src": "10.8.1.2", "dst": "198.51.100.9", "dport": 443,
                "proto": "tcp", "packets": 1, "bytes": 10,
            }])
            am.process(store, cfg, r)
            row = store.db.execute("SELECT dst, ru FROM ru_flows ORDER BY dst").fetchall()
            self.assertEqual([(x["dst"], x["ru"]) for x in row], [("198.51.100.9", 0), ("203.0.113.50", 1)])
            store.db.execute(
                "INSERT INTO dns(ts, server, client, ip, domain, site, qtype) VALUES (?,?,?,?,?,?,?)",
                (NOW - 20, "s", "Мама", "10.8.1.2", "vk.com", "vk.com", "A"))
            store.commit()
            ov = api.api_overview(store, cfg, NOW)
            self.assertFalse(ov["ru"]["enabled"])
            self.assertTrue(ov["ru"]["list_ready"])
            mama = next(c for c in ov["ru"]["clients"] if c["client"] == "Мама")
            self.assertTrue(mama["suspect"])
            labels = [t["label"] for t in mama["top"]]
            self.assertIn("203.0.113.50:443", labels)
            self.assertIn("vk.com", labels)
            self.assertIn("ru", {m["kind"] for m in ov["correlation"]["clients"][0]["marks"]})
            blob = json.dumps(ov)
            self.assertNotIn(self.SECRET, blob)
            self.assertNotIn("password", blob)
            store.db.close()

    def test_collect_reads_conntrack_only_when_enabled(self):
        class Rec(am.Runner):
            def __init__(self):
                self.cmds = []

            def run(self, cmd):
                self.cmds.append(cmd)
                if "docker ps" in cmd:
                    return 0, "amnezia-awg|Up 1 hour|amnezia-awg|", ""
                if "inspect" in cmd:
                    return 0, "4242\n", ""
                if "conntrack -L -o extended" in cmd:
                    return 0, (
                        "ipv4 2 tcp 6 20 src=10.8.1.2 dst=203.0.113.50 sport=1 dport=443 "
                        "packets=3 bytes=30 src=203.0.113.50 dst=10.8.1.2 sport=443 dport=1"
                    ), ""
                return 0, "", ""

        off = Rec()
        srv = am.ServerCfg(name="s", host="203.0.113.10")
        am.collect(srv, lambda _s: off, NOW, {}, 180, probe=lambda _s: (1.0, None), ru_watch=False)
        self.assertFalse(any("conntrack" in c or "nf_conntrack" in c for c in off.cmds))
        on = Rec()
        res = am.collect(srv, lambda _s: on, NOW, {}, 180, probe=lambda _s: (1.0, None), ru_watch=True)
        self.assertTrue(any("conntrack -L -o extended" in c for c in on.cmds))
        self.assertEqual(res.ru_method, "host_conntrack")
        self.assertEqual(res.ru_flows[0]["dst"], "203.0.113.50")
        self.assertNotIn(self.SECRET, json.dumps(res.ru_flows))

    def test_button_writes_flag(self):
        import app_settings
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "servers.yaml"
            path.write_text("servers: []\n", encoding="utf-8")
            ctx = app_settings.SettingsContext(path, token="t", data_dir=td)
            self.assertNotIn("ru_watch", path.read_text(encoding="utf-8"))
            ctx.ru_watch({"enabled": True})
            raw = app_settings.read_raw(path)
            self.assertTrue(raw["ru_watch"]["enabled"])
            ctx.ru_watch({"enabled": False})
            self.assertFalse(app_settings.read_raw(path)["ru_watch"]["enabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
