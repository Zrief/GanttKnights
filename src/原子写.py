"""小文件原子写：同目录临时文件 + `fsync` + `os.replace`，读到的永远是完整文件。

全仓 JSON/文本类落盘（数据变化、活动更新状态、推送状态）共用这一份实现；
CSV 的原子写另在 `CSV事务.原子写CSV`——它绑定跨进程锁事务与原文 CAS，
语义不同，不并进这里。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def 原子写文本(路径: Path | str, 内容: str, *, 前缀: str = ".原子写-") -> None:
    """先写同目录临时文件再 `os.replace`；失败抛 OSError，临时文件会被清掉。

    `前缀` 只影响临时文件名：调用方沿用各自旧名（`.变化-` / `.push-` …），
    排查残留文件时还能认出是谁留下的。
    """
    路径 = Path(路径)
    路径.parent.mkdir(parents=True, exist_ok=True)
    fd, 临时 = tempfile.mkstemp(dir=str(路径.parent), prefix=前缀, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(内容)
            f.flush()
            os.fsync(f.fileno())
        os.replace(临时, 路径)
    finally:
        if os.path.exists(临时):
            os.unlink(临时)
