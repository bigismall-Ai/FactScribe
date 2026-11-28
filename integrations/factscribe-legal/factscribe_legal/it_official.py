# -*- coding: utf-8 -*-
"""意大利法条 status 的**官方自证**通道（国家官方法律数据库的合并版本）。

这条通道回答一个问题：**这部法件在参考日那天到底还算不算有效？**
以前是"取件口径"（取件那天取到的就是那天生效的版本 ⇒ 推 in_force），
那是**取件事实**，不是官方判定；现在改成从**国家官方法律数据库的合并版本**
里读官方自证。

对外措辞（三条，不可改）
------------------------
1. 只能写「**国家官方法律数据库的合并版本**」，不能写「官方公布的正式文本」
   这类说法——官方电子文本自述不具官方性质，唯一正式文本是纸质《意大利共和国
   官方公报》（Gazzetta Ufficiale）；复用官方电子文本须注明出处＋注明
   「非正式且免费」（官方许可自 2026-01-01 起为 CC BY 4.0）。
2. 判定**只认 act 级 `PROVVEDIMENTO ABROGATO`**：整部法件被废止。
   段落级标记（`ARTICOLO ABROGATO` / `COMMA ABROGATO` /
   `LETTERA ABROGATA` / `PERIODO ABROGATO`）**不算**整部法废止——
   实测现行有效的 190/2012 合并版本里就有 10 处 `COMMA ABROGATO`。
3. **时间与历史版本查询只走 AKN 通道**：官方 OpenData JSON 的 `dataVigenza`
   实测不生效（传历史日期仍返回现行版），按日期取历史版本只能两步走取 AKN。

判据怎么落（`judge_akn`）
--------------------------
官方合并版本里，整部法被废止时，它的条文正文会**整篇**被替换成废止注记，
形如 `((PROVVEDIMENTO ABROGATO DAL D.P.R. 13 DICEMBRE 2010, N. 248))`，
并在 `<analysis><passiveModifications>` 里留一条同样的注记。本模块据此判定：

  * **结构位命中**（act 级）：某个**正文**元素（`p` / `ins` / `nakn:text`）
    的首段文字以废止注记开头 ⇒ `repealed`；
  * **全文命中但不在结构位** ⇒ **判不出** ⇒ `unknown`（fail-closed，不猜）；
  * **一处不中** ⇒ `in_force`（官方合并版本仍在提供该件 ⇒ 现行有效）。

⚠️ 三个已知陷阱（都实跑过，勿改口径）：
  * `PROVVEDIMENTO` 单独出现不算（1990/241 的标题「EFFICACIA ED INVALIDITA'
    DEL PROVVEDIMENTO AMMINISTRATIVO」实测 1 处）；
  * `ARTICOLO ABROGATO` 也不算整部法废止（1990/241 实测 2 处）；
  * 官方站回 HTML 错误页时**绝不能**当成"官方没标废止 ⇒ in_force"，
    那是把失败页读成了有效结论 ⇒ 判不出 ⇒ `unknown`。

礼貌策略（红线，进代码而不只在报告里）
--------------------------------------
* 遵守 robots.txt：官方实测 `Allow: /`、`Disallow: /mfr/ricerca/`、
  `Disallow: /ricerca/` ⇒ 这两条路径**不碰**（`robots_allows` 直接拒）；
* **串行单线程**（进程内锁），两次请求间隔 ≥ 2 秒（默认 2.5–4.0 秒随机）；
* User-Agent **自报用途与联系方式，不伪装浏览器**；
* 遇 429/403/5xx 立刻**分钟级指数退避**（30s → 60s → 120s → 240s，
  封顶 300s；`Retry-After` 更大时按它来）；
* **连续失败就停并记录**（`failures` 列表 ＋ `stopped` 闸），不再打站点；
* 不批量抓取、不建大规模下载脚本：一次只取一件、一天一版。

两步走（为什么不能省）
----------------------
官方网站的正确打开姿势：① 先 GET ELI 的 CONSOLIDATED 页建立 servlet 会话
（CookieJar 接住 JSESSIONID ＋ NCC 亲和）；② 从页面里解析**参数一致**的
`/do/atto/caricaAKN` 链接（HTML 实体要先 unescape，三参数须与本次取件参数
一致，防串件）；③ 带同一会话 GET 该链接拿 AKN XML。单发会拿到 32 KB 的
HTML 错误页——本模块把「返回的不是 AKN」当失败处理（fail-closed）。

本模块**只读、零 LLM、不写盘**；网络访问全部可注入（`opener` / `sleep_fn` /
`rand_fn`）⇒ 离线测试不真睡、不打官方站。
"""
import base64
import hashlib
import html
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

__all__ = [
    "ACT_REPEAL_MARKER", "PARA_MARKERS", "ROBOTS_DISALLOWED",
    "BASE_URL", "USER_AGENT", "MIN_INTERVAL_S", "BACKOFF_START_S",
    "BACKOFF_MAX_S", "DEFAULT_MAX_ATTEMPTS", "TIMEOUT_S",
    "ItOfficialError", "ItOfficialUnavailable", "ItOfficialRobots",
    "judge_akn", "official_status", "status_source_for", "robots_allows",
    "compact_iso", "NormattivaClient",
    "ENV_LIVE", "ENV_CACHE", "DEFAULT_CACHE_DIR", "LEDGER_NAME",
    "live_allowed", "cache_key", "OfficialStatusCache",
    "OfficialStatusResolver", "default_resolver", "set_default_resolver",
    "reset_default_resolver", "status_at_reference", "resolve_status",
]

# ---- 判据标记 ----------------------------------------------------------
# act 级：整部法件被废止（唯一认可的废止判据）。
ACT_REPEAL_MARKER = "PROVVEDIMENTO ABROGATO"
# 段落级：单条/单款/单字母/单期间被废止 ⇒ **不算**整部法废止。
PARA_MARKERS = ("ARTICOLO ABROGATO", "COMMA ABROGATO", "LETTERA ABROGATA",
                "PERIODO ABROGATO")

# 官方合并版本里，废止注记只出现在**正文**元素里；标题/元数据不算判据位。
_NOTE_TAGS = ("p", "ins", "text")
_NOT_HEADINGS = ("heading", "docTitle", "shortTitle", "meta", "identification",
                 "FRBRWork", "preservation")
_ACT_NOTE_RE = re.compile(r"^\(*\s*PROVVEDIMENTO\s+ABROGATO\b")
_ACT_MARKER_RE = re.compile(r"PROVVEDIMENTO\s+ABROGATO")

# ---- 官方站点常量 ------------------------------------------------------
BASE_URL = "https://www.normattiva.it"
# 自报用途与联系方式（**不伪装浏览器**）。仓内同一套口径见
# experiments/fs-textreuse-pan/REPORT-PAN.md:38。
USER_AGENT = ("factscribe-legal-it/1.0 (+https://github.com/factscribe-dev; "
              "contact: moc@example.org)")
# robots.txt 实测（2026-11-28）：Allow: / / Disallow: /mfr/ricerca/
# / Disallow: /ricerca/ ⇒ 这两条不碰。
ROBOTS_DISALLOWED = ("/ricerca/", "/mfr/ricerca/")

# ---- 礼貌参数 ----------------------------------------------------------
MIN_INTERVAL_S = 2.5          # 两次请求之间的最小间隔（官方建议 2.5–4s）
MAX_INTERVAL_EXTRA_S = 1.5    # 随机加长上限 ⇒ 实际间隔 2.5–4.0 秒
BACKOFF_START_S = 30.0        # 429/403/5xx 的退避起点（分钟级）
BACKOFF_MAX_S = 300.0         # 退避封顶（5 分钟）
DEFAULT_MAX_ATTEMPTS = 3      # 一发最多试 3 次（首次 ＋ 2 次退避重试）
TIMEOUT_S = 30.0

# 三态字面量（与 `adapters/status.py` 的常量同值；本模块**不**在模块级
# import 那一层，避免 `adapters` → `it_provision` → 本模块的循环）。
STATUS_IN_FORCE = "in_force"
STATUS_REPEALED = "repealed"
STATUS_UNKNOWN = "unknown"


class ItOfficialError(Exception):
    """官方通道失败基类（协议层/参数层/取件层）。"""


class ItOfficialUnavailable(ItOfficialError):
    """官方通道暂时不可达（网络错、连番拒绝、退避耗尽）。"""


class ItOfficialRobots(ItOfficialError):
    """请求路径被 robots.txt 禁止（本模块不碰）。"""


# ---------------------------------------------------------------------------
# 判定：官方合并版本 → status 三态
# ---------------------------------------------------------------------------

def _local_name(tag):
    """XML 标签的本地名（去掉命名空间前缀）。"""
    return str(tag).split("}")[-1]


def _collapse(text):
    """空白折叠（官方 XML 缩进很深，不折叠会数错注记）。"""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _decision(status, reason, evidence=None):
    return {"status": status, "reason": reason, "evidence": evidence or {}}


def _act_note_sites(root):
    """数「结构位上的 act 级废止注记」。

    判据位＝元素的**首段文字**（`el.text`）以废止注记开头，且该元素
    不是标题/元数据。逐元素只看首段文字 ⇒ O(n)，不做整棵子树文本拼接。

    返回命中处列表 `[(标签, 摘要), ...]`。
    """
    hits = []
    for el in root.iter():
        tag = _local_name(el.tag)
        if tag in _NOT_HEADINGS or tag not in _NOTE_TAGS:
            continue
        text = el.text or ""
        if not text:
            continue
        if _ACT_NOTE_RE.match(_collapse(text)):
            hits.append((tag, _collapse(text)[:120]))
    return hits


def judge_akn(raw):
    """官方合并版本（AKN 字节）→ 判定字典。

    返回 `{"status": "in_force"|"repealed"|"unknown", "reason": str,
    "evidence": {...}}`。

    fail-closed：不是 AKN、解析失败、不是 act 级整件、标记位置判不出
    ⇒ 一律 `unknown`（**不猜**）。
    """
    raw = bytes(raw or b"")
    evidence = {"act_repeal_notes": 0, "raw_marker_hits": 0,
                "paragraph_markers": {}, "samples": []}
    if b"<akomaNtoso" not in raw[:4000]:
        return _decision(
            STATUS_UNKNOWN,
            "不是 AKN XML（官方取件失败页/错误页——判不出，不许当成没标废止）",
            evidence)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        return _decision(STATUS_UNKNOWN, "AKN XML 解析失败：%s" % exc, evidence)
    if not any(_local_name(el.tag) == "act" for el in root.iter()):
        return _decision(
            STATUS_UNKNOWN,
            "不是 act 级整件（AKN 里没有 <act>）⇒ 判不出整部法的效力",
            evidence)

    text = _collapse(raw.decode("utf-8", "replace"))
    evidence["raw_marker_hits"] = len(_ACT_MARKER_RE.findall(text))
    evidence["paragraph_markers"] = {
        marker: text.count(marker) for marker in PARA_MARKERS}
    hits = _act_note_sites(root)
    evidence["act_repeal_notes"] = len(hits)
    evidence["samples"] = [sample for _, sample in hits[:3]]

    if hits:
        return _decision(
            STATUS_REPEALED,
            "官方合并版本带 act 级废止注记（%s）：%s"
            % (ACT_REPEAL_MARKER, hits[0][1]),
            evidence)
    if evidence["raw_marker_hits"]:
        return _decision(
            STATUS_UNKNOWN,
            "出现了 %s 但不在判据位置（结构位 0 处）⇒ 判不出"
            % ACT_REPEAL_MARKER,
            evidence)
    return _decision(
        STATUS_IN_FORCE,
        "官方合并版本无 act 级废止注记（段落级标记 %s 处，不算整部法废止）"
        % ("/".join("%s×%d" % (m, evidence["paragraph_markers"][m])
                    for m in PARA_MARKERS
                    if evidence["paragraph_markers"][m]) or "0"),
        evidence)


def compact_iso(value):
    """紧凑 `YYYYMMDD` → ISO `YYYY-MM-DD`（认不出返回空串）。"""
    s = str(value or "").strip()
    if len(s) == 8 and s.isdigit():
        return "%s-%s-%s" % (s[0:4], s[4:6], s[6:8])
    return ""


def status_source_for(decision, asof=None):
    """判定 ＋ 参考日 → `status_source` 取值（写进契约的判据出处）。

    形如 `it:normattiva_akn@<asof>`（现行有效）/
    `it:normattiva_akn_provvedimento_abrogato@<asof>`（官方标废止）/
    `it:normattiva_akn_unavailable`（官方件取不到）/
    `it:normattiva_akn_undecidable@<asof>`（取到了但判不出）。
    """
    status = str((decision or {}).get("status") or "").strip()
    asof = str(asof or "").strip()
    suffix = ("@" + asof) if asof else ""
    if status == STATUS_REPEALED:
        return "it:normattiva_akn_provvedimento_abrogato%s" % suffix
    if status == STATUS_IN_FORCE:
        return "it:normattiva_akn%s" % suffix
    reason = str((decision or {}).get("reason") or "")
    if "不在判据位置" in reason:
        return "it:normattiva_akn_ambiguous%s" % suffix
    return "it:normattiva_akn_undecidable%s" % suffix


def official_status(raw, asof=None):
    """官方合并版本 → 判定 ＋ `status_source`（一步到位）。"""
    decision = judge_akn(raw)
    decision["source"] = status_source_for(decision, asof)
    return decision


# ---------------------------------------------------------------------------
# robots.txt
# ---------------------------------------------------------------------------

def robots_allows(path):
    """路径是否允许请求（官方 robots.txt 实测：只禁那两条检索路径）。"""
    p = str(path or "")
    if not p.startswith("/"):
        p = "/" + p
    return not any(bad in p for bad in ROBOTS_DISALLOWED)


# ---------------------------------------------------------------------------
# 官方通道客户端
# ---------------------------------------------------------------------------

def _default_opener(url, headers, timeout):
    """默认传输：urllib 直 GET（返回 `(status, headers, body)`）。"""
    req = urllib.request.Request(url, headers=dict(headers or {}), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        body = b""
        try:
            body = exc.read()
        except Exception:      # pragma: no cover - 读不出错误体不算失败
            body = b""
        return exc.code, dict(exc.headers or {}), body


def _parse_set_cookie(headers):
    """从响应头里收 Cookie（`Set-Cookie` 可能是逗号串）。"""
    out = {}
    raw = ""
    for key, value in (headers or {}).items():
        if str(key).lower() == "set-cookie":
            raw = str(value)
            break
    for chunk in raw.split(","):
        piece = chunk.split(";")[0].strip()
        if "=" in piece:
            name, _, value = piece.partition("=")
            name = name.strip()
            if name:
                out[name] = value.strip()
    return out


class NormattivaClient:
    """国家官方法律数据库的合并版本通道（两步走取件 ＋ 判定）。

    * **串行**：进程内锁包住「等待 ＋ 调用」全程；
    * **礼貌**：请求间隔 ≥ `min_interval`（随机加长到 +1.5s）、
      429/403/5xx 分钟级指数退避、连续失败即停并记录；
    * **robots**：禁路径直接拒（连请求都不发）；
    * **fail-closed**：任何一层坏都抛错，绝不静默吞。
    """

    def __init__(self, base_url=BASE_URL, user_agent=USER_AGENT,
                 timeout=TIMEOUT_S, sleep_fn=time.sleep,
                 rand_fn=random.uniform, opener=None,
                 max_attempts=DEFAULT_MAX_ATTEMPTS, min_interval=MIN_INTERVAL_S):
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self.user_agent = user_agent or USER_AGENT
        self.timeout = timeout
        self._sleep = sleep_fn
        self._rand = rand_fn
        self._opener = opener or _default_opener
        self.max_attempts = max(1, int(max_attempts))
        self.min_interval = float(min_interval)
        self._lock = threading.Lock()
        self._requests = 0
        self._cookies = {}
        self.failures = []
        self.stopped = False

    # ---- 传输 ----

    def _sleep_interval(self):
        self._sleep(self._rand(self.min_interval,
                               self.min_interval + MAX_INTERVAL_EXTRA_S))

    def _cookie_header(self):
        if not self._cookies:
            return ""
        return "; ".join("%s=%s" % (k, v) for k, v in self._cookies.items())

    def _get(self, path, headers=None):
        """发一次 GET（带会话 Cookie ＋ 自报 UA）；robots 禁路径直接拒。"""
        if not robots_allows(path):
            raise ItOfficialRobots(
                "robots.txt 禁这条路径，本通道不碰：%s" % path)
        if self.stopped:
            raise ItOfficialUnavailable(
                "官方通道已因连续失败停手，不再请求站点")
        url = path if str(path).startswith("http") else self.base_url + path
        send = {"User-Agent": self.user_agent, "Accept": "*/*"}
        send.update(headers or {})
        cookie = self._cookie_header()
        if cookie:
            send["Cookie"] = cookie
        attempt = 0
        while True:
            attempt += 1
            if self._requests >= 1:
                self._sleep_interval()
            self._requests += 1
            status, hdrs, body = self._opener(url, send, self.timeout)
            self._cookies.update(_parse_set_cookie(hdrs))
            if status in (429, 403) or 500 <= int(status) < 600:
                self.failures.append({"url": url, "status": status,
                                      "attempt": attempt})
                if attempt >= self.max_attempts:
                    self.stopped = True
                    raise ItOfficialUnavailable(
                        "官方通道连番拒绝（HTTP %s，%d 次）⇒ 停手并记录"
                        % (status, attempt))
                self._sleep(self._backoff(attempt, hdrs))
                continue
            return int(status), dict(hdrs or {}), body

    def _backoff(self, attempt, headers=None):
        """分钟级指数退避：30s → 60s → 120s → 240s（封顶 300s）。"""
        delay = min(BACKOFF_MAX_S, BACKOFF_START_S * (2 ** (attempt - 1)))
        retry_after = 0.0
        for key, value in (headers or {}).items():
            if str(key).lower() == "retry-after":
                try:
                    retry_after = float(str(value).strip())
                except (TypeError, ValueError):
                    retry_after = 0.0
                break
        return max(delay, retry_after)

    # ---- 业务面 ----

    def eli_url(self, codice_redaz, data_gu, data_vigenza):
        """ELI 的 CONSOLIDATED 页地址（建立会话用）。"""
        gu = str(data_gu or "")
        return "%s/eli/id/%s/%s/%s/%s/CONSOLIDATED/%s" % (
            self.base_url, gu[0:4], gu[5:7], gu[8:10],
            urllib.parse.quote(str(codice_redaz or ""), safe=""),
            str(data_vigenza or ""))

    def fetch_akn(self, codice_redaz, data_gu, data_vigenza):
        """两步走取官方合并版本（AKN XML）→ `(akn_url, bytes)`。

        ① GET ELI 页建会话 → ② 解析参数一致的 `caricaAKN` 链接 →
        ③ 带同一会话 GET 该链接拿 AKN。
        """
        with self._lock:
            eli_url = self.eli_url(codice_redaz, data_gu, data_vigenza)
            web_headers = {
                "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                           "*/*;q=0.8"),
                "Accept-Language": "it-IT,it;q=0.9,en;q=0.7",
            }
            status, _hdrs, body = self._get(eli_url, headers=web_headers)
            if status != 200:
                raise ItOfficialError("ELI 页回 HTTP %s：%s" % (status, eli_url))
            page = body.decode("utf-8", "replace")
            links = [html.unescape(x) for x in
                     re.findall(r'href="(/do/atto/caricaAKN\?[^"]+)"', page)]
            wanted = None
            for link in sorted(set(links)):
                query = urllib.parse.parse_qs(
                    link.split("?", 1)[1] if "?" in link else "")
                if (query.get("dataGU", [""])[0] == str(data_gu).replace("-", "")
                        and query.get("codiceRedaz", [""])[0] == str(codice_redaz)
                        and query.get("dataVigenza", [""])[0] == str(data_vigenza)):
                    wanted = link
                    break
            if not wanted:
                raise ItOfficialError(
                    "ELI 页里没有参数一致的 caricaAKN 链接（dataGU=%s "
                    "codiceRedaz=%s dataVigenza=%s）；页面里共 %d 条 caricaAKN 链接"
                    % (data_gu, codice_redaz, data_vigenza, len(set(links))))
            akn_url = self.base_url + wanted
            status, _hdrs, akn = self._get(
                akn_url, headers={"Accept": "application/xml, text/xml, */*",
                                  "Accept-Language": "it-IT,it;q=0.9",
                                  "Referer": eli_url})
            if status != 200:
                raise ItOfficialError("caricaAKN 回 HTTP %s：%s" % (status, akn_url))
            if b"<akomaNtoso" not in akn[:4000]:
                raise ItOfficialError(
                    "caricaAKN 返回的不是 AKN/XML：%s :: %s"
                    % (akn_url, akn[:200].decode("utf-8", "replace")))
            return akn_url, akn

    def status_for(self, codice_redaz, data_gu, data_vigenza):
        """现取官方合并版本并判定 → 判定字典（带 `source` 与 `url`）。"""
        url, raw = self.fetch_akn(codice_redaz, data_gu, data_vigenza)
        decision = official_status(raw, compact_iso(data_vigenza))
        decision["url"] = url
        return decision

# ---------------------------------------------------------------------------
# 默认通道：装配 ＋ 缓存 ＋ 台账（让「用户不用注入也能走官方自证」）
# ---------------------------------------------------------------------------
#
# 三件事，各有各的理由：
#
# 1. **实发要显式授权**（`FACTSCRIBE_IT_OFFICIAL_LIVE=1` 才开）。闸与 CI 必须
#    保持离线可复现（既有 11 条子命令的 --help/stdout 是冻结快照），也不该在
#    没人要求时去打扰官方站。默认不开 ⇒ 默认路径**零网络**。
# 2. **缓存**：同一 asof 的判定不重复打站（键＝编纂号＋公布日＋生效日）。
#    缓存目录默认在**用户目录**（`~/.cache/factscribe/it-official/`）⇒ 仓内
#    语料、事实账、既有卡一个字节都不动。
# 3. **台账**（`ledger.jsonl`）：命中几次、实发几次、失败几次都留痕，
#    便于事后核对「这一轮到底打了官方站几次」。

ENV_LIVE = "FACTSCRIBE_IT_OFFICIAL_LIVE"
ENV_CACHE = "FACTSCRIBE_IT_OFFICIAL_CACHE"
DEFAULT_CACHE_DIR = os.path.join("~", ".cache", "factscribe", "it-official")
LEDGER_NAME = "ledger.jsonl"


def live_allowed():
    """是否允许真的去官方站取（默认否）。"""
    return str(os.environ.get(ENV_LIVE, "")).strip().lower() in (
        "1", "true", "yes", "on")


def cache_key(codice_redaz, data_gu, data_vigenza):
    """缓存键＝编纂号＋公布日＋生效日（同一 asof ⇒ 同一把钥匙）。"""
    return "%s_%s_%s" % (str(codice_redaz or "").strip(),
                         str(data_gu or "").strip(),
                         str(data_vigenza or "").strip())


class OfficialStatusCache:
    """官方判定的磁盘缓存 ＋ 留痕台账（只读派生，不进仓）。

    * 缓存条目：`<key>.json`——判定 ＋ AKN 字节（base64）＋ 哈希 ＋ 取件时刻；
      读缓存时**重新判定**（判据升级后旧缓存自动跟着变，不必重打官方站）；
    * 台账：`ledger.jsonl`——一行一事件（`hit`/`miss`/`send`/`send_ok`/
      `send_failed`），计数在内存里也留一份。
    """

    def __init__(self, directory=None):
        base = directory or os.environ.get(ENV_CACHE) or DEFAULT_CACHE_DIR
        self.directory = os.path.abspath(os.path.expanduser(str(base)))
        self.counters = {"hits": 0, "misses": 0, "writes": 0,
                         "ledger_errors": 0}

    def path_for(self, key):
        return os.path.join(self.directory, str(key) + ".json")

    @property
    def ledger_path(self):
        return os.path.join(self.directory, LEDGER_NAME)

    def get(self, key):
        """取缓存条目（没有 ⇒ None）。"""
        try:
            with open(self.path_for(key), encoding="utf-8") as fh:
                record = json.load(fh)
        except (OSError, ValueError):
            self.counters["misses"] += 1
            return None
        self.counters["hits"] += 1
        return record

    def put(self, key, record):
        """写缓存条目。"""
        os.makedirs(self.directory, exist_ok=True)
        with open(self.path_for(key), "w", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, sort_keys=True)
        self.counters["writes"] += 1

    def record(self, event, **fields):
        """写台账（留痕）。写不进去只计数，不打断判定。"""
        row = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "event": str(event)}
        row.update(fields)
        try:
            os.makedirs(self.directory, exist_ok=True)
            with open(self.ledger_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False,
                                    sort_keys=True) + "\n")
        except OSError:
            self.counters["ledger_errors"] += 1


def _unavailable(reason):
    """官方判定不可得（取不到/判不出）→ unknown 判定字典。"""
    decision = _decision(STATUS_UNKNOWN, str(reason),
                         {"act_repeal_notes": 0, "raw_marker_hits": 0,
                          "paragraph_markers": {}, "samples": []})
    decision["source"] = "it:normattiva_akn_unavailable"
    decision["origin"] = "none"
    return decision


def _decision_from_record(record):
    """缓存条目 → 判定（用存下来的 AKN 字节**重新判定**）。"""
    raw = b""
    try:
        raw = base64.b64decode(record.get("akn_bytes_b64") or "")
    except Exception:      # noqa: BLE001 —— 坏缓存不该打断判定
        raw = b""
    if raw:
        decision = official_status(raw, compact_iso(record.get("data_vigenza")))
    else:
        decision = _decision(str(record.get("status") or STATUS_UNKNOWN),
                             str(record.get("reason") or "缓存条目没有正文"),
                             record.get("evidence") or {})
        decision["source"] = status_source_for(
            decision, compact_iso(record.get("data_vigenza")))
    decision["origin"] = "cache"
    decision["akn_sha256"] = record.get("akn_sha256") or ""
    return decision


class OfficialStatusResolver:
    """默认官方通道解析器：缓存 → 实发（礼貌）→ 判定。

    * `live=False`（默认）：不打官方站，也不落盘 ⇒ 零副作用、可复现；
    * `live=True`：先查缓存（命中不发请求），没有才实发（间隔 ≥2 秒、
      429/403/5xx 分钟级退避、自报 UA、robots 禁路径不碰）；
    * 实发成功即写缓存 ＋ 台账（命中几次、实发几次都有数）。
    """

    def __init__(self, cache=None, client=None, live=None):
        self.cache = cache if cache is not None else OfficialStatusCache()
        self.client = client if client is not None else NormattivaClient()
        self.live = live_allowed() if live is None else bool(live)
        self.counters = {"hits": 0, "misses": 0, "sends": 0, "failures": 0}

    def status_for(self, codice_redaz, data_gu, data_vigenza):
        """某法件在某生效日的官方判定 → 判定字典。"""
        key = cache_key(codice_redaz, data_gu, data_vigenza)
        if not self.live:
            return _unavailable(
                "官方通道未授权实发（设 %s=1 开启；本轮不发任何请求）" % ENV_LIVE)
        record = self.cache.get(key)
        if record:
            self.counters["hits"] += 1
            self.cache.record("hit", key=key, status=record.get("status"))
            return _decision_from_record(record)
        self.counters["misses"] += 1
        self.cache.record("miss", key=key)
        try:
            url = self.client.eli_url(codice_redaz, data_gu, data_vigenza)
        except Exception:      # noqa: BLE001 —— URL 拼不出来也不该崩
            url = ""
        self.cache.record("send", key=key, url=url)
        try:
            url, raw = self.client.fetch_akn(codice_redaz, data_gu,
                                             data_vigenza)
        except Exception as exc:      # noqa: BLE001 —— 任何失败都落 unknown
            self.counters["failures"] += 1
            self.cache.record("send_failed", key=key, note=str(exc)[:200])
            return _unavailable("官方通道不可达：%s" % str(exc)[:160])
        self.counters["sends"] += 1
        digest = hashlib.sha256(raw).hexdigest()
        self.cache.record("send_ok", key=key, bytes=len(raw),
                          sha16=digest[:16])
        decision = official_status(raw, compact_iso(data_vigenza))
        decision["origin"] = "live"
        decision["akn_sha256"] = digest
        self.cache.put(key, {
            "key": key,
            "codice_redaz": str(codice_redaz or ""),
            "data_gu": str(data_gu or ""),
            "data_vigenza": str(data_vigenza or ""),
            "status": decision.get("status"),
            "reason": decision.get("reason"),
            "evidence": decision.get("evidence"),
            "akn_sha256": digest,
            "akn_bytes_b64": base64.b64encode(raw).decode("ascii"),
            "fetched_at": datetime.now(timezone.utc).isoformat(
                timespec="seconds"),
            "url": url,
        })
        return decision


_DEFAULT_RESOLVER = None


def default_resolver():
    """包内默认解析器（惰性单例）——调用方**不用**自己注入。"""
    global _DEFAULT_RESOLVER
    if _DEFAULT_RESOLVER is None:
        _DEFAULT_RESOLVER = OfficialStatusResolver()
    return _DEFAULT_RESOLVER


def set_default_resolver(resolver):
    """换掉默认解析器（测试用；生产不调用）。"""
    global _DEFAULT_RESOLVER
    _DEFAULT_RESOLVER = resolver
    return resolver


def reset_default_resolver():
    """恢复默认解析器（测试收尾用）。"""
    global _DEFAULT_RESOLVER
    _DEFAULT_RESOLVER = None


def status_at_reference(decision, artifact_asof, reference_date):
    """把「A 日那版合并版本的判定」推到参考日 R（废止是单调的，只往一个方向推）。

    * 整件说**在效**（A 日）⇒ R ≤ A 时 R 日也在效（法件在 A 日还在效 ⇒ 在此
      之前没被废止；废止后不会复活）；
    * 整件说**已废止**（A 日）⇒ R ≥ A 时 R 日已废止；R < A 时**废止日未知**
      ⇒ 判不出（unknown），**不猜**。

    返回 (status, reason)。
    """
    asof = str(artifact_asof or "").strip()
    ref = str(reference_date or "").strip()
    status = str((decision or {}).get("status") or "").strip()
    if not ref or not asof or ref == asof:
        return status, "判定直接适用（参考日＝该版生效日 %s）" % (asof or "—")
    if ref < asof:
        if status == STATUS_IN_FORCE:
            return (STATUS_IN_FORCE,
                    "该版（%s）说在效 ⇒ 参考日 %s 也在效（废止单调）"
                    % (asof, ref))
        if status == STATUS_REPEALED:
            return (STATUS_UNKNOWN,
                    "该版（%s）说已废止，但参考日 %s 更早 ⇒ 废止日未知，判不出"
                    % (asof, ref))
        return (STATUS_UNKNOWN, "该版（%s）判不出，参考日 %s 判不出"
                % (asof, ref))
    # ref > asof：这版答不了参考日
    return (STATUS_UNKNOWN,
            "该版（%s）答不了参考日 %s ⇒ 要按参考日重新取官方合并版本"
            % (asof, ref))


def resolve_status(local_akn=None, local_asof="", reference_date="",
                   codice_redaz="", data_gu="", data_vigenza="", resolver=None):
    """官方判定主链：本地钉住的官方整件 → 官方通道（缓存→实发）→ unknown。

    返回判定字典（`status`/`source`/`reason`/`evidence`/`origin`）。
    降级只落 unknown，**绝不**退回「按抓件日推」的弱口径。
    """
    asof = str(local_asof or "").strip()
    ref = str(reference_date or "").strip()
    channel = resolver if resolver is not None else default_resolver()
    if local_akn:
        judgment = official_status(local_akn, asof)
        if not ref or ref == asof:
            judgment["origin"] = "local"
            return judgment
        status, reason = status_at_reference(judgment, asof, ref)
        if status in (STATUS_IN_FORCE, STATUS_REPEALED):
            out = _decision(status, reason, judgment.get("evidence"))
            out["origin"] = "local"
            out["source"] = status_source_for(out, ref)
            return out
        # 本地这版答不了参考日 ⇒ 走官方通道（查参考日生效的那一版）
    compact = (ref or str(data_vigenza or "")).replace("-", "").strip()
    if not compact:
        return _unavailable("没有可用的取件日期（参考日与取件参数皆空）")
    try:
        decision = channel.status_for(codice_redaz, data_gu, compact)
    except Exception as exc:      # noqa: BLE001 —— 任何失败都落 unknown
        return _unavailable("官方通道不可达：%s" % str(exc)[:160])
    if not isinstance(decision, dict):
        return _unavailable("官方通道没有给出判定")
    status = str(decision.get("status") or "").strip()
    if status not in (STATUS_IN_FORCE, STATUS_REPEALED, STATUS_UNKNOWN):
        return _unavailable("官方通道没有给出可用的判定")
    out = dict(decision)
    if status == STATUS_UNKNOWN and local_akn and ref and ref != asof:
        # 本地这版答不了参考日、官方通道也没答 ⇒ 版本差（不是"没标废止"）
        out["source"] = "it:normattiva_akn_version_gap@%s" % ref
    out.setdefault("source", status_source_for(out, ref))
    return out

