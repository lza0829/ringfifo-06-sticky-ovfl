# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .catalog import DRILLS, INSTANCES
from .workspace import RingWorkspace

ROOT = Path(
    os.environ.get("环队目录")
    or os.environ.get("RINGFIFO_ROOT")
    or str(Path(__file__).resolve().parents[2])
)

app = FastAPI(title="环队")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ws = RingWorkspace(ROOT)


class DrillBody(BaseModel):
    编号: str = Field(min_length=1)


def _gates() -> dict[str, Any]:
    return ws.gate_report()


@app.get("/api/health")
def health():
    return {"状态": "正常", "服务": "环队"}


@app.get("/api/status")
def status():
    tools = ws.tool_status()
    return {
        "仿真次数": ws.stats.sim_count,
        "综合次数": ws.stats.synth_count,
        "演阵次数": ws.stats.drill_count,
        "进程异常": ws.stats.process_faults,
        "实例数": len(INSTANCES),
        "仿真器就绪": tools["仿真器"],
        "综合器就绪": tools["综合器"],
        "轮编号": (ws._last_batch or {}).get("编号"),
        "说明": "环队观测台运行中。八轮批次内仿真与综合同轮记录，旗位与波迹同轮对读。",
    }


@app.get("/api/catalog")
def catalog():
    return ws.catalog_view()


@app.get("/api/level")
def level():
    return ws.level_view()


@app.get("/api/wave")
def wave():
    return ws.wave_view()


@app.post("/api/batch/run")
def batch_run():
    batch = ws.run_batch()
    return {"批次": batch, "门槛": _gates()}


@app.post("/api/sim/run")
def sim_run():
    batch = ws.run_batch()
    sim = batch["轮"][-1]["仿真"]
    return {"仿真": sim, "批次": batch["编号"], "门槛": _gates()}


@app.post("/api/synth/run")
def synth_run():
    batch = ws.run_batch()
    synth = batch["轮"][-1]["综合"]
    return {"综合": synth, "批次": batch["编号"], "门槛": _gates()}


@app.get("/api/limits")
def limits():
    batch = ws.ensure_batch()
    gates = _gates()
    return {"门槛": gates, "工具": ws.tool_status(), "轮编号": batch["编号"], "轮时间": batch["时间"]}


@app.get("/api/sticky")
def sticky():
    rep = ws.sticky_report()
    rep["轮时间"] = ws.ensure_batch()["时间"]
    return rep


@app.get("/api/evidence")
def evidence():
    rep = ws.evidence_report()
    rep["轮时间"] = ws.ensure_batch()["时间"]
    return rep


@app.get("/api/rounds")
def rounds():
    batch = ws.ensure_batch()
    return {
        "轮编号": batch["编号"],
        "轮": [
            {
                "相位": r["相位"],
                "轮编号": r["轮编号"],
                "轮时间": r["轮时间"],
                "仿真通过": r["仿真"].get("通过"),
                "仿真失败条数": r["仿真"].get("失败条数"),
                "仿真毫秒": r["仿真"].get("耗时毫秒"),
                "综合通过": r["综合"].get("通过"),
                "锁存告警": r["综合"].get("锁存告警"),
                "综合毫秒": r["综合"].get("耗时毫秒"),
            }
            for r in batch["轮"]
        ],
    }


@app.get("/api/drills")
def drills():
    return {"演阵": DRILLS}


@app.post("/api/drill/run")
def drill_run(body: DrillBody):
    try:
        row = ws.run_drill(body.编号)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"结果": row, "门槛": _gates()}


@app.post("/api/drill/run-all")
def drill_all():
    batch = ws.ensure_batch()
    rows = ws.run_all_drills()
    gates = _gates()
    rows["门槛"] = gates
    rows["整批通过"] = all(g["通过"] for g in gates.values()) and rows["未过条数"] == 0
    rows["轮编号"] = batch["编号"]
    return rows


@app.get("/api/export/summary")
def export_summary():
    batch = ws.ensure_batch()
    gates = _gates()
    main = batch["轮"][-1]
    sim = main["仿真"]
    synth = main["综合"]
    sticky = ws.sticky_report()
    ev = ws.evidence_report()
    lines = [
        "环队 · 队况摘要",
        f"导出时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"批次轮编号：{batch['编号']} · 批次时间：{batch['时间']}",
        "",
        "八轮（每轮仿真 + 综合，同轮时间戳）：",
    ]
    for r in batch["轮"]:
        lines.append(
            f"- 轮{r['轮号']}·相位{r['相位']}·{r['轮编号']} · 轮时间 {r['轮时间']} · "
            f"仿真{'通过' if r['仿真'].get('通过') else '未过'}（失败 {r['仿真'].get('失败条数')}，"
            f"{r['仿真'].get('耗时毫秒')} ms）· 综合{'通过' if r['综合'].get('通过') else '未过'}"
            f"（锁存 {r['综合'].get('锁存告警')}，{r['综合'].get('耗时毫秒')} ms）"
        )
    lines += [
        "",
        f"主轮末态水位：{sim.get('末态水位')} · 满：{sim.get('末态满')} · 空：{sim.get('末态空')} · "
        f"溢出粘滞：{sim.get('末态溢出粘滞')} · 下溢粘滞：{sim.get('末态下溢粘滞')}",
        "",
        "粘滞检查：",
    ]
    for name, item in sticky["检查"].items():
        lines.append(f"- {name}：{'过' if item['通过'] else '未过'} · {item['实况']}")
    lines += ["", "红绿导出证据："]
    for name, item in ev["检查"].items():
        lines.append(f"- {name}：{'过' if item['通过'] else '未过'} · {item['实况']}")
    lines += ["", f"绿态轮（{ev['绿态']['轮编号']}）导出："]
    for e in ev["绿态"]["导出"]:
        lines.append(
            f"- t={e['仿真时间']} {e['标记']} · 溢出粘滞={e['溢出粘滞']} 下溢粘滞={e['下溢粘滞']} "
            f"满={e['满']} 空={e['空']} 水位={e['水位']}"
        )
    for name, info in ev["红态"].items():
        lines.append(
            f"红态〔{name}〕轮时间 {info['轮时间']} · "
            f"{'判失败（符合预期）' if not info['通过'] else '误判通过（不合预期）'} · 失败条数 {info['失败条数']}"
        )
        for e in info["导出"]:
            lines.append(
                f"  t={e['仿真时间']} {e['标记']} · 溢出粘滞={e['溢出粘滞']} 下溢粘滞={e['下溢粘滞']} "
                f"满={e['满']} 空={e['空']} 水位={e['水位']}"
            )
    lines += ["", "门闩："]
    for name, g in gates.items():
        lines.append(f"- {name}：{'过' if g['通过'] else '未过'} · {g['说明']}")
    lines.append("实例：")
    for inst in INSTANCES:
        lines.append(f"- 〔{inst['编号']}〕{inst['队名']} · 深{inst['深度']} · 位宽{inst['位宽']}")
    text = "\n".join(lines)
    return {
        "标题": "队况摘要",
        "正文": text,
        "行": [{"内容": ln} for ln in lines],
        "轮编号": batch["编号"],
        "批次时间": batch["时间"],
        "整包通过": all(g["通过"] for g in gates.values()),
    }
