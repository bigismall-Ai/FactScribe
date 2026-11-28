# -*- coding: utf-8 -*-
"""假 tectonic 引擎：平台中立的落法（POSIX 与 Windows 同一份行为）。

为什么要有：产品按 `--engine <可执行文件路径>` 调编译引擎
（`factscribe/buildpdf.py` 用 `shutil.which(engine)` 解析它）。POSIX 上一个
带 shebang 的 `fake-tectonic` 脚本就能被 spawn；Windows 上不行——

  * `shutil.which()` 在 Windows 上只按 PATHEXT 找 .COM/.EXE/.BAT/.CMD，
    无扩展名的脚本它**找不到** → 产品报
    `PDF_TOOL_MISSING：本机找不到 …——不静默跳过。`；
  * 硬 spawn 无扩展名的脚本是 `WinError 193`（%1 不是有效的 Win32 应用程序）。

所以这里的做法：**行为用一份 Python 实现**（两个平台同一份逻辑、同一份 PDF
字节），**启动器按平台给形状**：

  * POSIX：`fake-tectonic`（sh 包装，转调本脚本）
  * Windows：`fake-tectonic.cmd`（cmd 包装，转调本脚本）

用法（与 `_pdfdep` 同一套 import 约定）：

    from _fake_engine import write_fake_engine
    engine = write_fake_engine(Path(tmp) / "bin", "ok")

参数：
    mode  "ok"           —— 直接写出 PDF 退出 0（不看字体）
          "font_then_ok" —— main.tex 带 fontset=fandol 就报字体错退出 1，
                           否则写出 PDF 退出 0
          "always_fail"  —— 硬失败（见 fail 参数）
          "copy"         —— 把 $FAKE_PDF 拷成 main.pdf 退出 0
    pages 写出的假 PDF 的页数（与原来那份 sh 脚本逐字节一致）
    log   "cwd" 往 $FAKE_LOG 追加工作目录；"argv" 追加引擎收到的参数；
          "" 不记
    fail  "lines30"（30 行 fail line N）或 "one_line"（一行硬失败）
    name  启动器文件名（POSIX 下不带扩展名）
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 假引擎的行为脚本：两个平台共用这一份。
_ENGINE_PY = """\
import os
import shutil
import sys

MODE = {mode!r}
PAGES = {pages!r}
LOG = {log!r}
FAIL = {fail!r}


def pdf_bytes(pages):
    out = [b"%PDF-1.4\\n"]
    out.append(("1 0 obj << /Type /Pages /Count %d >> endobj\\n" % pages).encode("ascii"))
    for i in range(2, pages + 2):
        out.append(("%d 0 obj << /Type /Page /Parent 1 0 R >> endobj\\n" % i).encode("ascii"))
    out.append(b"trailer << /Root 1 0 R >>\\n%%EOF\\n")
    return b"".join(out)


def main():
    log = os.environ.get("FAKE_LOG") or ""
    if log and LOG:
        what = os.getcwd() if LOG == "cwd" else " ".join(sys.argv[1:])
        with open(log, "a", encoding="utf-8", newline="\\n") as fh:
            fh.write(what + "\\n")
    if MODE == "always_fail":
        if FAIL == "one_line":
            sys.stderr.write("fake tectonic: hard failure\\n")
        else:
            for i in range(1, 31):
                sys.stderr.write("fail line %d\\n" % i)
        return 1
    if MODE == "copy":
        shutil.copyfile(os.environ["FAKE_PDF"], "main.pdf")
        return 0
    tex = ""
    try:
        with open("main.tex", "rb") as fh:
            tex = fh.read().decode("utf-8", "replace")
    except OSError:
        tex = ""
    if MODE == "font_then_ok" and "fontset=fandol" in tex:
        sys.stderr.write("error: CTeX fontset 'fandol' could not be found\\n")
        return 1
    with open("main.pdf", "wb") as fh:
        fh.write(pdf_bytes(PAGES))
    return 0


sys.exit(main())
"""


def write_fake_engine(directory: Path, mode: str = "ok", *,
                      pages: int = 3, log: str = "cwd",
                      fail: str = "lines30", name: str = "fake-tectonic") -> Path:
    """落一个假 tectonic 引擎，返回**可执行**的启动器路径。

    返回值直接喂给产品的 `--engine`：POSIX 上是 `name`，Windows 上是
    `name.cmd`（无扩展名的脚本在 Windows 上既查不到也起不来）。
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / (name + ".py")
    script.write_text(
        _ENGINE_PY.format(mode=mode, pages=pages, log=log, fail=fail),
        encoding="utf-8", newline="\n")
    python = sys.executable
    if os.name == "nt":
        launcher = directory / (name + ".cmd")
        launcher.write_text(
            "@echo off\r\n"
            "\"{0}\" \"{1}\" %*\r\n"
            "exit /b %ERRORLEVEL%\r\n".format(python, script),
            encoding="utf-8", newline="")
    else:
        launcher = directory / name
        launcher.write_text(
            "#!/bin/sh\n"
            "exec \"{0}\" \"{1}\" \"$@\"\n".format(python, script),
            encoding="utf-8", newline="\n")
    launcher.chmod(0o755)
    return launcher
