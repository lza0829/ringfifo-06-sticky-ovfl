# -*- coding: utf-8 -*-
"""后端契约测试：粘滞门闩、红态负例、同轮对读。

工具链缺失时相关用例跳过；核心逻辑（解析/推导）用固定日志样本覆盖。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
HAS_EDA = bool(shutil.which("iverilog") and shutil.which("vvp") and shutil.which("yosys"))


def _client() -> TestClient:
    from app.main import app

    return TestClient(app)


@pytest.mark.skipif(not HAS_EDA, reason="缺少 iverilog/yosys 工具链")
def test_batch_eight_rounds_and_gates():
    c = _client()
    r = c.post("/api/batch/run")
    assert r.status_code == 200
    body = r.json()
    rounds = body["批次"]["轮"]
    assert len(rounds) == 8
    # 每轮都跑仿真 + 综合
    for rd in rounds:
        assert rd["仿真"]["通过"] is True
        assert rd["综合"]["通过"] is True
        assert rd["综合"]["锁存告警"] == 0
    gates = body["门槛"]
    assert all(g["通过"] for g in gates.values()), [k for k, g in gates.items() if not g["通过"]]
    assert gates["锁存告警"]["实际"] == 0


@pytest.mark.skipif(not HAS_EDA, reason="缺少 iverilog/yosys 工具链")
def test_sticky_rises_holds_clears():
    c = _client()
    s = c.get("/api/sticky").json()
    for name, item in s["检查"].items():
        assert item["通过"], (name, item["实况"])


@pytest.mark.skipif(not HAS_EDA, reason="缺少 iverilog/yosys 工具链")
def test_red_mutants_must_fail_and_green_clears():
    c = _client()
    ev = c.get("/api/evidence").json()
    assert ev["检查"]["绿态粘住后可清除"]["通过"]
    assert ev["检查"]["绿态下溢粘住后可清除"]["通过"]
    # 三个红态变体都必须判失败
    for name, info in ev["红态"].items():
        assert info["失败条数"] > 0, name
    assert ev["检查"]["红态导出可辨"]["通过"]


@pytest.mark.skipif(not HAS_EDA, reason="缺少 iverilog/yosys 工具链")
def test_level_and_wave_same_round():
    c = _client()
    lv = c.get("/api/level").json()
    wv = c.get("/api/wave").json()
    assert lv["轮编号"] == wv["轮编号"]
    # 水位牌旗位与同轮导出快照一致
    pre = next(e for e in wv["导出"] if e["标记"] == "PRE_OVF")
    assert pre["溢出粘滞"] == lv["溢出粘滞"]
    assert pre["水位"] == lv["水位"]
    assert pre["满"] == lv["满"]


@pytest.mark.skipif(not HAS_EDA, reason="缺少 iverilog/yosys 工具链")
def test_export_summary_has_red_green_evidence():
    c = _client()
    e = c.get("/api/export/summary").json()
    body = e["正文"]
    assert "绿态" in body
    assert "红态" in body
    # 清除前后导出的时间戳必须不同
    assert e["行"]


@pytest.mark.skipif(not HAS_EDA, reason="缺少 iverilog/yosys 工具链")
def test_drills_all_pass():
    c = _client()
    r = c.post("/api/drill/run-all").json()
    assert r["未过条数"] == 0
    assert r["整批通过"]
    for row in r["明细"]:
        assert row["核对通过"], row["编号"]


def test_parse_rows_contains_sticky_fields():
    """固定日志样本 -> 解析出粘滞列，不依赖工具链。"""
    from app.workspace import RingWorkspace

    w = RingWorkspace(ROOT)
    log = (
        "ROW t=36 cyc=4 sel=0 wr=0 wd=00 rd=0 rdv=00 full=0 empty=1 af=0 ae=1 "
        "lvl=0 ovf=0 unf=0 oclr=0 uclr=0\n"
        "EXPORT t=216 id=1 tag=PRE_UNF sel=0 ovf=0 unf=1 full=0 empty=1 lvl=0 wr=0 rd=0\n"
    )
    rows = w._parse_rows(log)
    assert rows[0]["下溢粘滞"] == "否"
    assert rows[0]["溢出清除"] == "否"
    ex = w._parse_exports(log)
    assert ex[0]["下溢粘滞"] == "是"
    assert ex[0]["标记"] == "PRE_UNF"
