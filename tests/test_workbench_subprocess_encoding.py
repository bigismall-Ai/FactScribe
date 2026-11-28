# -*- coding: utf-8 -*-
"""工作台「重跑真闸」的子进程编码通道：非 UTF-8 控制台上载荷不许被污染。

背景（2026-11-29，Windows 真机 cp1252 档）：工作台段三的 ``rerun()``
拉起 ``python -m factscribe audit --json`` 子进程，父进程按 utf-8 解它的
stdout。子进程的 stdout 编码由**环境**决定——父进程环境里
``PYTHONIOENCODING`` 已经是 cp1252（en-US 控制台）时，子进程就吐 cp1252
字节：中文编不出来变 '?'，em-dash（cp1252 的 0x97）解不出来变 U+FFFD。
父进程按 utf-8 解 → 载荷里的中文被污染成「?? 47.3 ????? fact.value」。

修法与仓内既有口径同款（PR #69 那轮把测试侧的 ``setdefault`` 全改成显式
赋值）：**显式赋值**，让钉子与环境原值无关。

本文件守三件事：

1. **钉子真的生效**——父环境已是 cp1252 时，子进程环境里仍是 utf-8；
2. **载荷逐字不变**——cp1252 父环境下的载荷与 utf-8 档逐字相同（判定码、
   退出码语义、发现文案全一致）；
3. **静态口径**——产品源码里不再有 ``setdefault`` 钉子。
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from factscribe.workbench import checkreport  # noqa: E402

# 子进程通道钉 UTF-8：这台机器的控制台编码装不下中文时（en-US Windows 是
# cp1252），子进程吐的中文会变成问号——断言就比不了。钉死之后两端口径同一
# （与 tests/test_prescription.py、tests/test_console_encoding.py 同一口径）。
#
# 这里是**显式赋值**而不是 setdefault：setdefault 的语义是「没有才设」，父进程
# 已经是 cp1252 时它不生效（真机 cp1252 档实测），子进程就按 cp1252 吐中文、
# 父进程按 utf-8 解 → 解码炸。本文件要验的正是这条通道在产品侧也成立。
os.environ["PYTHONIOENCODING"] = "utf-8"

MINIMAL = ROOT / "examples" / "minimal"


@contextlib.contextmanager
def _parent_encoding(value: str):
    """把**父进程**的 PYTHONIOENCODING 临时改成 value（模拟控制台编码）。"""
    old = os.environ.get("PYTHONIOENCODING")
    os.environ["PYTHONIOENCODING"] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("PYTHONIOENCODING", None)
        else:
            os.environ["PYTHONIOENCODING"] = old


def _payload_text(result: dict) -> dict:
    """只取「判定 + 人读」的部分（时长这类易变量不在内）。"""
    return {
        "ok": result.get("ok"),
        "code": result.get("code"),
        "exit_code": result.get("exit_code"),
        "verdict": result.get("verdict"),
        "findings": [(f.get("code"), f.get("severity"), f.get("message"))
                     for f in (result.get("findings") or [])],
        "summary": result.get("summary") or {},
    }


class RerunChildEncodingTests(unittest.TestCase):
    """工作台重跑真闸：子进程 stdout 通道与机器 locale 无关。"""

    def setUp(self):
        # 落在解析后就是原样的目录下（macOS 的 /var → /private/var 是软链，
        # 项目根的两种拼法会让别的模块的相对路径算不出来）。
        self._tmp = tempfile.TemporaryDirectory(
            prefix="fs-wb-enc-",
            dir=str(Path(tempfile.gettempdir()).resolve()))
        self.disk = Path(self._tmp.name) / "paper"
        shutil.copytree(MINIMAL, self.disk)

    def tearDown(self):
        self._tmp.cleanup()

    def test_child_env_pins_utf8_even_when_parent_is_cp1252(self):
        """父环境已是 cp1252 时，子进程环境里必须仍是 utf-8。"""
        captured = {}

        def _fake_run(cmd, **kwargs):
            captured["env"] = kwargs.get("env") or {}
            return subprocess.CompletedProcess(
                args=cmd, returncode=0,
                stdout=b'{"exit": 0}', stderr=b"")

        with _parent_encoding("cp1252"):
            with mock.patch.object(checkreport.subprocess, "run", _fake_run):
                result = checkreport.rerun(self.disk)
        self.assertEqual(captured["env"].get("PYTHONIOENCODING"), "utf-8",
                         "子进程通道没被钉成 utf-8")
        self.assertTrue(result.get("ok"), result)

    def test_payload_text_is_identical_under_cp1252_parent(self):
        """cp1252 父环境下的载荷与 utf-8 档逐字相同（判定与文案都不许变）。"""
        with _parent_encoding("cp1252"):
            cp = checkreport.rerun(self.disk)
        with _parent_encoding("utf-8"):
            u8 = checkreport.rerun(self.disk)

        self.assertEqual(_payload_text(cp), _payload_text(u8),
                         "cp1252 档的载荷与 utf-8 档不一样")
        text = json.dumps(_payload_text(cp), ensure_ascii=False)
        self.assertNotIn("\ufffd", text,
                         "载荷里有解不出来的替换字符（U+FFFD）")
        self.assertNotIn("??", text, "载荷里的中文被编成了问号")

    def test_payload_carries_chinese_text(self):
        """载荷里确实有中文（否则上面两条会假绿）。"""
        with _parent_encoding("utf-8"):
            u8 = checkreport.rerun(self.disk)
        messages = [f.get("message") or ""
                    for f in (u8.get("findings") or [])]
        self.assertTrue(messages, "载荷里没有发现清单")
        self.assertTrue(any(not m.isascii() for m in messages),
                        "载荷里没有中文——上面的污染断言会假绿")

    def test_product_source_uses_explicit_assignment(self):
        """静态口径：产品源码用显式赋值，不再有 setdefault 钉子。"""
        src = (ROOT / "factscribe" / "workbench"
               / "checkreport.py").read_text(encoding="utf-8")
        self.assertIn('env["PYTHONIOENCODING"] = "utf-8"', src)
        self.assertNotIn('setdefault("PYTHONIOENCODING"', src)


if __name__ == "__main__":
    unittest.main()
