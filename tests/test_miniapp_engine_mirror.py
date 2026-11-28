# -*- coding: utf-8 -*-
"""对外发布源（仓根 miniapp/）里的 vendored 引擎镜像必须与产品侧一致。

对外发布的社区包就是仓根的 ``miniapp/``，它带着一份与产品同源的 Python
引擎副本：``miniapp/miniapp/node/engine/factscribe/``。这份副本由
``miniapp/build.sh`` 的第 ① 步 vendoring 出来——**整棵 ``factscribe/``
原样拷贝**（只剥掉构建中间物与已下线的 ``web/`` 目录），不做任何改写。

所以「产品侧改了、镜像没改」就是漂移：社区包跑的是另一份代码。

本文件把 build.sh 的契约变成可执行断言：

* 两边的文件集合必须一致（不多不少）；
* 每个文件必须**逐字节相同**；
* 顺带钉住本轮改的那一处（``workbench/checkreport.py``）：产品侧与镜像
  侧同改同存。

一条漂移的教训：``factscribe/safepath.py`` 的 Windows 8.3 短名修复
（2026-11-29 那一轮）只改了产品侧，镜像侧还是旧版——社区包因此拿不到那条
修复，而仓里当时没有任何断言会喊。全树逐字节一致这一条就是为堵这个洞。
"""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "factscribe"
MIRROR = ROOT / "miniapp" / "miniapp" / "node" / "engine" / "factscribe"

#: build.sh vendoring 时会剥掉的东西（镜像侧不许有，源树侧忽略）。
_EXCLUDE_DIRS = frozenset({"web", "__pycache__"})
_EXCLUDE_NAMES = frozenset({".DS_Store"})
_EXCLUDE_SUFFIXES = (".pyc",)


def _files(base: Path) -> dict:
    """树里的每个文件（相对路径 → 路径），排除 build.sh 会剥掉的那几样。"""
    out: dict = {}
    if not base.is_dir():
        return out
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(base)
        if any(part in _EXCLUDE_DIRS for part in rel.parts):
            continue
        if path.name in _EXCLUDE_NAMES:
            continue
        if path.suffix in _EXCLUDE_SUFFIXES:
            continue
        out[str(rel)] = path
    return out


class EngineMirrorTests(unittest.TestCase):
    """vendored 引擎镜像与产品侧同源（build.sh 第 ① 步的契约）。"""

    def test_both_trees_exist(self):
        self.assertTrue(SOURCE.is_dir(), "产品侧引擎树不在")
        self.assertTrue(MIRROR.is_dir(), "镜像侧引擎树不在")

    def test_file_sets_match(self):
        src = set(_files(SOURCE))
        mir = set(_files(MIRROR))
        self.assertEqual(src - mir, set(),
                         "产品侧有、镜像侧没有（跑 miniapp/build.sh 同步）")
        self.assertEqual(mir - src, set(),
                         "镜像侧有、产品侧没有（跑 miniapp/build.sh 同步）")

    def test_every_file_is_byte_identical(self):
        src = _files(SOURCE)
        mir = _files(MIRROR)
        drifted = []
        for rel in sorted(set(src) & set(mir)):
            if src[rel].read_bytes() != mir[rel].read_bytes():
                drifted.append(rel)
        self.assertEqual(drifted, [],
                         "镜像与产品侧漂移（跑 miniapp/build.sh 同步）：%s"
                         % drifted)

    def test_checkreport_is_byte_identical(self):
        """本轮改的那一处：产品侧与镜像侧同改同存。"""
        name = "workbench/checkreport.py"
        self.assertEqual(
            (SOURCE / name).read_bytes(),
            (MIRROR / name).read_bytes(),
            name,
        )


if __name__ == "__main__":
    unittest.main()
