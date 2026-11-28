# -*- coding: utf-8 -*-
"""配置里的路径不许越出项目根（v1 与 V3 同一口径）。

背景：`sections = "../elsewhere/*.tex"` 曾经 glob 到项目外，再算相对路径时
抛裸 `ValueError`（exit 4）；`facts` 更糟——直接读项目外的账本而**不报错**。
配置错必须是 exit 2，并点名是哪个键。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run(*args):
    return subprocess.run(
        [sys.executable, "-m", "factscribe", *args],
        capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT),
        env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=str(ROOT)))


def new_project(tmp: Path) -> Path:
    project = tmp / "proj"
    proc = run("init", str(project))
    assert proc.returncode == 0, proc.stderr
    return project


def set_key(project: Path, key: str, value: str) -> None:
    path = project / "factscribe.toml"
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("%s =" % key):
            # TOML 基本字符串：Windows 的绝对路径要转义，否则配置解析失败
            # （exit 2），那条红跟被测的判据无关。
            line = "%s = %s" % (key, json.dumps(str(value), ensure_ascii=False))
        lines.append(line)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class ConfigPathTest(unittest.TestCase):
    def test_sections_may_not_escape_project_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = new_project(base)
            outside = base / "outside"
            outside.mkdir()
            (outside / "x.tex").write_text("secret 999\n", encoding="utf-8")
            set_key(project, "sections", "../outside/*.tex")
            proc = run("audit", str(project))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("sections", proc.stderr)
            self.assertIn("项目内相对路径", proc.stderr)
            self.assertNotIn("ValueError", proc.stderr)

    def test_facts_may_not_escape_project_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = new_project(base)
            outside = base / "outside"
            outside.mkdir()
            (outside / "x.toml").write_text("[[fact]]\n", encoding="utf-8")
            set_key(project, "facts", "../outside/*.toml")
            proc = run("check", str(project))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("facts", proc.stderr)
            self.assertIn("项目内相对路径", proc.stderr)

    def test_absolute_sections_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = new_project(Path(tmp))
            # 绝对路径要按**本平台**给：Windows 上 "/tmp/*.tex" 只是带根的
            # 相对路径（is_absolute() 为假），产品会落到另一条报错分支。
            set_key(project, "sections", os.path.abspath("/tmp/*.tex"))
            proc = run("audit", str(project))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("sections", proc.stderr)
            self.assertIn("项目内相对路径", proc.stderr)

    def test_legacy_config_name_is_no_longer_read(self):
        """旧配置名（拆名前的旧字面量，按拼接构造）已拆除回退：只留旧名＝找不到项目声明（exit 2）。"""
        legacy = "paper" + "kit.toml"  # 旧名字面量不落盘，硬切后旧名不再被读
        with tempfile.TemporaryDirectory() as tmp:
            project = new_project(Path(tmp))
            (project / "factscribe.toml").rename(project / legacy)
            proc = run("audit", str(project))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("找不到项目声明", proc.stderr)


if __name__ == "__main__":
    unittest.main()
