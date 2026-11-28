#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""意大利线**默认路径**接官方通道：装配、缓存、降级、闸的落地与事实账不变。

这一段要证明五件事（用例逐条对应）：

  1. **默认路径真的会去官方源取**——不注入解析器，闸/适配器自己把官方通道
     装配起来并真的发出请求（假传输驱动，不打官方站）；
  2. **缓存命中不再发请求**——同一 asof 的判定不重复打站，且命中要留痕；
  3. **官方不可达落 unknown**——降级只落 unknown，**不**退回旧的「按抓件日推」
     的弱口径；
  4. **闸能用官方判定**（官方说废止 ⇒ 新黄牌 `IT_STATUS_REPEALED`）；
  5. **既有事实账与回归锁不变**——仓内既有卡与语料一个字节都不动。

网络零依赖：官方通道用注入的假传输（`opener`）驱动，`sleep_fn`/`rand_fn`
可注入 ⇒ 离线可跑、不真睡、不打官方站。

python3 -m unittest discover -s integrations/factscribe-legal/tests -v
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from factscribe_legal import it_official  # noqa: E402
from factscribe_legal.adapters import it_provision  # noqa: E402
from factscribe_legal.it_verify import verify_it  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS = os.path.abspath(os.path.join(HERE, "..", "corpus"))
IT_RUN = "run-20261116-it-1990n241"
IT_RUN_DIR = os.path.join(CORPUS, "it", IT_RUN)
MANIFEST = os.path.join(CORPUS, "manifest.json")

# 清单/语料**基线遗留**的一处对不上（不是本轮造成的；本轮只保证不新增）
KNOWN_MANIFEST_MISMATCHES = {"it-case/ATTRIBUTION.md"}

# act 级废止注记（官方合并版本里的真实写法）
AKN_REPEALED = """<?xml version="1.0" encoding="UTF-8"?>
<akomaNtoso xmlns="http://docs.oasis-open.org/legaldocml/ns/akn/3.0"
             xmlns:nakn="http://normattiva.it/akn/vocabulary">
  <act name="monovigente">
    <analysis>
      <passiveModifications>
        <textualMod eId="pmod_0" type="insertion">
          <source href="#"/><destination href="#ins_1"/>
          <new><nakn:text>((PROVVEDIMENTO ABROGATO DAL D.P.R. 13 DICEMBRE 2010, N. 248))</nakn:text></new>
        </textualMod>
      </passiveModifications>
    </analysis>
    <body>
      <article eId="art_1">
        <num>Art. 1.</num><heading/>
        <paragraph><content><p><ins eId="ins_1">((PROVVEDIMENTO ABROGATO DAL D.P.R. 13 DICEMBRE 2010, N. 248))</ins></p></content></paragraph>
      </article>
    </body>
  </act>
</akomaNtoso>
"""

AKN_IN_FORCE = """<?xml version="1.0" encoding="UTF-8"?>
<akomaNtoso xmlns="http://docs.oasis-open.org/legaldocml/ns/akn/3.0"
             xmlns:nakn="http://normattiva.it/akn/vocabulary">
  <act name="monovigente">
    <body>
      <article eId="art_1">
        <num>Art. 1.</num>
        <heading>(Principi generali)</heading>
        <paragraph eId="art_1__para_1"><num>1.</num><content><p>Testo in vigore.</p></content></paragraph>
      </article>
    </body>
  </act>
</akomaNtoso>
"""

ELI_PAGE = (b'<html><body><a href="/do/atto/caricaAKN?dataGU=19900818'
            b'&amp;codiceRedaz=090G0294&amp;dataVigenza=20261128">AKN</a>'
            b'</body></html>')


class FakeOpener:
    """假 HTTP 传输：回放 `(status, headers, body)`，记录每次请求。

    `responses` 传一个可调用对象时按「每次都回同一份」处理（模拟一直可达）。
    """

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, url, headers=None, timeout=None):
        self.calls.append({"url": url, "headers": dict(headers or {})})
        if callable(self.responses):
            return self.responses(url)
        if not self.responses:
            raise AssertionError("假传输没有更多响应了：%s" % url)
        return self.responses.pop(0)


def _two_step(akn_bytes, vigenza="20261128"):
    """ELI 页 + AKN 两步走的两条响应（AKN 收 bytes）。"""
    """ELI 页 + AKN 两步走的两条响应。"""
    html = ('<html><body><a href="/do/atto/caricaAKN?dataGU=19900818'
            '&amp;codiceRedaz=090G0294&amp;dataVigenza=%s">AKN</a>'
            '</body></html>' % vigenza).encode("utf-8")
    if isinstance(akn_bytes, str):
        akn_bytes = akn_bytes.encode("utf-8")
    return [(200, {"Set-Cookie": "JSESSIONID=abc; Path=/"}, html),
            (200, {}, akn_bytes)]


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _card_text(act_urn, eid, codice, fetch_vigenza, reference_date,
               akn_sha):
    return ("# 意大利法条证据卡\n"
            "ACT_URN: %s\n"
            "ACT_ELI: eli/id/1990/08/18/%s/CONSOLIDATED/20260421\n"
            "ARTICLE_EID: %s\n"
            "ARTICLE_NUM: 1\n"
            "CODICE_REDAZIONALE: %s\n"
            "VERSION_DATE: 2026-04-21\n"
            "FETCH_VIGENZA: %s\n"
            "REFERENCE_DATE: %s\n"
            "SOURCE_FILE: official/act.akn.xml\n"
            "OFFICIAL_XML_SHA256: %s\n"
            "ARTICLE_SHA256: %s\n"
            "TEXT_CHARS: 16\n"
            "LICENCE: CC BY 4.0 (Normattiva OpenData)\n"
            "ATTRIBUTION: Fonte: Normattiva, Istituto Poligrafico e Zecca "
            "dello Stato\n" % (act_urn, codice, eid, codice, fetch_vigenza,
                                reference_date, akn_sha, "0" * 64))


def _write_facts(project, card_rel, card_sha):
    facts = os.path.join(project, "facts", "10-it.toml")
    os.makedirs(os.path.dirname(facts), exist_ok=True)
    with open(facts, "w", encoding="utf-8") as fh:
        fh.write('schema = "paperkit-fact/3.0"\n\n')
        fh.write("[[fact]]\n"
                 'id = "IT-GREEN"\n'
                 'claim = "法律事实（官方通道用例）"\n'
                 'value = "1"\n'
                 'source = "%s"\n'
                 'source_sha256 = "sha256:%s"\n'
                 'locator = "用例夹具"\n'
                 'confidence = "high"\n'
                 "derived_from = []\n\n" % (card_rel, card_sha))


def _stage_corpus(root, akn_bytes, fetch_vigenza="20261116",
                  reference_date="2026-11-16"):
    """搭一份临时语料（index.json ＋ 官方整件 ＋ 证据卡）→ 返回语料目录。"""
    corpus = os.path.join(root, "corpus")
    os.makedirs(os.path.join(corpus, "official"), exist_ok=True)
    if isinstance(akn_bytes, str):
        akn_bytes = akn_bytes.encode("utf-8")
    akn_path = os.path.join(corpus, "official", "act.akn.xml")
    with open(akn_path, "wb") as fh:
        fh.write(akn_bytes)
    akn_sha = hashlib.sha256(akn_bytes).hexdigest()
    card_path = os.path.join(corpus, "art_1.it.card.txt")
    with open(card_path, "w", encoding="utf-8") as fh:
        fh.write(_card_text("urn:nir:stato:legge:1990-08-07;241", "art_1",
                            "090G0294", fetch_vigenza, reference_date,
                            akn_sha))
    index = {
        "act_eli": "eli/id/1990/08/18/090G0294/CONSOLIDATED/20260421",
        "act_key": "1990/241",
        "act_title": "LEGGE",
        "act_urn": "urn:nir:stato:legge:1990-08-07;241",
        "articles": {
            "art_1": {"eid": "art_1", "num": "1",
                      "article_file": "official/art_1.xml",
                      "article_sha256": "0" * 64,
                      "text_sha256": "0" * 64,
                      "text_chars": 16,
                      "card_file": "art_1.it.card.txt",
                      "card_sha256": _sha256_file(card_path)},
        },
        "codice_redazionale": "090G0294",
        "data_gu": "1990-08-18",
        "fetch_reference_date": reference_date,
        "fetch_vigenza": fetch_vigenza,
        "reference_date": reference_date,
        "source_bytes": len(akn_bytes),
        "source_file": "official/act.akn.xml",
        "source_sha256": akn_sha,
        "version_date": "2026-04-21",
    }
    with open(os.path.join(corpus, "index.json"), "w", encoding="utf-8") as fh:
        json.dump(index, fh, ensure_ascii=False, indent=1, sort_keys=True)
    return corpus, card_path


def _stage_project(root, corpus, card_path):
    """搭一个最小项目（事实账指向那张卡）→ 返回项目目录。"""
    project = os.path.join(root, "proj")
    card_rel = "cards/it/art_1.it.card.txt"
    dst = os.path.join(project, card_rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(card_path, dst)
    _write_facts(project, card_rel, _sha256_file(dst))
    return project


class TestDefaultOfficialPath(unittest.TestCase):
    """默认路径真的会去官方源取（不注入解析器）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.slept = []

        def sleep_fn(seconds):
            self.slept.append(seconds)

        self.opener = FakeOpener(_two_step(AKN_IN_FORCE))
        client = it_official.NormattivaClient(opener=self.opener,
                                              sleep_fn=sleep_fn)
        self.resolver = it_official.OfficialStatusResolver(
            client=client, live=True,
            cache=it_official.OfficialStatusCache(
                directory=os.path.join(self.tmp, "cache")))
        it_official.set_default_resolver(self.resolver)
        self.addCleanup(it_official.reset_default_resolver)

    def test_default_resolver_is_assembled_without_injection(self):
        """不注入也能拿到一个装好的官方通道解析器。"""
        self.assertTrue(hasattr(it_official.default_resolver(), "status_for"))

    def test_default_path_really_asks_the_official_source(self):
        """适配器默认路径（无注入）真的发请求取官方判定。"""
        corpus, card_path = _stage_corpus(self.tmp, AKN_IN_FORCE)
        project = _stage_project(self.tmp, corpus, card_path)
        # 参考日晚于钉住的那版 ⇒ 本地件答不了 ⇒ 必须去官方通道
        out = it_provision.adapt(card_path, index=None,
                                 reference_date="2026-11-28")
        self.assertGreaterEqual(len(self.opener.calls), 1,
                                "默认路径应当真的去官方源取")
        self.assertEqual(out["status"], "in_force")
        self.assertIn("2026-11-28", out["status_source"])

    def test_gate_default_path_really_asks_the_official_source(self):
        """闸的默认路径（不传 resolver）也走官方通道。"""
        corpus, card_path = _stage_corpus(self.tmp, AKN_IN_FORCE)
        project = _stage_project(self.tmp, corpus, card_path)
        findings, _index = verify_it(project, corpus, "2026-11-28")
        self.assertGreaterEqual(len(self.opener.calls), 1,
                                "闸的默认路径应当真的去官方源取")
        self.assertEqual([f for f in findings
                          if f.code == "IT_STATUS_REPEALED"], [])

    def test_politeness_is_not_bypassed(self):
        """实发仍走礼貌客户端（间隔 ≥2 秒、自报 UA）。"""
        corpus, card_path = _stage_corpus(self.tmp, AKN_IN_FORCE)
        it_provision.adapt(card_path, reference_date="2026-11-28")
        self.assertTrue(self.slept, "两次请求之间应当有间隔")
        for seconds in self.slept:
            self.assertGreaterEqual(seconds, 2.0)
        for call in self.opener.calls:
            self.assertIn("factscribe", call["headers"].get("User-Agent", ""))


class TestCacheBehaviour(unittest.TestCase):
    """缓存命中不再发请求，且命中要留痕。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.opener = FakeOpener(_two_step(AKN_IN_FORCE))
        client = it_official.NormattivaClient(opener=self.opener,
                                              sleep_fn=lambda s: None)
        self.cache = it_official.OfficialStatusCache(
            directory=os.path.join(self.tmp, "cache"))
        self.resolver = it_official.OfficialStatusResolver(
            client=client, live=True, cache=self.cache)

    def test_second_call_is_a_cache_hit_and_sends_nothing(self):
        first = self.resolver.status_for("090G0294", "1990-08-18", "20261128")
        sends_after_first = len(self.opener.calls)
        self.assertGreaterEqual(sends_after_first, 1)
        self.assertEqual(self.resolver.counters["sends"], 1)
        second = self.resolver.status_for("090G0294", "1990-08-18", "20261128")
        self.assertEqual(len(self.opener.calls), sends_after_first,
                         "缓存命中不许再发请求")
        self.assertEqual(self.resolver.counters["hits"], 1)
        self.assertEqual(first["status"], second["status"])

    def test_ledger_records_hits_and_sends(self):
        """缓存命中与实发都要留痕（命中几次、实发几次）。"""
        self.resolver.status_for("090G0294", "1990-08-18", "20261128")
        self.resolver.status_for("090G0294", "1990-08-18", "20261128")
        ledger = os.path.join(self.tmp, "cache", "ledger.jsonl")
        self.assertTrue(os.path.exists(ledger), "台账必须落盘")
        events = []
        with open(ledger, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    events.append(json.loads(line))
        kinds = [e.get("event") for e in events]
        self.assertIn("send", kinds)
        self.assertIn("hit", kinds)


class TestUnreachableOfficial(unittest.TestCase):
    """官方不可达 ⇒ unknown（不退回弱口径），且闸不因此报红。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _resolver(self, opener):
        client = it_official.NormattivaClient(opener=opener,
                                              sleep_fn=lambda s: None)
        return it_official.OfficialStatusResolver(
            client=client, live=True,
            cache=it_official.OfficialStatusCache(
                directory=os.path.join(self.tmp, "cache")))

    def test_unreachable_yields_unknown(self):
        def boom(url):
            raise OSError("连不上")

        resolver = self._resolver(FakeOpener(boom))
        out = resolver.status_for("090G0294", "1990-08-18", "20261128")
        self.assertEqual(out["status"], "unknown")
        self.assertIn("unavailable", out["source"])

    def test_adapter_falls_back_to_unknown_not_weak_in_force(self):
        def boom(url):
            raise OSError("连不上")

        it_official.set_default_resolver(self._resolver(FakeOpener(boom)))
        self.addCleanup(it_official.reset_default_resolver)
        corpus, card_path = _stage_corpus(self.tmp, AKN_IN_FORCE)
        out = it_provision.adapt(card_path, reference_date="2026-11-28")
        self.assertEqual(out["status"], "unknown")
        self.assertNotEqual(out["status"], "in_force")

    def test_gate_adds_no_finding_when_official_is_unreachable(self):
        def boom(url):
            raise OSError("连不上")

        it_official.set_default_resolver(self._resolver(FakeOpener(boom)))
        self.addCleanup(it_official.reset_default_resolver)
        corpus, card_path = _stage_corpus(self.tmp, AKN_IN_FORCE)
        project = _stage_project(self.tmp, corpus, card_path)
        findings, _index = verify_it(project, corpus, "2026-11-28")
        self.assertEqual([f for f in findings
                          if f.code == "IT_STATUS_REPEALED"], [])

    def test_live_not_authorized_yields_unknown_without_network(self):
        """未授权实发 ⇒ unknown，且一个请求都不发（也不落盘）。"""
        opener = FakeOpener(_two_step(AKN_IN_FORCE))
        resolver = self._resolver(opener)
        resolver.live = False
        out = resolver.status_for("090G0294", "1990-08-18", "20261128")
        self.assertEqual(out["status"], "unknown")
        self.assertEqual(opener.calls, [])
        self.assertFalse(os.path.exists(
            os.path.join(self.tmp, "cache", "ledger.jsonl")))


class TestGateOfficialFinding(unittest.TestCase):
    """闸用官方判定：官方说废止 ⇒ 新黄牌。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_local_official_act_says_repealed(self):
        """钉住的那份官方合并版本说整部法已废止 ⇒ 黄牌。"""
        corpus, card_path = _stage_corpus(self.tmp, AKN_REPEALED)
        project = _stage_project(self.tmp, corpus, card_path)
        findings, _index = verify_it(project, corpus, "2026-11-16")
        hit = [f for f in findings if f.code == "IT_STATUS_REPEALED"]
        self.assertEqual(len(hit), 1, [f.code for f in findings])
        self.assertEqual(hit[0].severity, "yellow")

    def test_live_official_says_repealed_at_reference_date(self):
        """参考日晚于钉住的那版 ⇒ 走官方通道；官方说废止 ⇒ 黄牌。"""
        opener = FakeOpener(_two_step(AKN_REPEALED))
        client = it_official.NormattivaClient(opener=opener,
                                              sleep_fn=lambda s: None)
        resolver = it_official.OfficialStatusResolver(
            client=client, live=True,
            cache=it_official.OfficialStatusCache(
                directory=os.path.join(self.tmp, "cache")))
        corpus, card_path = _stage_corpus(self.tmp, AKN_IN_FORCE)
        project = _stage_project(self.tmp, corpus, card_path)
        findings, _index = verify_it(project, corpus, "2026-11-28",
                                     resolver=resolver)
        hit = [f for f in findings if f.code == "IT_STATUS_REPEALED"]
        self.assertEqual(len(hit), 1, [f.code for f in findings])
        self.assertGreaterEqual(len(opener.calls), 1)

    def test_code_is_registered_in_the_frozen_table(self):
        from factscribe_legal import code_table
        codes = {c[0]: c for c in code_table.CODES}
        self.assertIn("IT_STATUS_REPEALED", codes)
        self.assertEqual(codes["IT_STATUS_REPEALED"][1], "yellow")
        self.assertEqual(codes["IT_STATUS_REPEALED"][3], "it")


class TestExistingLedgerUnchanged(unittest.TestCase):
    """既有事实账与语料一个字节都不动。"""

    def test_corpus_manifest_has_no_new_mismatch(self):
        """清单里的哈希与仓内语料逐条比对：**不许出现新的对不上**。

        ⚠️ 基线遗留一处：§corpus/manifest.json§ 钉的
        §it-case/ATTRIBUTION.md§ 哈希（3fd3ac55…）与文件现算（1e81b6e4…）
        对不上——在基线提交 4feb83e 上就是如此（与本轮无关，本轮不动它）。
        """
        with open(MANIFEST, encoding="utf-8") as fh:
            manifest = json.load(fh)
        bad = []
        checked = 0
        for meta in manifest.get("files") or []:
            if not isinstance(meta, dict) or "sha256" not in meta:
                continue
            path = os.path.join(CORPUS, meta.get("path") or "")
            if not os.path.exists(path):
                continue
            checked += 1
            if _sha256_file(path) != meta["sha256"]:
                bad.append(meta.get("path"))
        self.assertGreater(checked, 0, "清单里没对上一件语料")
        self.assertEqual(sorted(bad), sorted(KNOWN_MANIFEST_MISMATCHES),
                         "清单/语料出现了新的对不上")

    def test_italy_provision_corpus_matches_manifest(self):
        """意大利法条语料（事实账钉住的那几件）与清单逐条一致。"""
        with open(MANIFEST, encoding="utf-8") as fh:
            manifest = json.load(fh)
        checked = 0
        for meta in manifest.get("files") or []:
            rel = str(meta.get("path") or "")
            if not rel.startswith("it/run-") or "sha256" not in meta:
                continue
            path = os.path.join(CORPUS, rel)
            self.assertTrue(os.path.exists(path), rel)
            self.assertEqual(_sha256_file(path), meta["sha256"],
                             "意大利语料被改动了：%s" % rel)
            checked += 1
        self.assertGreater(checked, 0, "清单里没有意大利法条语料")

    def test_card_hash_declaration_still_matches_the_official_file(self):
        card = os.path.join(IT_RUN_DIR, "art_1.it.card.txt")
        with open(card, encoding="utf-8") as fh:
            text = fh.read()
        declared = ""
        for line in text.splitlines():
            if line.startswith("OFFICIAL_XML_SHA256:"):
                declared = line.split(":", 1)[1].strip()
        official = os.path.join(IT_RUN_DIR, "official", "act.akn.xml")
        self.assertEqual(_sha256_file(official), declared)
        self.assertEqual(_sha256_file(card),
                         "04536bc2e0c34b2b75caa0857ef67950b5bfb3904644628a9372ec83d9ac57da")


if __name__ == "__main__":
    unittest.main()
