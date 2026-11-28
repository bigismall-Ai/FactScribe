# -*- coding: utf-8 -*-
"""意大利法条卡 → 统一契约字段（读侧派生，不改卡）。

映射依据：`integrations/factscribe-legal/docs/legal-card-contract-mapping.md` §5（意大利法条）
  · `ACT_URN` ＋ `ARTICLE_EID` → `local_id`：**直映**，复合形式，原样保留
    （草案 §2.3 的示例 `urn:...;241/art_1`）；
  · 形状 → `kind=provision`、`jurisdiction=it`：**转换**。

第 3 步的时点字段（status / asof / effective_from / effective_to / status_source）
--------------------------------------------------------------------------
**意大利官方件没有生效区间**——这是已知缺口，不是没查：

  * 官方件实读 `corpus/it/run-20261116-it-1990n241/official/act.akn.xml`：
    AKN 头部是 `<act name="monovigente">`（monovigente＝单一生效版本），
    全文 `datatype="xsd:date"` 只有两处，**没有任何 vigenza／生效区间属性**
    （时点表 §2.4）；
  * 全文里 `ABROGATO` 只出现在条文正文里（「PERIODO ABROGATO DAL …」
    这种条款级批注），**不是件级效力标志**；`Entrata in vigore della legge:
    2-9-1990` 是正文里的一句生效条款，**不是结构化字段**，不拿它当效力判定；
  * 卡上 `VERSION_DATE`（`2026-04-21`）是**文本日期戳**（合并文本自身最后
    更新日，同 `factscribe_legal/it_verify.py:178-179` 的口径），**不是**生效日；
  * `FETCH_VIGENZA`（`20261116`）与 `REFERENCE_DATE`（`2026-11-16`）是
    **取件参数**（`dataVigenza`），语义＝「参考日当天生效的版本」
    （`corpus/README.md:40-42`）。

0  ⇒ **status 走官方自证**（本次改造落定，不再是取件口径的弱口径）：
    判据＝**国家官方法律数据库的合并版本**里有没有 **act 级**废止标记
    （`PROVVEDIMENTO ABROGATO`＝整部法件被废止）⇒ `repealed`；
    段落级标记（`ARTICOLO ABROGATO` / `COMMA ABROGATO` /
    `LETTERA ABROGATA` / `PERIODO ABROGATO`）**不算**整部法废止
    —— 实测现行有效的 190/2012 合并版本里就有 10 处 `COMMA ABROGATO`；
    判定通道与取件纪律见 `factscribe_legal/it_official.py`（ELI 两步走取
    AKN；时间与历史版本查询只走 AKN 通道）。
  ⇒ **官方取不到 / 判不出 ⇒ `unknown`**（**不猜**；`unknown` ≠ 在效），
    `status_source` 分开标出「官方通道取不到」「官方件哈希不符」
    「参考日与官方件那版不一致」，便于反查为什么没判出来。
  ⇒ `effective_from` / `effective_to` 一律「—」（官方层没有生效区间，
    **不许拿 status 反推日期**，时点表 §3.4）。
  ⇒ `asof` ＝ `FETCH_VIGENZA`（紧凑 YYYYMMDD ⇒ `2026-11-16`），
    没有则退回 `REFERENCE_DATE`，再没有填「—」。

第 4 步的五元组后三位（span / face / how）
----------------------------------------
**取值不另立一套定义**：直接用 `factscribe_legal/receipts.py` 的共用生产逻辑
与 `factscribe_legal/lines.py` 的七线适配点（卡粒度的投影口径见
`adapters/card_receipts.py`）。本形状的口径：

  * **官方正文**＝条文**切片件**的纯文本——取件口径**直接复用**
    `factscribe_legal/lines.py:406-435` 的 `_it_receipts`：run 的
    `index.json` 的 `articles[ARTICLE_EID].article_file` →
    `it_verify._plain_text`；
  * **卡所钉正文**＝卡内嵌的官方正文段（取件端点截到 600 字，
    `tools/fetch_corpus.py:1215`；截断记号「…」在定位前剥掉，见
    `adapters/card_receipts.py` 的 `strip_truncation`）；
  * **how**＝逐字（`contains`）——本线是**核验方式常量**的一条
    （`factscribe_legal/lines.py:406-435` 硬编码 `contains`）。

切片件取不到 ⇒ 退回卡内嵌正文（同 `lines.py` 的兜底顺序）；两处都没有 ⇒
span / face「—」（**我们还没接**：仓外批量件没取到）。
"""
import hashlib
import os
import re

from ..it_official import resolve_status, status_source_for
from ..it_verify import _plain_text as _it_plain_text
from .base import (FIELD_ASOF, FIELD_CANONICAL_ID, FIELD_DECIDED_ON,
                   FIELD_EFFECTIVE_FROM, FIELD_EFFECTIVE_TO, FIELD_FACE,
                   FIELD_HOW, FIELD_JURISDICTION, FIELD_KIND, FIELD_LOCAL_ID,
                   FIELD_SPAN, FIELD_STATUS, FIELD_STATUS_SOURCE,
                   JURISDICTION_IT, KIND_PROVISION, ContractFieldMissing,
                   card_stem, load_json, read_card_fields)
from .card_receipts import embedded_text, project, run_index, slice_text
from .status import (STATUS_IN_FORCE, STATUS_REPEALED, STATUS_UNKNOWN,
                      iso_date)


def _span_face_how(source, fields, index=None):
    """意大利法条：卡级五元组后三位（span / face / how）→ 三元组。

    口径逐条写在模块 docstring 的「第 4 步的五元组后三位」一节里。
    """
    meta = (run_index(source, index).get("articles") or {}).get(
        (fields.get("ARTICLE_EID") or "").strip()) or {}
    text = slice_text(source, meta, _slice_reader)
    value = embedded_text(source)
    if not text:
        # 切片件取不到 ⇒ 退回卡内嵌正文（同 lines.py 的兜底顺序）
        text = value
    return project(value, text, how="contains")


def _slice_reader(raw):
    """切片件的纯文本（`factscribe_legal/it_verify.py` 的 `_plain_text`；
    `factscribe_legal/lines.py:406-435` 同一套解码方式）。"""
    return _it_plain_text(raw.decode("utf-8", "replace"))


SHAPE = "it_provision"
KIND = KIND_PROVISION
JURISDICTION = JURISDICTION_IT
CARD_SUFFIX = ".it.card.txt"


def load_index(path):
    """读意大利 run 的 `index.json` → dict。"""
    return load_json(path)


def adapt(source, index=None, reference_date=None, official_resolver=None):
    """source：意大利法条证据卡路径；index：run 的 index.json（可空）。

    reference_date：参考日（可空）——判 status 认的是**官方合并版本**，
    版本日期以卡上 `FETCH_VIGENZA`（取件时用的 dataVigenza）为准。

    official_resolver：注入的官方通道（可空）——可调用对象，或带
    `status_for(codice_redaz, data_gu, data_vigenza)` 的对象
    （如 `factscribe_legal.it_official.NormattivaClient`）。给了它就
    **现取**该参考日生效的合并版本再判定；没给就用本地那份官方整件
    （卡上 `SOURCE_FILE` 钉的、事实账钉过哈希的那份合并版本）。
    """
    fields = read_card_fields(source)
    act_urn = fields.get("ACT_URN", "").strip()
    eid = fields.get("ARTICLE_EID", "").strip()
    if not act_urn and index:
        act_urn = str(index.get("act_urn") or "").strip()
    if not eid:
        eid = card_stem(source, CARD_SUFFIX)
    if not act_urn or not eid:
        raise ContractFieldMissing(SHAPE, FIELD_LOCAL_ID,
                                   "卡上没有 ACT_URN/ARTICLE_EID 行")

    fetch_vig = (fields.get("FETCH_VIGENZA") or "").strip()
    ref_date = (fields.get("REFERENCE_DATE") or "").strip()
    asof = iso_date(fetch_vig) or iso_date(ref_date)
    artifact_date = iso_date(fetch_vig)

    status, status_source = _resolve_status(
        source, fields, index, asof, artifact_date, reference_date,
        official_resolver)

    span, face, how = _span_face_how(source, fields, index)

    return {FIELD_KIND: KIND,
            FIELD_JURISDICTION: JURISDICTION,
            FIELD_LOCAL_ID: "%s/%s" % (act_urn, eid),
            FIELD_CANONICAL_ID: "—",      # v0 统一填「—」（映射表 §1）
            FIELD_EFFECTIVE_FROM: "—",    # 官方件无生效区间（时点表 §2.4）
            FIELD_EFFECTIVE_TO: "—",
            FIELD_STATUS: status,
            FIELD_ASOF: asof or "—",
            FIELD_DECIDED_ON: "—",        # 仅 kind=case 有效
            FIELD_STATUS_SOURCE: status_source,
            FIELD_SPAN: span,
            FIELD_FACE: face,
            FIELD_HOW: how}

# ---------------------------------------------------------------------------
# status：官方自证（国家官方法律数据库的合并版本）
# ---------------------------------------------------------------------------

def _resolve_status(source, fields, index, asof, artifact_date,
                    reference_date, official_resolver=None):
    """意大利法条的 status → (status, status_source)。

    取件顺序（先现取、后本地件）：
      1. **现取的官方通道**（`official_resolver` 注入）：拿到该参考日生效的
         合并版本再判定；
      2. **本地官方整件**（卡上 `SOURCE_FILE` 钉的那份
         `official/act.akn.xml`）：事实账钉过哈希的那份合并版本，
         判定口径与现取一致；
      3. 都没有 ⇒ `unknown`——**不退回取件口径的弱口径 in_force**。

    三种 unknown 各有各的 `status_source`（判据出处要能反查为什么没判出来）：
      * 官方通道取不到 ⇒ `it:normattiva_akn_unavailable`；
      * 官方件哈希与卡上声明不符 ⇒ `it:normattiva_akn_hash_mismatch`；
      * 参考日与官方件钉住的那版不一致 ⇒
        `it:normattiva_akn_version_gap@<参考日>`（版本差 ⇒ unknown，
        同 `adapters/status.py` 里 `version_gap ⇒ unknown` 的压平口径）。
    """
    index = index if isinstance(index, dict) else {}

    codice = (fields.get("CODICE_REDAZIONALE") or "").strip() \
        or str(index.get("codice_redazionale") or "").strip()
    data_gu = (fields.get("DATA_GU") or "").strip() \
        or str(index.get("data_gu") or "").strip() \
        or _data_gu_from_eli(fields.get("ACT_ELI") or "")
    data_vig = (fields.get("FETCH_VIGENZA") or "").strip() \
        or str(index.get("fetch_vigenza") or "").strip()

    if official_resolver is not None:
        # 显式注入的官方通道：**优先**用它，问的是「参考日生效的那一版」
        # （时间/历史版本查询只走 AKN 通道）。
        compact = (str(reference_date or "").strip() or data_vig).replace("-", "")
        if not compact:
            return STATUS_UNKNOWN, "it:normattiva_akn_unavailable"
        try:
            decision = _call_official(official_resolver, codice, data_gu,
                                       compact)
        except Exception:
            # 官方通道不可达 ⇒ unknown（不猜，也不落 in_force）
            return STATUS_UNKNOWN, "it:normattiva_akn_unavailable"
        if not isinstance(decision, dict):
            return STATUS_UNKNOWN, "it:normattiva_akn_unavailable"
        status = str(decision.get("status") or "").strip()
        if status not in (STATUS_IN_FORCE, STATUS_REPEALED, STATUS_UNKNOWN):
            return STATUS_UNKNOWN, "it:normattiva_akn_unavailable"
        source = str(decision.get("source") or "").strip() \
            or status_source_for(decision, asof)
        return status, source

    # 本地钉住的那份官方整件（卡上 SOURCE_FILE 指的那份合并版本）
    local = b""
    rel = (fields.get("SOURCE_FILE") or "").strip()
    if rel:
        path = os.path.join(os.path.dirname(os.path.abspath(str(source))), rel)
        if os.path.exists(path):
            with open(path, "rb") as fh:
                local = fh.read()
            declared = (fields.get("OFFICIAL_XML_SHA256") or "").strip().lower()
            if declared:
                actual = hashlib.sha256(local).hexdigest()
                if actual != declared:
                    # 官方件被人动过 ⇒ 不用它判效力（哈希对不上）
                    return STATUS_UNKNOWN, "it:normattiva_akn_hash_mismatch"
    elif not data_vig:
        # 既没有官方件、也没有取件日期 ⇒ 判不出
        return STATUS_UNKNOWN, "it:normattiva_akn_unavailable"

    # 默认链路：本地件能答就本地答（零网络）；答不了按参考日去官方通道
    # （缓存优先；实发要 `FACTSCRIBE_IT_OFFICIAL_LIVE=1` 授权）。
    decision = resolve_status(
        local_akn=local or None, local_asof=artifact_date,
        reference_date=reference_date, codice_redaz=codice,
        data_gu=data_gu, data_vigenza=data_vig)
    status = str(decision.get("status") or STATUS_UNKNOWN).strip()
    source = str(decision.get("source") or "").strip() \
        or status_source_for(decision, asof)
    return status, source


def _call_official(resolver, codice_redaz, data_gu, data_vigenza):
    """调注入的官方通道 → 判定字典。

    接受两种形态：可调用对象 `resolver(codice, data_gu, data_vigenza)`，
    或带 `status_for(...)` 的对象（如 `it_official.NormattivaClient`）。
    """
    fn = getattr(resolver, "status_for", None)
    if callable(fn):
        return fn(codice_redaz, data_gu, data_vigenza)
    if callable(resolver):
        return resolver(codice_redaz, data_gu, data_vigenza)
    raise TypeError("official_resolver 既不是可调用对象，也没有 status_for")


def _data_gu_from_eli(eli):
    """从卡上 `ACT_ELI` 取《官方公报》日期（`eli/id/1990/08/18/…` ⇒
    `1990-08-18`）——取件参数之一，取不到返回空串。"""
    m = re.search(r"(?:^|/)eli/id/(\d{4})/(\d{2})/(\d{2})/", str(eli or ""))
    if m:
        return "%s-%s-%s" % m.groups()
    return ""

