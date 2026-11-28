# -*- coding: utf-8 -*-
"""统一法律卡片契约的**公共层 adapter**（第 1、2、3 步）。

是什么
------
一个**加在前面的只读派生层**：输入＝现有卡片＋index（或 catalog/manifest），
输出＝统一契约字段字典。各国原有卡片一个字段都不删，现有卡片继续是事实账
钉哈希的对象（`factscribe_legal/verify.py:157-160` 等处依赖这一点）；
⇒ 若日后重排语料，**卡被改后重钉一次**即可（哈希能重算），不是「不可行」——
口径见 `integrations/factscribe-legal/docs/legal-card-contract-draft.md` §1.2。

六个形状各一个 adapter（草案 §1.3「第一步」；形状清单见映射表 §2-§8）：

    形状              kind         jurisdiction  local_id 来源
    ----------------  -----------  ------------  -----------------------------
    fr_provision      provision    fr            NUM
    cn_provision      provision    cn            BBBS
    es_provision      provision    es            ACT_ID/BLOCK_ID
    it_provision      provision    it            ACT_URN/ARTICLE_EID
    it_case           case         it            ECLI
    fr_case           case         fr            CASE_ID
    it_agreement      agreement    it            code（CNEL 簇码）

第 1、2 步落的三个直映字段：`kind` / `jurisdiction` / `local_id`
——它们在六种形状里**全是直映**，零转换、零歧义（映射表 §2-§8）。

第 3 步（**已落**）落的时点字段：`status`（三态）、`asof`、
`status_source`、`effective_from` / `effective_to`、`decided_on`，
外加 `canonical_id`（v0 统一填「—」）。
**字段名与三态的枚举名逐字照抄契约草案 §2.2**
（`in_force` / `repealed` / `unknown`；三态之外填「—」）。

第 4 步（**已落**）落**收据五元组的后三位**：`span` / `face` / `how`。
**不另立一套定义**——直接用仓里已有的共用生产逻辑
`factscribe_legal/receipts.py` 与 `factscribe_legal/lines.py` 的七线适配点，
取不到统一填「—」（与收据五元组同一个缺省标记）。
卡粒度的投影口径见 `adapters/card_receipts.py`。

读路径（有视图 / 没视图都吃）
---------------------------
`adapt()` 同时兼容两种情况：
  * **有公共层视图**（`view=` 给了，或用 `load_view()` 读出来的字典）：
    直接取视图里的字段；
  * **只有旧卡**：现场从旧卡推导。
⇒ 公共层坏了删掉重算即可，不污染数据（草案 §2.1）。

判据归属（**不可改**）
----------------------
统一层只定**三态的名字、缺省与字段名**；**判据全部在各国 adapter**
（草案 §1.3「第三步」）。已定口径（2026-11-28 用户拍板）：

1. **中国 `SXX` 的 status 判定**：`3` ⇒ `in_force`；`1`（已废止）⇒ `repealed`；
   `4`（尚未生效）⇒ `unknown`；`2`（已修改）⇒ `unknown`
   （「已修改」不足以证明今天还在适用）。枚举含义见
   `factscribe_legal/cn_verify.py:91-93`，现行闸 `sxx != 3` 判红
   （`factscribe_legal/cn_verify.py:89-93`）**保持不动**。
   ⚠️ 关键区分：`factscribe_legal/cn_corpus.py:56-63` 的 `_prefer`（`3>2>4>1`）
   管的是「同题多条挑哪条当代表」，**排序保持不动**；status 只管有效无效，
   两者不冲突。
   **中国 `asof`（时点锚点）已定**：取全库目录 `corpus/cn/catalog.jsonl.gz` 里该卡
   `local_id`（=`BBBS`）对应条目的 `fetched_at` 的**日期部分**（UTC 截断；
   实读 `2026-11-16T04:58:11Z` ⇒ `2026-11-16`）。理由：`sxx` 是官方全库快照那一刻的
   状态标志，锚点就是快照日；**不是跨卡推断**——经的是卡片自带的 `local_id`（BBBS）
   这把键，直连它自己的目录条目。目录缺该 BBBS 或目录不可得 ⇒ 填「—」。
   落地在 `cn_provision.py`。
2. **西班牙 status**：**不用 `estado_consolidacion`**（三个法全是 `"Finalizado"`
   而它们今天都现行有效，拿它判必错）。改按**官方整件 `official/act.xml` 的三个效力标志**
   判定——`estatus_derogacion`（已废止）／`estatus_anulacion`（已撤销）／
   `vigencia_agotada`（效力已耗尽）：任一为 `S` ⇒ `repealed`；全 `N` 且
   `fecha_vigencia <= 参考日` ⇒ `in_force`；全 `N` 且 `fecha_vigencia > 参考日` ⇒ `unknown`；
   判不出落 `unknown`。⚠️ 这三个标志**在官方整件里、但没进 `index.json`**（采集器未抽）。
   ⚠️ 两个日期别混用（`factscribe_legal/es_verify.py:189-196`）：
   `fetch_reference_date`（取件参考日）可比，`version_date`（合并文本自身最后更新日）
   不是「这一版何时生效」。落地在 `es_provision.py`。
3. **法国 status**：**复用闸里的判定，不另写一套**
   （`factscribe_legal/provisions.py:100-115` 的 `in_force_at` /
   `scheduled_at` / `repealed_at`）。落地在 `fr_provision.py`。
4. **意大利法条 status**：走**国家官方法律数据库的合并版本**自证——
   判据**只认 act 级** `PROVVEDIMENTO ABROGATO`（整部法件被废止）⇒ `repealed`；
   段落级标记（`ARTICOLO`／`COMMA`／`LETTERA`／`PERIODO ABROGATO`）**不算**
   整部法废止（实测现行有效的 190/2012 合并版本里就有 10 处 `COMMA ABROGATO`）；
   官方取不到或判不出 ⇒ `unknown`（**不猜**，`unknown` ≠ 在效）。
   官方 AKN 仍无生效区间 ⇒ `effective_from`/`effective_to` 保持「—」。
   判定与取件纪律在 `factscribe_legal/it_official.py`，落地在 `it_provision.py`；
   意大利闸也用它（官方说废止 ⇒ 新黄牌 `IT_STATUS_REPEALED`）。
5. **判例线（法国／意大利）不产 status** ⇒ 填「—」（判例没有「效力」这个
   时间维度，判决作出即固定；仓内也没有可判「是否仍可被引用」的字段）。
   判决日归 `decided_on`。落地在 `it_case.py` / `fr_case.py`。
6. **集体协议**：到期日 ≠ 失效日 ⇒ 过期落 `unknown`，**不落 `repealed`**。
   落地在 `it_agreement.py`。
7. **五元组**（`span`/`face`/`how`）：**直接与收据五元组对齐**——
   引用仓里已有的共用生产逻辑 `factscribe_legal/receipts.py`（`build_receipt`，
   缺省标记统一为「—」）与 `factscribe_legal/lines.py`（七条线各自的适配点，
   产出同构的五元组），取不到填「—」，**不另立一套定义**。**已落（第 4 步）**：
   事实级收据是**按事实**产出、统一契约是**按卡**产出，卡粒度的投影口径见
   `adapters/card_receipts.py`；各形状的「材料在哪」判据在各国 adapter 的
   `_span_face_how`。
8. **第 3 步落的字段名（已定；以三份文档为准）**：
   - `status` 三态枚举名**固定为** `in_force` / `repealed` / `unknown`——**不写 `not_in_force`**；
     「不在效」按情形落 `repealed`（已废止）或 `unknown`（尚未生效／判不出）；
   - `asof`＝时点版本基准日，ISO 日期（`YYYY-MM-DD`），取不到填「—」；
   - `status_source`＝status 的判据出处，形如 `国家:机制`（`cn:sxx`、`fr:date_range`…），取不到填「—」；
   - 缺省一律用共用件层的缺省标记「—」（`factscribe_legal/receipts.py:34` 的 `MISSING`）。
   字段清单见 `integrations/factscribe-legal/docs/legal-card-contract-draft.md` §2.2 与
   `integrations/factscribe-legal/docs/legal-card-contract-mapping.md` §2。
"""
from . import (base, cn_provision, es_provision, fr_case,
               fr_provision, it_agreement, it_case, it_provision, status)
from .base import (CARD_CONTRACT_VERSION, FIELDS, FIELD_ASOF,
                   FIELD_CANONICAL_ID, FIELD_DECIDED_ON, FIELD_EFFECTIVE_FROM,
                   FIELD_EFFECTIVE_TO, FIELD_FACE, FIELD_HOW,
                   FIELD_JURISDICTION, FIELD_KIND, FIELD_LOCAL_ID, FIELD_SPAN,
                   FIELD_STATUS, FIELD_STATUS_SOURCE, JURISDICTIONS, KINDS,
                   KIND_AGREEMENT, KIND_CASE, KIND_PROVISION, MISSING,
                   ContractFieldMissing, load_view, read_card_fields,
                   view_key, view_record)
from .status import (STATUS_IN_FORCE, STATUS_NA, STATUS_REPEALED,  # noqa: F401
                     STATUS_UNKNOWN, STATUSES, from_timeliness_state, iso_date,
                     iso_date_dmy)

__all__ = [
    "CARD_CONTRACT_VERSION", "MISSING", "FIELDS",
    "FIELD_KIND", "FIELD_JURISDICTION", "FIELD_LOCAL_ID", "FIELD_CANONICAL_ID",
    "FIELD_EFFECTIVE_FROM", "FIELD_EFFECTIVE_TO", "FIELD_STATUS", "FIELD_ASOF",
    "FIELD_DECIDED_ON", "FIELD_STATUS_SOURCE",
    "FIELD_SPAN", "FIELD_FACE", "FIELD_HOW",
    "KIND_PROVISION", "KIND_CASE", "KIND_AGREEMENT", "KINDS",
    "JURISDICTIONS", "ContractFieldMissing",
    "STATUS_IN_FORCE", "STATUS_REPEALED", "STATUS_UNKNOWN", "STATUSES",
    "STATUS_NA",
    "ADAPTERS", "SHAPES", "adapt", "adapt_shape", "load_view", "view_key",
    "view_record",
]

# 形状 → adapter 模块（每法域/类型一个）
ADAPTERS = {
    fr_provision.SHAPE: fr_provision,
    cn_provision.SHAPE: cn_provision,
    es_provision.SHAPE: es_provision,
    it_provision.SHAPE: it_provision,
    it_case.SHAPE: it_case,
    fr_case.SHAPE: fr_case,
    it_agreement.SHAPE: it_agreement,
}

SHAPES = tuple(sorted(ADAPTERS))


def adapt(shape, source, index=None, view=None, corpus_root=None,
          reference_date=None):
    """统一读路径：视图里有就取视图里的，没有就现场从旧卡推导。

    * shape：形状 id（见 `ADAPTERS` 的键）；
    * source：证据卡路径（`it_agreement` 形状则是清单行 dict）；
    * index：同形状的 index / catalog / clusters（可空）；
    * view：公共层视图 {键: 记录}（可空，用 `load_view()` 读出来）；
    * corpus_root：视图键的相对根（可空）；
    * reference_date：参考日（可空）——**status 判定的输入**
      （时点表 §3.1；各形状没传时用自己卡上的基准日兜底）。

    返回的字典是契约草案 §2.2 的字段集合（本轮：第 1、2 步的三个直映字段
    ＋ 第 3 步的时点字段）。
    """
    module = ADAPTERS.get(shape)
    if module is None:
        raise KeyError("未知形状：%s（已知：%s）"
                       % (shape, "、".join(SHAPES)))
    rec = _view_record(shape, source, view, corpus_root)
    if rec is None:
        return module.adapt(source, index=index, reference_date=reference_date)
    fields = {}
    for name in FIELDS:
        value = str(rec.get(name) or "").strip()
        fields[name] = value if value else MISSING
    if all(fields[name] != MISSING for name in FIELDS):
        return fields
    # 视图缺字段 ⇒ 现场从旧卡补齐（视图是缓存，不是唯一真相）
    derived = module.adapt(source, index=index, reference_date=reference_date)
    for name in FIELDS:
        if fields[name] == MISSING:
            fields[name] = derived[name]
    return fields


def adapt_shape(shape, source, index=None, reference_date=None):
    """只从旧卡推导（不查视图）——公共层视图不存在时的现场路径。"""
    return adapt(shape, source, index=index, reference_date=reference_date)


def _view_record(shape, source, view, corpus_root):
    if not view:
        return None
    if shape == it_agreement.SHAPE:
        code = str((source or {}).get("code") or "").strip()
        return view.get("it_agreement:%s" % code) if code else None
    if not isinstance(source, str):
        return None
    return view.get(view_key(source, corpus_root))
