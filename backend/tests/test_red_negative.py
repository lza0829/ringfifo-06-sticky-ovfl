# -*- coding: utf-8 -*-
"""红态负例：把正式 rtl 换成「满空冒充」变体，同轮门闩必须转红。

单独成文件，避免污染正常用例的进程内工作区状态。
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HAS_EDA = bool(shutil.which("iverilog") and shutil.which("vvp") and shutil.which("yosys"))


MUTANTS = [
    ("ring_fifo_fakesticky.v", "满信号冒充"),
    ("ring_fifo_selfclr.v", "清除前自行熄灭"),
    ("ring_fifo_flash.v", "只闪一拍"),
]


@pytest.mark.skipif(not HAS_EDA, reason="缺少 iverilog/yosys 工具链")
@pytest.mark.parametrize("mutant,label", MUTANTS, ids=[m[1] for m in MUTANTS])
def test_red_rtl_never_passes(mutant, label):
    """把正式 rtl 换成红态变体，门闩必须转红，绝不报通过。"""
    from app.workspace import RingWorkspace

    # 在临时副本里替换 rtl，绝不改动工作区的正式 RTL
    with tempfile.TemporaryDirectory(prefix="ringfifo-red-") as td:
        tmp_root = Path(td)
        for sub in ("rtl", "tb", "synth"):
            shutil.copytree(ROOT / sub, tmp_root / sub, symlinks=False)
        (tmp_root / "rtl" / "ring_fifo.v").write_bytes((ROOT / "tb" / "mutants" / mutant).read_bytes())
        w = RingWorkspace(tmp_root)
        w.run_batch(force=True)
        gates = w.gate_report()
        assert gates["仿真对拍"]["通过"] is False, label
        assert gates["满写抑制"]["通过"] is False, label
        assert gates["空读抑制"]["通过"] is False, label
        assert gates["粘滞保持"]["通过"] is False, label
        ev = w.evidence_report()["检查"]
        assert ev["绿态粘住后可清除"]["通过"] is False, label
        assert ev["绿态下溢粘住后可清除"]["通过"] is False, label
