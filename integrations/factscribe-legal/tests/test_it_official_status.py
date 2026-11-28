#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""意大利法条 status 的**官方自证**通道：判据、fail-closed、礼貌策略、接线。

为什么有这份测试
----------------
意大利法条 status 以前是**取件口径的弱口径**（"取件那天取到的就是那天生效的
版本"⇒ 推 in_force），不是官方效力判定。这份测试把新口径钉死：

  * **判据只认 act 级 `PROVVEDIMENTO ABROGATO`**（整部法被废止）⇒
    `repealed`；段落级标记（`ARTICOLO ABROGATO` / `COMMA ABROGATO` /
    `LETTERA ABROGATA` / `PERIODO ABROGATO`）**不算**整部法废止 ⇒
    仍是 `in_force`；
  * **官方取不到 / 判不出 ⇒ `unknown`**（不许猜成 in_force）：官方站回 HTML
    错误页、AKN 解析失败、标记出现在非判据位置、官方通道连不上；
  * **礼貌策略进代码**：请求间隔 ≥ 2 秒、429/403/5xx 分钟级指数退避、
    连续失败即停并记录、robots 禁路径不碰、User-Agent 自报用途与联系方式；
  * **接线**：`it_provision.adapt` 的 status/status_source 走官方口径。

网络零依赖：官方通道用注入的假传输（`opener`）驱动，`sleep_fn`/`rand_fn`
可注入 ⇒ 离线可跑、不真睡、不打官方站。

python3 -m unittest discover -s integrations/factscribe-legal/tests -v
"""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from factscribe_legal import it_official  # noqa: E402
from factscribe_legal.adapters import it_provision  # noqa: E402
from factscribe_legal.adapters.status import (STATUS_IN_FORCE,  # noqa: E402
                                             STATUS_REPEALED, STATUS_UNKNOWN)

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS = os.path.abspath(os.path.join(HERE, "..", "corpus"))
IT_RUN = "run-20261116-it-1990n241"
IT_RUN_190 = "run-20261116-it-2012n190"

# 本地实跑件（官方站取回的真实 AKN 样例）放在 git-ignored 的 audit/ 下：
# 不进版本库、CI 上没有 ⇒ 缺了就跳过（不许拿合成件冒充真件）。
LOCAL_FIXTURES = os.path.abspath(
    os.path.join(HERE, "..", "..", "..", "audit", "it-official-status"))

# ---- 合成 AKN：结构照官方件的样子搭（段落级标记 / act 级标记 / 噪音）----
NS_AKN = ('xmlns="http://docs.oasis-open.org/legaldocml/ns/akn/3.0" '
          'xmlns:nakn="http://normattiva.it/akn/vocabulary"')

AKN_ACT_REPEALED = """<?xml version="1.0" encoding="UTF-8"?>
<akomaNtoso {ns}>
  <act name="monovigente">
    <meta><identification source=""/></meta>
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
      <article eId="art_2">
        <num>Art. 2.</num><heading/>
        <paragraph><content><p><ins eId="ins_2">((PROVVEDIMENTO ABROGATO DAL D.P.R. 13 DICEMBRE 2010, N. 248))</ins></p></content></paragraph>
      </article>
    </body>
  </act>
</akomaNtoso>
""".format(ns=NS_AKN)

AKN_PARAGRAPH_ONLY = """<?xml version="1.0" encoding="UTF-8"?>
<akomaNtoso {ns}>
  <act name="monovigente">
    <body>
      <article eId="art_1">
        <num>Art. 1.</num>
        <heading>(Principi generali)</heading>
        <paragraph eId="art_1__para_19"><num>19.</num><content><p>COMMA ABROGATO DAL <ref href="/akn/it/act/decretoLegislativo/stato/2016-01-01/1"/></p></content></paragraph>
        <paragraph eId="art_1__para_20"><num>20.</num><content><p>LETTERA ABROGATA DAL <ref href="/akn/it/act/decretoLegge/stato/2020-04-08/1"/></p></content></paragraph>
        <paragraph eId="art_1__para_21"><num>21.</num><content><p>PERIODO ABROGATO DAL <ref href="/akn/it/act/decretoLegislativo/stato/2010-07-01/1"/></p></content></paragraph>
        <paragraph eId="art_1__para_22"><num>22.</num><content><p>((ARTICOLO ABROGATO DALLA L. 11 FEBBRAIO 2005, N. 15))</p></content></paragraph>
      </article>
    </body>
  </act>
</akomaNtoso>
""".format(ns=NS_AKN)

AKN_WORD_PROVVEDIMENTO = """<?xml version="1.0" encoding="UTF-8"?>
<akomaNtoso {ns}>
  <act name="monovigente">
    <body>
      <article eId="art_1">
        <num>Art. 1.</num>
        <heading>(Efficacia ed invalidita' del provvedimento amministrativo)</heading>
        <paragraph eId="art_1__para_1"><num>1.</num><content><p>Il presente regolamento disciplina l'efficacia del provvedimento amministrativo.</p></content></paragraph>
      </article>
    </body>
  </act>
</akomaNtoso>
""".format(ns=NS_AKN)

# 标记出现在**非判据位置**（标题里），既不是注记也不是结构位 ⇒ 判不出
AKN_AMBIGUOUS = """<?xml version="1.0" encoding="UTF-8"?>
<akomaNtoso {ns}>
  <act name="monovigente">
    <body>
      <article eId="art_1">
        <num>Art. 1.</num>
        <heading>PROVVEDIMENTO ABROGATO DAL D.P.R. 13 DICEMBRE 2010, N. 248</heading>
        <paragraph eId="art_1__para_1"><num>1.</num><content><p>Testo in vigore.</p></content></paragraph>
      </article>
    </body>
  </act>
</akomaNtoso>
""".format(ns=NS_AKN)

HTML_ERROR_PAGE = (b"<html><head><title>Errore</title></head>"
                   b"<body><h1>Errore</h1><p>Errore di sistema</p></body></html>")


def _sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def _local(name):
    return os.path.join(LOCAL_FIXTURES, name)


class FakeOpener:
    """假 HTTP 传输：按顺序回放 `(status, headers, body)`，记录每次请求。

    用来把官方通道的**两步走**、会话 Cookie、退避与 robots 纪律在离线里
    跑出来（不打官方站、不真睡）。
    """

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers=None, timeout=None):
        self.calls.append({"url": url, "headers": dict(headers or {})})
        if not self.responses:
            raise AssertionError("假传输没有更多响应了（不该多发请求）：%s" % url)
        status, hdrs, body = self.responses.pop(0)
        return status, dict(hdrs or {}), body


ELI_PAGE_HTML = (
    b"<html><body>"
    b"<a href=\"/do/atto/caricaAKN?dataGU=19900818&amp;codiceRedaz=090G0294"
    b"&amp;dataVigenza=20261116\">AKN</a>"
    b"</body></html>")


class TestActLevelJudgment(unittest.TestCase):
    """判据：act 级 `PROVVEDIMENTO ABROGATO` ⇒ repealed；段落级不算。"""

    def test_act_level_marker_means_repealed(self):
        out = it_official.judge_akn(AKN_ACT_REPEALED.encode("utf-8"))
        self.assertEqual(out["status"], STATUS_REPEALED)
        self.assertIn("PROVVEDIMENTO", out["reason"])
        self.assertGreaterEqual(out["evidence"]["act_repeal_notes"], 1)

    def test_paragraph_level_markers_do_not_mean_repealed(self):
        """段落级标记是**假绿陷阱**：在现行有效的法里也会出现。"""
        out = it_official.judge_akn(AKN_PARAGRAPH_ONLY.encode("utf-8"))
        self.assertEqual(out["status"], STATUS_IN_FORCE)
        counts = out["evidence"]["paragraph_markers"]
        self.assertEqual(counts.get("COMMA ABROGATO"), 1)
        self.assertEqual(counts.get("LETTERA ABROGATA"), 1)
        self.assertEqual(counts.get("PERIODO ABROGATO"), 1)
        self.assertEqual(counts.get("ARTICOLO ABROGATO"), 1)
        self.assertEqual(out["evidence"]["act_repeal_notes"], 0)

    def test_word_provvedimento_alone_is_not_repeal(self):
        """标题里的 `PROVVEDIMENTO`（"del provvedimento amministrativo"）不算。"""
        out = it_official.judge_akn(AKN_WORD_PROVVEDIMENTO.encode("utf-8"))
        self.assertEqual(out["status"], STATUS_IN_FORCE)
        self.assertEqual(out["evidence"]["act_repeal_notes"], 0)

    def test_real_in_force_corpus_acts(self):
        """仓内真官方件（事实账钉过哈希的那两份）⇒ 现行有效。"""
        for run, card in ((IT_RUN, "art_1.it.card.txt"),
                          (IT_RUN_190, "art_2.it.card.txt")):
            path = os.path.join(CORPUS, "it", run, "official", "act.akn.xml")
            with open(path, "rb") as fh:
                raw = fh.read()
            out = it_official.judge_akn(raw)
            self.assertEqual(out["status"], STATUS_IN_FORCE,
                             "%s 判成 %s" % (run, out["status"]))

    def test_real_in_force_act_still_carries_paragraph_markers(self):
        """真件里段落级标记确实存在 ⇒ 判据若用段落级就会误判。"""
        path = os.path.join(CORPUS, "it", IT_RUN_190, "official", "act.akn.xml")
        with open(path, "rb") as fh:
            raw = fh.read()
        out = it_official.judge_akn(raw)
        counts = out["evidence"]["paragraph_markers"]
        self.assertGreaterEqual(counts.get("COMMA ABROGATO", 0), 10)
        self.assertEqual(out["status"], STATUS_IN_FORCE)

    @unittest.skipUnless(os.path.exists(_local("akn3_rd1236_20261128_akn.bin")),
                         "本地实跑件不在（git-ignored 的 audit/ 目录）")
    def test_real_repealed_sample(self):
        """实跑件：官方合并版本里两篇条文整篇被替换成废止注记 ⇒ repealed。"""
        with open(_local("akn3_rd1236_20261128_akn.bin"), "rb") as fh:
            raw = fh.read()
        out = it_official.judge_akn(raw)
        self.assertEqual(out["status"], STATUS_REPEALED)

    @unittest.skipUnless(os.path.exists(_local("akn3_rd1236_20261128_akn.bin"))
                         and os.path.exists(_local("akn3_rd1236_20100101_akn.bin")),
                         "本地实跑件不在（git-ignored 的 audit/ 目录）")
    def test_same_act_two_dates_two_verdicts(self):
        """同一部法件、不同参考日 ⇒ 结论不同 ⇒ 官方是**按日期自证**的。"""
        with open(_local("akn3_rd1236_20100101_akn.bin"), "rb") as fh:
            old = fh.read()
        with open(_local("akn3_rd1236_20261128_akn.bin"), "rb") as fh:
            new = fh.read()
        self.assertEqual(it_official.judge_akn(old)["status"], STATUS_IN_FORCE)
        self.assertEqual(it_official.judge_akn(new)["status"], STATUS_REPEALED)


class TestFailClosed(unittest.TestCase):
    """官方取不到／判不出 ⇒ `unknown`（绝不猜成 in_force）。"""

    def test_html_error_page_is_unknown(self):
        """官方站回 HTML 错误页（两步走失败时的典型产物）⇒ 判不出。"""
        out = it_official.judge_akn(HTML_ERROR_PAGE)
        self.assertEqual(out["status"], STATUS_UNKNOWN)
        self.assertIn("AKN", out["reason"])

    def test_broken_xml_is_unknown(self):
        out = it_official.judge_akn(b"<akomaNtoso><act><body></act>")
        self.assertEqual(out["status"], STATUS_UNKNOWN)

    def test_article_slice_is_not_judgeable(self):
        """条文切片不是整件 ⇒ 判不出 act 级效力（不许拿切片推整部法）。"""
        path = os.path.join(CORPUS, "it", IT_RUN, "official", "art_1.xml")
        with open(path, "rb") as fh:
            raw = fh.read()
        out = it_official.judge_akn(raw)
        self.assertEqual(out["status"], STATUS_UNKNOWN)

    def test_ambiguous_marker_position_is_unknown(self):
        """标记出现在非判据位置 ⇒ 判不出 ⇒ unknown（fail-closed）。"""
        out = it_official.judge_akn(AKN_AMBIGUOUS.encode("utf-8"))
        self.assertEqual(out["status"], STATUS_UNKNOWN)

    def test_status_source_marks_the_official_channel(self):
        src = it_official.status_source_for(
            {"status": STATUS_REPEALED, "reason": "x"}, "2026-11-16")
        self.assertTrue(src.startswith("it:normattiva_akn"), src)
        self.assertIn("2026-11-16", src)


class TestAdapterWiring(unittest.TestCase):
    """`it_provision.adapt` 的 status 走官方口径。"""

    def test_real_card_uses_official_consolidated_version(self):
        out = it_provision.adapt(os.path.join(CORPUS, "it", IT_RUN,
                                              "art_1.it.card.txt"))
        self.assertEqual(out["status"], STATUS_IN_FORCE)
        self.assertEqual(out["status_source"], "it:normattiva_akn@2026-11-16")
        self.assertEqual(out["asof"], "2026-11-16")

    def _card(self, tmp, official=None, sha=None, extra=""):
        os.makedirs(os.path.join(tmp, "official"), exist_ok=True)
        raw = official if official is not None else AKN_ACT_REPEALED.encode("utf-8")
        with open(os.path.join(tmp, "official", "act.akn.xml"), "wb") as fh:
            fh.write(raw)
        card = ("# 意大利法条证据卡\n"
                "ACT_URN: urn:nir:stato:legge:1990-08-07;241\n"
                "ACT_ELI: eli/id/1990/08/18/090G0294/CONSOLIDATED/20260421\n"
                "ARTICLE_EID: art_1\n"
                "CODICE_REDAZIONALE: 090G0294\n"
                "FETCH_VIGENZA: 20261116\n"
                "REFERENCE_DATE: 2026-11-16\n"
                "SOURCE_FILE: official/act.akn.xml\n"
                "OFFICIAL_XML_SHA256: %s\n" % (sha or _sha256_bytes(raw)))
        card += extra
        path = os.path.join(tmp, "art_1.it.card.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(card)
        return path

    def test_repealed_act_is_repealed(self):
        """整部法被废止（act 级标记）⇒ repealed。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = self._card(tmp)
            out = it_provision.adapt(path)
        self.assertEqual(out["status"], STATUS_REPEALED)
        self.assertTrue(out["status_source"].startswith("it:normattiva_akn"))
        self.assertIn("2026-11-16", out["status_source"])

    def test_paragraph_level_only_stays_in_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._card(tmp, official=AKN_PARAGRAPH_ONLY.encode("utf-8"))
            out = it_provision.adapt(path)
        self.assertEqual(out["status"], STATUS_IN_FORCE)
        self.assertEqual(out["status_source"], "it:normattiva_akn@2026-11-16")

    def test_no_official_artifact_is_unknown(self):
        """官方件取不到 ⇒ unknown（不许退回取件口径的弱口径 in_force）。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "art_1.it.card.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# 意大利法条证据卡\n"
                         "ACT_URN: urn:nir:stato:legge:1990-08-07;241\n"
                         "ARTICLE_EID: art_1\n"
                         "FETCH_VIGENZA: 20261116\n")
            out = it_provision.adapt(path)
        self.assertEqual(out["status"], STATUS_UNKNOWN)
        self.assertNotEqual(out["status"], STATUS_IN_FORCE)
        self.assertIn("normattiva_akn", out["status_source"])

    def test_tampered_official_artifact_is_unknown(self):
        """官方件哈希与卡上声明不符 ⇒ 不用它判效力 ⇒ unknown。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = self._card(tmp, sha="0" * 64)
            out = it_provision.adapt(path)
        self.assertEqual(out["status"], STATUS_UNKNOWN)

    def test_version_gap_is_unknown(self):
        """参考日与官方件钉住的那天不一致 ⇒ 判不出 ⇒ unknown（版本差）。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = self._card(tmp)
            out = it_provision.adapt(path, reference_date="2026-11-20")
        self.assertEqual(out["status"], STATUS_UNKNOWN)
        self.assertIn("version_gap", out["status_source"])

    def test_injected_official_resolver_is_used(self):
        """注入的官方通道（现取）优先于本地件。"""
        calls = []

        def resolver(codice_redaz, data_gu, data_vigenza):
            calls.append((codice_redaz, data_gu, data_vigenza))
            return {"status": STATUS_REPEALED,
                    "source": "it:normattiva_akn_provvedimento_abrogato@2026-11-20",
                    "reason": "官方合并版本带 act 级废止注记",
                    "evidence": {}}

        with tempfile.TemporaryDirectory() as tmp:
            path = self._card(tmp)
            out = it_provision.adapt(path, reference_date="2026-11-20",
                                     official_resolver=resolver)
        self.assertEqual(out["status"], STATUS_REPEALED)
        self.assertEqual(out["status_source"],
                         "it:normattiva_akn_provvedimento_abrogato@2026-11-20")
        # 官方通道问的是「参考日生效的那一版」（时间/历史版本只走 AKN 通道）
        self.assertEqual(calls, [("090G0294", "1990-08-18", "20261120")])

    def test_unreachable_official_is_unknown(self):
        """官方通道连不上 ⇒ unknown（不许猜）。"""

        def resolver(codice_redaz, data_gu, data_vigenza):
            raise it_official.ItOfficialUnavailable("连不上")

        with tempfile.TemporaryDirectory() as tmp:
            path = self._card(tmp)
            out = it_provision.adapt(path, official_resolver=resolver)
        self.assertEqual(out["status"], STATUS_UNKNOWN)

    def test_effective_interval_stays_missing(self):
        """官方件没有生效区间 ⇒ effective_from/effective_to 仍是「—」。"""
        out = it_provision.adapt(os.path.join(CORPUS, "it", IT_RUN,
                                              "art_1.it.card.txt"))
        self.assertEqual(out["effective_from"], "—")
        self.assertEqual(out["effective_to"], "—")


class TestPoliteStrategy(unittest.TestCase):
    """礼貌策略进代码（间隔、退避、robots、UA、停手记录）。"""

    def _client(self, responses, **kw):
        self.slept = []
        self.randed = []

        def sleep_fn(seconds):
            self.slept.append(seconds)

        def rand_fn(low, high):
            self.randed.append((low, high))
            return (low + high) / 2.0

        opener = FakeOpener(responses)
        client = it_official.NormattivaClient(opener=opener, sleep_fn=sleep_fn,
                                              rand_fn=rand_fn, **kw)
        return client, opener

    def test_two_step_fetch_uses_same_session(self):
        client, opener = self._client([
            (200, {"Set-Cookie": "JSESSIONID=abc123; Path=/"}, ELI_PAGE_HTML),
            (200, {}, AKN_ACT_REPEALED.encode("utf-8")),
        ])
        url, raw = client.fetch_akn("090G0294", "1990-08-18", "20261116")
        self.assertIn("/do/atto/caricaAKN", url)
        self.assertIn("dataVigenza=20261116", url)
        self.assertIn(b"<akomaNtoso", raw[:4000])
        self.assertEqual(len(opener.calls), 2)
        # 第一发建会话，第二发必须带同一会话的 Cookie
        self.assertIn("JSESSIONID=abc123",
                      opener.calls[1]["headers"].get("Cookie", ""))

    def test_minimum_interval_between_requests(self):
        client, opener = self._client([
            (200, {"Set-Cookie": "JSESSIONID=abc; Path=/"}, ELI_PAGE_HTML),
            (200, {}, AKN_ACT_REPEALED.encode("utf-8")),
        ])
        client.fetch_akn("090G0294", "1990-08-18", "20261116")
        self.assertTrue(self.slept, "两发之间应当有间隔")
        for seconds in self.slept:
            self.assertGreaterEqual(seconds, 2.0)
        for low, high in self.randed:
            self.assertGreaterEqual(low, 2.0)

    def test_backoff_on_429_is_minute_level(self):
        client, opener = self._client([
            (429, {"Retry-After": "30"}, b"troppo"),
            (200, {"Set-Cookie": "JSESSIONID=abc; Path=/"}, ELI_PAGE_HTML),
            (200, {}, AKN_ACT_REPEALED.encode("utf-8")),
        ])
        client.fetch_akn("090G0294", "1990-08-18", "20261116")
        self.assertTrue(self.slept)
        self.assertGreaterEqual(max(self.slept), 30.0)

    def test_backoff_on_403_and_5xx(self):
        for code in (403, 500, 503):
            with self.subTest(code=code):
                client, opener = self._client([
                    (code, {}, b"errore"),
                    (200, {"Set-Cookie": "JSESSIONID=abc; Path=/"}, ELI_PAGE_HTML),
                    (200, {}, AKN_ACT_REPEALED.encode("utf-8")),
                ])
                client.fetch_akn("090G0294", "1990-08-18", "20261116")
                self.assertTrue(self.slept)
                self.assertGreaterEqual(max(self.slept), 30.0)

    def test_continuous_failure_stops_and_records(self):
        client, opener = self._client([(503, {}, b"errore")] * 6)
        with self.assertRaises(it_official.ItOfficialUnavailable):
            client.fetch_akn("090G0294", "1990-08-18", "20261116")
        self.assertTrue(client.failures, "失败必须记录")
        self.assertTrue(client.stopped, "连续失败后必须停手")
        calls = len(opener.calls)
        with self.assertRaises(it_official.ItOfficialUnavailable):
            client.fetch_akn("090G0294", "1990-08-18", "20261116")
        self.assertEqual(len(opener.calls), calls, "停手后不许再打站点")

    def test_robots_disallowed_paths_are_refused(self):
        for path in ("/ricerca/avanzata", "/mfr/ricerca/", "/do/atto/x"):
            client, opener = self._client([])
            if path.startswith("/do/"):
                self.assertTrue(it_official.robots_allows(path))
                continue
            self.assertFalse(it_official.robots_allows(path))
            with self.assertRaises(it_official.ItOfficialRobots):
                client._get(path)
            self.assertEqual(opener.calls, [], "禁路径不许发请求")

    def test_user_agent_identifies_itself(self):
        ua = it_official.USER_AGENT
        self.assertIn("factscribe", ua.lower())
        self.assertIn("contact:", ua.lower())
        self.assertNotIn("Mozilla", ua)

    def test_caricaakn_param_mismatch_is_rejected(self):
        """页面里的链接参数与本次取件参数不一致 ⇒ 不取（防串件）。"""
        html = (b"<html><body><a href=\"/do/atto/caricaAKN?dataGU=19900818"
                b"&amp;codiceRedaz=090G0294&amp;dataVigenza=20200101\">x</a>"
                b"</body></html>")
        client, opener = self._client([(200, {}, html)])
        with self.assertRaises(it_official.ItOfficialError):
            client.fetch_akn("090G0294", "1990-08-18", "20261116")
        self.assertEqual(len(opener.calls), 1, "参数不一致时不得发第二发")

    def test_non_akn_body_is_rejected(self):
        client, opener = self._client([
            (200, {"Set-Cookie": "JSESSIONID=abc; Path=/"}, ELI_PAGE_HTML),
            (200, {}, HTML_ERROR_PAGE),
        ])
        with self.assertRaises(it_official.ItOfficialError):
            client.fetch_akn("090G0294", "1990-08-18", "20261116")

    def test_status_for_returns_decision(self):
        client, opener = self._client([
            (200, {"Set-Cookie": "JSESSIONID=abc; Path=/"}, ELI_PAGE_HTML),
            (200, {}, AKN_ACT_REPEALED.encode("utf-8")),
        ])
        out = client.status_for("090G0294", "1990-08-18", "20261116")
        self.assertEqual(out["status"], STATUS_REPEALED)
        self.assertIn("2026-11-16", out["source"])


if __name__ == "__main__":
    unittest.main()
