# -*- coding: utf-8 -*-
"""跑 iverilog 仿真与 yosys 综合；解析节拍表、粘滞导出与锁存告警。

设计要点（对应题面「同轮可对读」）：
- 每次批次固定跑四个分段轮（PHASE=1..4），每轮内含仿真 + 综合，时间戳同轮记录；
- 主轮（PHASE=4）是完整演阵，节拍表 / 导出事件 / 水位牌快照 / 演阵结论全部取同一批次；
- 粘滞正确性不只信测试台 PASS，另从节拍表与导出事件独立推导；
- 红态证据来自三个变异体（只闪一拍 / 合法读写自熄 / 满空冒充），必须判失败。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .catalog import DRILLS, INSTANCES


@dataclass
class RunStats:
    sim_count: int = 0
    synth_count: int = 0
    drill_count: int = 0
    process_faults: int = 0
    last_sim_ms: float = 0.0
    last_synth_ms: float = 0.0
    history: list[dict[str, Any]] = field(default_factory=list)


def _yes(v: Any) -> bool:
    return v == "是"


class RingWorkspace:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.rtl = self.root / "rtl"
        self.tb = self.root / "tb"
        self.mutants = self.tb / "mutants"
        self.synth_dir = self.root / "synth"
        self.stats = RunStats()
        self._last_batch: dict[str, Any] | None = None
        self._last_sim: dict[str, Any] | None = None
        self._last_synth: dict[str, Any] | None = None
        self._iverilog = shutil.which("iverilog")
        self._vvp = shutil.which("vvp")
        self._yosys = shutil.which("yosys")
        self._batch_seq = 0
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ 工具
    def catalog_view(self) -> dict[str, Any]:
        return {"实例": INSTANCES, "说明": "三套环深可供切换演阵与仿真；粘滞旗位按档独立保存。"}

    def tool_status(self) -> dict[str, Any]:
        return {
            "仿真器": bool(self._iverilog and self._vvp),
            "综合器": bool(self._yosys),
            "说明": "缺工具时门闩记为未过，须在容器内安装工具链。",
        }

    # ------------------------------------------------------------ 日志解析
    _ROW_RE = re.compile(
        r"ROW\s+t=(\d+)\s+cyc=(\d+)\s+sel=(\d+)\s+wr=(\d+)\s+wd=([0-9a-fA-FxX]+)\s+"
        r"rd=(\d+)\s+rdv=([0-9a-fA-FxX]+)\s+full=(\d+)\s+empty=(\d+)\s+af=(\d+)\s+ae=(\d+)\s+"
        r"lvl=(\d+)\s+ovf=(\d+)\s+unf=(\d+)\s+oclr=(\d+)\s+uclr=(\d+)"
    )
    _EXPORT_RE = re.compile(
        r"EXPORT\s+t=(\d+)\s+id=(\d+)\s+tag=(\w+)\s+sel=(\d+)\s+ovf=(\d+)\s+unf=(\d+)\s+"
        r"full=(\d+)\s+empty=(\d+)\s+lvl=(\d+)\s+wr=(\d+)\s+rd=(\d+)"
    )
    _MARK_RE = re.compile(r"MARK\s+t=(\d+)\s+name=(\w+)")
    _PHASE_RE = re.compile(r"PHASE\s+(\d+)\s+END\s+t=(\d+)")
    _FAIL_RE = re.compile(r"FAIL\s+count=(\d+)")

    def _parse_rows(self, log: str) -> list[dict[str, Any]]:
        rows = []
        for m in self._ROW_RE.finditer(log):
            rows.append(
                {
                    "仿真时间": int(m.group(1)),
                    "节拍": int(m.group(2)),
                    "深度档": int(m.group(3)),
                    "写使能": "是" if m.group(4) == "1" else "否",
                    "写数据": m.group(5).upper(),
                    "读使能": "是" if m.group(6) == "1" else "否",
                    "读数据": m.group(7).upper(),
                    "满": "是" if m.group(8) == "1" else "否",
                    "空": "是" if m.group(9) == "1" else "否",
                    "几乎满": "是" if m.group(10) == "1" else "否",
                    "几乎空": "是" if m.group(11) == "1" else "否",
                    "水位": int(m.group(12)),
                    "溢出粘滞": "是" if m.group(13) == "1" else "否",
                    "下溢粘滞": "是" if m.group(14) == "1" else "否",
                    "溢出清除": "是" if m.group(15) == "1" else "否",
                    "下溢清除": "是" if m.group(16) == "1" else "否",
                }
            )
        return rows

    def _parse_exports(self, log: str) -> list[dict[str, Any]]:
        out = []
        for m in self._EXPORT_RE.finditer(log):
            out.append(
                {
                    "仿真时间": int(m.group(1)),
                    "序号": int(m.group(2)),
                    "标记": m.group(3),
                    "深度档": int(m.group(4)),
                    "溢出粘滞": "是" if m.group(5) == "1" else "否",
                    "下溢粘滞": "是" if m.group(6) == "1" else "否",
                    "满": "是" if m.group(7) == "1" else "否",
                    "空": "是" if m.group(8) == "1" else "否",
                    "水位": int(m.group(9)),
                    "写使能": "是" if m.group(10) == "1" else "否",
                    "读使能": "是" if m.group(11) == "1" else "否",
                }
            )
        return out

    def _parse_marks(self, log: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        marks = []
        for m in self._MARK_RE.finditer(log):
            t = int(m.group(1))
            idx = next((i for i, r in enumerate(rows) if r["仿真时间"] == t), None)
            marks.append({"仿真时间": t, "名称": m.group(2), "节拍下标": idx})
        return marks

    def _parse_fail(self, log: str) -> int:
        m = self._FAIL_RE.search(log)
        if m:
            return int(m.group(1))
        if "PASS all" in log:
            return 0
        return max(1, len(re.findall(r"^FAIL", log, re.M)))

    # ------------------------------------------------------------ 单轮执行
    def _run_phase(self, phase: int, rtl_file: Path | None = None) -> dict[str, Any]:
        """编译并跑指定分段；rtl_file 为空时用正式 rtl。返回解析后的结果。"""
        t0 = time.perf_counter()
        rtl_file = rtl_file or (self.rtl / "ring_fifo.v")
        if not (self._iverilog and self._vvp):
            self.stats.process_faults += 1
            return self._bad_sim("未找到仿真器，无法跑波形对拍", t0)
        with tempfile.TemporaryDirectory(prefix="ringfifo-sim-") as td:
            out_vvp = Path(td) / "tb.vvp"
            cmd = [
                self._iverilog,
                "-g2012",
                f"-Ptb_ring_fifo.PHASE={phase}",
                "-o",
                str(out_vvp),
                str(rtl_file),
                str(self.rtl / "ring_fifo_top.v"),
                str(self.tb / "tb_ring_fifo.v"),
            ]
            try:
                c = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                if c.returncode != 0:
                    raise RuntimeError((c.stdout or "") + (c.stderr or ""))
                r = subprocess.run([self._vvp, str(out_vvp)], capture_output=True, text=True, timeout=120)
                log = (r.stdout or "") + (r.stderr or "")
            except Exception as ex:  # noqa: BLE001
                self.stats.process_faults += 1
                return self._bad_sim(f"仿真异常: {ex}", t0)

        rows = self._parse_rows(log)
        exports = self._parse_exports(log)
        marks = self._parse_marks(log, rows)
        fail_n = self._parse_fail(log)
        ms = (time.perf_counter() - t0) * 1000
        self.stats.last_sim_ms = ms
        self.stats.sim_count += 1
        last = rows[-1] if rows else None
        return {
            "相位": phase,
            "通过": fail_n == 0 and bool(rows),
            "失败条数": fail_n,
            "耗时毫秒": round(ms, 2),
            "节拍": rows,
            "导出": exports,
            "标记": marks,
            "日志摘要": "仿真通过" if fail_n == 0 else f"仿真未过，失败 {fail_n} 条",
            "末态水位": last["水位"] if last else None,
            "末态满": last["满"] if last else None,
            "末态空": last["空"] if last else None,
            "末态溢出粘滞": last["溢出粘滞"] if last else None,
            "末态下溢粘滞": last["下溢粘滞"] if last else None,
        }

    def _bad_sim(self, msg: str, t0: float) -> dict[str, Any]:
        ms = (time.perf_counter() - t0) * 1000
        self.stats.last_sim_ms = ms
        self.stats.sim_count += 1
        return {
            "通过": False,
            "失败条数": 1,
            "耗时毫秒": round(ms, 2),
            "节拍": [],
            "导出": [],
            "标记": [],
            "日志摘要": msg,
            "末态水位": None,
            "末态满": None,
            "末态空": None,
            "末态溢出粘滞": None,
            "末态下溢粘滞": None,
        }

    def _run_synth_once(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not self._yosys:
            self.stats.process_faults += 1
            self.stats.synth_count += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_synth_ms = ms
            return {"通过": False, "锁存告警": 1, "耗时毫秒": round(ms, 2), "说明": "未找到综合器，无法检查锁存"}
        script = f"""
read_verilog {self.rtl / 'ring_fifo.v'} {self.rtl / 'ring_fifo_top.v'}
hierarchy -check -top ring_fifo_top
proc; opt; synth -top ring_fifo_top
stat
select -assert-none t:$_DLATCH_ t:$_DLATCH_P_ t:$_DLATCH_N_
"""
        try:
            r = subprocess.run(
                [self._yosys, "-Q", "-p", script],
                capture_output=True,
                text=True,
                timeout=180,
                cwd=str(self.root),
            )
            log = (r.stdout or "") + (r.stderr or "")
        except Exception as ex:  # noqa: BLE001
            self.stats.process_faults += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_synth_ms = ms
            self.stats.synth_count += 1
            return {"通过": False, "锁存告警": 1, "耗时毫秒": round(ms, 2), "说明": f"综合异常: {ex}"}

        # 只统计 stat 表里的真实锁存单元；不得把 pass 名 PROC_DLATCH 或命令行回显误计
        latch_hits = len(re.findall(r"inferred latch", log, re.I))
        latch_hits += len(re.findall(r"^\s+\$_DLATCH[^\s]*\s+\d+", log, re.M))
        assert_fail = "ERROR: Assert" in log or ("select -assert-none" in log and r.returncode != 0)
        ms = (time.perf_counter() - t0) * 1000
        self.stats.last_synth_ms = ms
        self.stats.synth_count += 1
        ok = r.returncode == 0 and latch_hits == 0 and not assert_fail
        return {
            "通过": ok,
            "锁存告警": latch_hits,
            "耗时毫秒": round(ms, 2),
            "说明": "综合无锁存告警" if ok else f"综合未过或出现锁存告警 {latch_hits}",
        }

    # ------------------------------------------------------------ 批次编排
    def run_batch(self, force: bool = True) -> dict[str, Any]:
        """八轮批次：每轮仿真 + 综合，轮内采用同一时间戳；再跑三个红态变异体。

        轮号 1..8；测试台场景按 (PHASE-1)%4+1 循环，主轮取第 8 轮（PHASE=8，完整场景）。
        这样犯规段仿真达八轮，且综合轮次夹在各清除拍前后。
        """
        with self._lock:
            return self._run_batch_locked(force)

    def _run_batch_locked(self, force: bool) -> dict[str, Any]:
        if self._last_batch is not None and not force:
            return self._last_batch
        t0 = time.perf_counter()
        self._batch_seq += 1
        batch_id = f"R{self._batch_seq}-{time.strftime('%Y%m%d-%H%M%S')}"
        rounds: list[dict[str, Any]] = []
        for ph in range(1, 9):
            round_time = time.strftime("%Y-%m-%d %H:%M:%S.") + f"{int(time.time_ns() // 1_000_000) % 1000:03d}"
            sim = self._run_phase(ph)
            syn = self._run_synth_once()
            rounds.append(
                {
                    "相位": ph,
                    "轮号": ph,
                    "轮编号": batch_id,
                    "轮时间": round_time,
                    "仿真": sim,
                    "综合": syn,
                    "导出": sim.get("导出") or [],
                    "标记": sim.get("标记") or [],
                }
            )
        mutants = {}
        for name, fn in (
            ("只闪一拍", "ring_fifo_flash.v"),
            ("合法读写自熄", "ring_fifo_selfclr.v"),
            ("满空冒充", "ring_fifo_fakesticky.v"),
        ):
            mut = self._run_phase(8, self.mutants / fn)
            mut["名称"] = name
            mut["变体文件"] = fn
            mut["轮时间"] = time.strftime("%Y-%m-%d %H:%M:%S.") + f"{int(time.time_ns() // 1_000_000) % 1000:03d}"
            mutants[name] = mut
        main = rounds[-1]
        batch_time = main["轮时间"]
        self._last_sim = main["仿真"]
        self._last_synth = main["综合"]
        self._last_batch = {
            "编号": batch_id,
            "时间": batch_time,
            "轮": rounds,
            "主轮": 8,
            "变异": mutants,
            "耗时毫秒": round((time.perf_counter() - t0) * 1000, 2),
            "进程异常": self.stats.process_faults,
            "完整主轮": main["仿真"],
            "主轮综合": main["综合"],
        }
        self.stats.history.append(
            {"时间": batch_time, "动作": "八轮批次", "结果": batch_id, "耗时毫秒": self._last_batch["耗时毫秒"]}
        )
        return self._last_batch

    def ensure_batch(self) -> dict[str, Any]:
        with self._lock:
            if self._last_batch is None:
                return self.run_batch()
            return self._last_batch

    # ------------------------------------------------- 粘滞正确性（独立推导）
    @staticmethod
    def _row_at(rows: list[dict[str, Any]], t: int) -> dict[str, Any] | None:
        found = None
        for r in rows:
            if r["仿真时间"] == t:
                found = r
        return found

    @staticmethod
    def _rows_between(rows: list[dict[str, Any]], t0: int, t1: int) -> list[dict[str, Any]]:
        return [r for r in rows if t0 < r["仿真时间"] <= t1]

    def sticky_report(self) -> dict[str, Any]:
        """从主轮节拍与导出独立推导粘滞行为，逐项给出通过/实况。"""
        batch = self.ensure_batch()
        main = batch["轮"][-1]
        rows = main["仿真"].get("节拍") or []
        exports = main["仿真"].get("导出") or []
        marks = {m["名称"]: m["仿真时间"] for m in (main["仿真"].get("标记") or [])}

        def mark(name: str) -> int | None:
            return marks.get(name)

        def exp(tag: str) -> dict[str, Any] | None:
            return next((e for e in exports if e["标记"] == tag), None)

        checks: dict[str, Any] = {}

        # ---- 下溢：空读犯规段 ----
        unf_viol = mark("UNF_VIOL")
        unf_hold = mark("UNF_HOLD")
        unf_pre = mark("UNF_PRE_CLEAR")
        seg_unf = self._rows_between(rows, unf_viol or 0, unf_hold or 0) if unf_viol and unf_hold else []
        seg_hold_unf = self._rows_between(rows, unf_hold or 0, unf_pre or 0) if unf_hold and unf_pre else []
        unf_clear_row = next(
            (r for r in rows if _yes(r["下溢清除"]) and r["仿真时间"] > (unf_pre or 0)), None
        )
        pre_unf = exp("PRE_UNF")
        post_unf = exp("POST_UNF")
        unf_viol_n = sum(1 for r in seg_unf if _yes(r["读使能"]))
        unf_rise = bool(seg_unf) and all(_yes(r["下溢粘滞"]) for r in seg_unf)
        unf_hold_ok = (
            bool(seg_hold_unf)
            and all(_yes(r["下溢粘滞"]) for r in seg_hold_unf)
            and any(_yes(r["写使能"]) for r in seg_hold_unf)
            and any(_yes(r["读使能"]) for r in seg_hold_unf)
        )
        unf_clear_ok = bool(
            unf_clear_row
            and not _yes(unf_clear_row["下溢粘滞"])
            and _yes(unf_clear_row["空"])
            and unf_clear_row["水位"] == 0
        )
        unf_export_ok = bool(
            pre_unf and _yes(pre_unf["下溢粘滞"])
            and post_unf and not _yes(post_unf["下溢粘滞"])
            and pre_unf["仿真时间"] != post_unf["仿真时间"]
        )
        checks["空读粘滞升起"] = {
            "通过": unf_rise and unf_viol_n >= 8,
            "实况": f"空读犯规拍 {unf_viol_n} 拍，旗位持续为是={'是' if unf_rise else '否'}",
        }
        checks["空读粘滞保持"] = {
            "通过": unf_hold_ok,
            "实况": "清除前合法写/读期间旗位均保持" if unf_hold_ok else "清除前有合法拍未保持",
        }
        checks["下溢清除"] = {
            "通过": unf_clear_ok,
            "实况": "清除拍旗位落、空仍为是、水位 0" if unf_clear_ok else "清除拍状态不符",
        }
        checks["下溢导出"] = {
            "通过": unf_export_ok,
            "实况": (
                f"清除前 t={pre_unf['仿真时间']} 旗位={pre_unf['下溢粘滞']}；"
                f"清除后 t={post_unf['仿真时间']} 旗位={post_unf['下溢粘滞']}"
            )
            if (pre_unf and post_unf)
            else "缺少清除前后导出",
        }

        # ---- 溢出：满写犯规段 ----
        ovf_viol = mark("OVF_VIOL")
        ovf_hold = mark("OVF_HOLD")
        ovf_pre = mark("OVF_PRE_CLEAR")
        seg_ovf = self._rows_between(rows, ovf_viol or 0, ovf_hold or 0) if ovf_viol and ovf_hold else []
        seg_hold_ovf = self._rows_between(rows, ovf_hold or 0, ovf_pre or 0) if ovf_hold and ovf_pre else []
        ovf_clear_row = next(
            (r for r in rows if _yes(r["溢出清除"]) and r["仿真时间"] > (ovf_pre or 0)), None
        )
        pre_ovf = exp("PRE_OVF")
        post_ovf = exp("POST_OVF")
        ovf_viol_n = sum(1 for r in seg_ovf if _yes(r["写使能"]))
        ovf_rise = bool(seg_ovf) and all(_yes(r["溢出粘滞"]) for r in seg_ovf)
        ovf_hold_ok = (
            bool(seg_hold_ovf)
            and all(_yes(r["溢出粘滞"]) for r in seg_hold_ovf)
            and any(_yes(r["写使能"]) for r in seg_hold_ovf)
            and any(_yes(r["读使能"]) for r in seg_hold_ovf)
        )
        ovf_clear_ok = bool(
            ovf_clear_row
            and not _yes(ovf_clear_row["溢出粘滞"])
            and _yes(ovf_clear_row["满"])
            and ovf_clear_row["水位"] == 8
        )
        ovf_export_ok = bool(
            pre_ovf and _yes(pre_ovf["溢出粘滞"])
            and post_ovf and not _yes(post_ovf["溢出粘滞"])
            and pre_ovf["仿真时间"] != post_ovf["仿真时间"]
        )
        checks["满写粘滞升起"] = {
            "通过": ovf_rise and ovf_viol_n >= 8,
            "实况": f"满写犯规拍 {ovf_viol_n} 拍，旗位持续为是={'是' if ovf_rise else '否'}",
        }
        checks["满写粘滞保持"] = {
            "通过": ovf_hold_ok,
            "实况": "清除前合法写/读期间旗位均保持" if ovf_hold_ok else "清除前有合法拍未保持",
        }
        checks["溢出清除"] = {
            "通过": ovf_clear_ok,
            "实况": "清除拍旗位落、满仍为是、水位 8" if ovf_clear_ok else "清除拍状态不符",
        }
        checks["溢出导出"] = {
            "通过": ovf_export_ok,
            "实况": (
                f"清除前 t={pre_ovf['仿真时间']} 旗位={pre_ovf['溢出粘滞']}；"
                f"清除后 t={post_ovf['仿真时间']} 旗位={post_ovf['溢出粘滞']}"
            )
            if (pre_ovf and post_ovf)
            else "缺少清除前后导出",
        }

        # ---- 水位守恒：满写不涨、空读不降 ----
        ovf_level_ok = bool(seg_ovf) and all(r["水位"] == 8 for r in seg_ovf)
        unf_level_ok = bool(seg_unf) and all(r["水位"] == 0 for r in seg_unf)
        checks["满写水位不涨"] = {
            "通过": ovf_level_ok,
            "实况": "犯规段水位恒 8" if ovf_level_ok else "犯规段水位有变化",
        }
        checks["空读水位不降"] = {
            "通过": unf_level_ok,
            "实况": "犯规段水位恒 0" if unf_level_ok else "犯规段水位有变化",
        }

        # ---- 同拍读写：满态合法、空态读仍抑制 ----
        conc_full = mark("CONC_FULL")
        conc_empty = mark("CONC_EMPTY")
        conc_row = next((r for r in rows if conc_full and r["仿真时间"] > conc_full), None)
        conc_ok = bool(conc_row) and conc_row["水位"] == 8 and not _yes(conc_row["溢出粘滞"])
        conc_empt_row = next((r for r in rows if conc_empty and r["仿真时间"] > conc_empty), None)
        conc_unf_ok = bool(conc_empt_row) and _yes(conc_empt_row["下溢粘滞"])
        checks["满态同拍读写不误报"] = {
            "通过": conc_ok,
            "实况": "满态同拍读写后无溢出粘滞" if conc_ok else "满态同拍读写被误判犯规",
        }
        checks["空态同拍读仍抑制"] = {
            "通过": conc_unf_ok,
            "实况": "空态同拍读写时读企图仍升下溢粘滞" if conc_unf_ok else "空态同拍读未判下溢",
        }

        # ---- 邻档禁串 ----
        neigh_start = mark("NEIGH_START")
        neigh_hold = mark("NEIGH_HOLD")
        neigh_rows = self._rows_between(rows, neigh_start or 0, neigh_hold or 0) if neigh_start and neigh_hold else []
        neighbor_touched = [r for r in neigh_rows if r["深度档"] == 1]
        neighbor_clear = [r for r in neigh_rows if r["深度档"] == 1 and _yes(r["溢出清除"])]
        back_row = next(
            (r for r in rows if r["仿真时间"] > (neigh_start or 0) and r["深度档"] == 0), None
        )
        hold_neigh = exp("HOLD_NEIGH")
        neigh_ok = bool(
            len(neighbor_touched) >= 5
            and neighbor_clear
            and back_row
            and _yes(back_row["溢出粘滞"])
            and hold_neigh and _yes(hold_neigh["溢出粘滞"])
        )
        checks["邻档禁串"] = {
            "通过": neigh_ok,
            "实况": (
                f"邻档五写 {len(neighbor_touched)} 拍并在邻档发清除；回本档旗位仍粘="
                f"{'是' if bool(back_row) and _yes(back_row['溢出粘滞']) else '否'}"
            ),
        }

        return {"检查": checks, "主轮编号": batch["编号"]}

    def _sticky_ok(self) -> bool:
        return all(item["通过"] for item in self.sticky_report()["检查"].values())

    # ------------------------------------------------------------ 红绿证据
    def evidence_report(self) -> dict[str, Any]:
        batch = self.ensure_batch()
        main = batch["轮"][-1]
        green = {
            "轮编号": batch["编号"],
            "轮时间": batch["时间"],
            "导出": main["仿真"].get("导出") or [],
        }
        red = {}
        for name, mut in batch["变异"].items():
            red[name] = {
                "轮时间": mut.get("轮时间"),
                "通过": mut.get("通过"),
                "失败条数": mut.get("失败条数"),
                "导出": mut.get("导出") or [],
            }
        checks: dict[str, Any] = {}

        def tag(exp_list, name):
            return next((e for e in exp_list if e["标记"] == name), None)

        pre_ovf = tag(green["导出"], "PRE_OVF")
        post_ovf = tag(green["导出"], "POST_OVF")
        checks["绿态粘住后可清除"] = {
            "通过": bool(
                pre_ovf and _yes(pre_ovf["溢出粘滞"])
                and post_ovf and not _yes(post_ovf["溢出粘滞"])
                and pre_ovf["仿真时间"] != post_ovf["仿真时间"]
            ),
            "实况": (
                f"t={pre_ovf['仿真时间']} 溢出粘滞={pre_ovf['溢出粘滞']} → "
                f"t={post_ovf['仿真时间']} 溢出粘滞={post_ovf['溢出粘滞']}"
            )
            if (pre_ovf and post_ovf)
            else "缺绿态清除前后导出",
        }
        pre_unf = tag(green["导出"], "PRE_UNF")
        post_unf = tag(green["导出"], "POST_UNF")
        checks["绿态下溢粘住后可清除"] = {
            "通过": bool(
                pre_unf and _yes(pre_unf["下溢粘滞"])
                and post_unf and not _yes(post_unf["下溢粘滞"])
                and pre_unf["仿真时间"] != post_unf["仿真时间"]
            ),
            "实况": (
                f"t={pre_unf['仿真时间']} 下溢粘滞={pre_unf['下溢粘滞']} → "
                f"t={post_unf['仿真时间']} 下溢粘滞={post_unf['下溢粘滞']}"
            )
            if (pre_unf and post_unf)
            else "缺绿态清除前后导出",
        }

        red_mismatch = []
        red_all_fail = True
        for name, info in red.items():
            if (info["失败条数"] or 0) <= 0:
                red_all_fail = False
            for tagname, flagkey in (("PRE_OVF", "溢出粘滞"), ("PRE_UNF", "下溢粘滞")):
                g = tag(green["导出"], tagname)
                r = tag(info["导出"], tagname)
                if g and r and _yes(g[flagkey]) and not _yes(r[flagkey]):
                    red_mismatch.append(
                        f"{name}:{tagname} 绿={g[flagkey]} 红={r[flagkey]} t={r['仿真时间']}"
                    )
            # 冒充：满/空未犯规时旗位已亮
            fake_hit = [
                e for e in info["导出"] if e["标记"] in ("AT_EMPTY", "AT_FULL")
                and (_yes(e["溢出粘滞"]) or _yes(e["下溢粘滞"]))
            ]
            if fake_hit:
                red_mismatch.append(f"{name}:{fake_hit[0]['标记']} 未犯规已亮旗")
        checks["红态导出可辨"] = {
            "通过": red_all_fail and bool(red_mismatch),
            "实况": (
                "变异体均判失败，且导出与绿态可分：" + "；".join(red_mismatch[:4])
                if red_mismatch
                else "未见红态与绿态导出可分"
            ),
        }
        red_ts = [i["轮时间"] for i in red.values() if i.get("轮时间")]
        checks["红绿时间戳可分"] = {
            "通过": bool(red_ts) and all(ts != green["轮时间"] for ts in red_ts),
            "实况": f"绿轮时间 {green['轮时间']}；红轮时间 {sorted(set(red_ts))}",
        }
        return {"绿态": green, "红态": red, "检查": checks}

    # ------------------------------------------------------------ 门闩汇总
    def gate_report(self) -> dict[str, Any]:
        batch = self.ensure_batch()
        sim_limit = float(os.environ.get("仿真耗时上限毫秒") or 15000)
        synth_limit = float(os.environ.get("综合耗时上限毫秒") or 20000)
        rounds = batch.get("轮") or []
        sims = [r["仿真"] for r in rounds]
        synths = [r["综合"] for r in rounds]
        sim_fail = sum(int(s.get("失败条数") or 0) for s in sims)
        sim_ok = bool(sims) and all(s.get("通过") and int(s.get("失败条数") or 0) == 0 for s in sims)
        latch_n = sum(int(s.get("锁存告警") or 0) for s in synths)
        latch_ok = len(synths) >= 8 and all(s.get("通过") and int(s.get("锁存告警") or 0) == 0 for s in synths)
        max_sim_ms = max((float(s.get("耗时毫秒") or 0) for s in sims), default=0.0)
        max_syn_ms = max((float(s.get("耗时毫秒") or 0) for s in synths), default=0.0)
        sticky = self.sticky_report()
        ev = self.evidence_report()
        evidence_ok = all(item["通过"] for item in ev["检查"].values())

        checks = sticky["检查"]
        suppression_ok = all(
            checks[k]["通过"]
            for k in ("满写粘滞升起", "满写粘滞保持", "满写水位不涨", "溢出清除", "溢出导出")
        )
        read_ok = all(
            checks[k]["通过"]
            for k in ("空读粘滞升起", "空读粘滞保持", "空读水位不降", "下溢清除", "下溢导出")
        )
        same_round_ok = bool(
            rounds
            and rounds[-1]["轮编号"] == batch["编号"]
            and (rounds[-1]["仿真"].get("导出") or [])
            and ev["绿态"]["轮编号"] == batch["编号"]
        )

        return {
            "进程异常": {
                "通过": self.stats.process_faults == 0,
                "实际": self.stats.process_faults,
                "上限": 0,
                "说明": "仿真/综合不得异常退出",
            },
            "仿真对拍": {
                "通过": sim_ok,
                "实际": sim_fail,
                "上限": 0,
                "说明": f"八轮仿真节拍与断言须全过（轮数 {len(sims)}）",
            },
            "锁存告警": {
                "通过": latch_ok,
                "实际": latch_n,
                "上限": 0,
                "说明": f"八轮综合夹在清除前后，锁存告警须为零（轮数 {len(synths)}）",
            },
            "仿真耗时": {
                "通过": max_sim_ms <= sim_limit,
                "实际毫秒": round(max_sim_ms, 2),
                "上限毫秒": sim_limit,
                "说明": "八轮中最慢一轮仿真耗时",
            },
            "综合耗时": {
                "通过": max_syn_ms <= synth_limit,
                "实际毫秒": round(max_syn_ms, 2),
                "上限毫秒": synth_limit,
                "说明": "八轮中最慢一轮综合耗时",
            },
            "满写抑制": {
                "通过": suppression_ok,
                "说明": "满写企图升溢出粘滞、水位不涨、保持到清除",
            },
            "空读抑制": {
                "通过": read_ok,
                "说明": "空读企图升下溢粘滞、水位不降、保持到清除",
            },
            "粘滞保持": {
                "通过": checks["满写粘滞保持"]["通过"] and checks["空读粘滞保持"]["通过"],
                "说明": "清除前合法读写不得熄旗",
            },
            "邻档禁串": {
                "通过": checks["邻档禁串"]["通过"],
                "说明": "邻演阵五写与邻档清除不得清本档粘滞",
            },
            "红绿证据": {
                "通过": evidence_ok,
                "说明": "须有旗不粘/瞬间熄灭的红态导出，以及粘住后可清除的绿态导出，时间戳可分",
            },
            "同轮对读": {
                "通过": same_round_ok,
                "轮编号": batch["编号"],
                "说明": "水位牌旗位、波迹犯规段、导出事件、演阵结论取同一批次",
            },
        }

    # ------------------------------------------------------------ 视图接口
    def level_view(self) -> dict[str, Any]:
        batch = self.ensure_batch()
        main = batch["轮"][-1]
        rows = main["仿真"].get("节拍") or []
        exports = main["仿真"].get("导出") or []

        def exp(tag):
            return next((e for e in exports if e["标记"] == tag), None)

        pre = exp("PRE_OVF") or (rows[-1] if rows else None)
        post = exp("POST_OVF")
        return {
            "轮编号": batch["编号"],
            "轮时间": batch["时间"],
            "水位": pre["水位"] if pre else None,
            "满": pre["满"] if pre else None,
            "空": pre["空"] if pre else None,
            "溢出粘滞": pre["溢出粘滞"] if pre else None,
            "下溢粘滞": pre["下溢粘滞"] if pre else None,
            "快照标记": "清除前（溢出段）",
            "快照时间": f"t={pre['仿真时间']}" if pre else "-",
            "清除后": {
                "满": post["满"] if post else None,
                "水位": post["水位"] if post else None,
                "溢出粘滞": post["溢出粘滞"] if post else None,
                "快照时间": f"t={post['仿真时间']}" if post else "-",
            },
            "说明": "旗位取主轮清除前快照；清除后对照同轮另行列出。",
            "仿真通过": main["仿真"].get("通过"),
        }

    def wave_view(self) -> dict[str, Any]:
        batch = self.ensure_batch()
        main = batch["轮"][-1]
        sim = main["仿真"]
        return {
            "轮编号": batch["编号"],
            "轮时间": batch["时间"],
            "节拍": sim.get("节拍") or [],
            "导出": sim.get("导出") or [],
            "标记": sim.get("标记") or [],
            "摘要": sim.get("日志摘要"),
            "通过": sim.get("通过"),
            "轮": [
                {
                    "相位": r["相位"],
                    "轮编号": r["轮编号"],
                    "轮时间": r["轮时间"],
                    "仿真通过": r["仿真"].get("通过"),
                    "仿真失败条数": r["仿真"].get("失败条数"),
                    "综合通过": r["综合"].get("通过"),
                    "锁存告警": r["综合"].get("锁存告警"),
                    "仿真毫秒": r["仿真"].get("耗时毫秒"),
                    "综合毫秒": r["综合"].get("耗时毫秒"),
                }
                for r in batch["轮"]
            ],
        }

    # ------------------------------------------------------------ 演阵
    def run_drill(self, code: str) -> dict[str, Any]:
        meta = next((d for d in DRILLS if d["编号"] == code), None)
        if not meta:
            raise ValueError(f"未知演阵 {code}")
        batch = self.ensure_batch()
        self.stats.drill_count += 1
        main = batch["轮"][-1]
        rows = main["仿真"].get("节拍") or []
        sticky = self.sticky_report()["检查"]
        ev = self.evidence_report()["检查"]
        code_ok = False
        detail = ""

        if code == "A01":
            ok = all(sticky[k]["通过"] for k in ("空读粘滞升起", "空读粘滞保持", "空读水位不降", "下溢清除"))
            detail = "空读企图升下溢粘滞、水位守零、保持到清除" if ok else "空读抑制链不完整"
        elif code == "A02":
            ok = all(sticky[k]["通过"] for k in ("满写粘滞升起", "满写粘滞保持", "满写水位不涨", "溢出清除"))
            detail = "满写企图升溢出粘滞、水位守满、保持到清除" if ok else "满写抑制链不完整"
        elif code == "A03":
            ok = any(r["深度档"] == 0 and r["水位"] == 5 for r in rows)
            detail = "五写入队可见" if ok else "未见水位五"
        elif code == "A04":
            ok = any(r["深度档"] == 0 and r["水位"] == 3 for r in rows)
            detail = "半出队回落可见" if ok else "未见水位三"
        elif code == "A05":
            ok = any(r["满"] == "是" and r["水位"] == 8 and r["深度档"] == 0 for r in rows)
            detail = "浅环满态可见" if ok else "未见满态"
        elif code == "A06":
            saw_full = False
            for r in rows:
                if r["深度档"] == 0 and r["满"] == "是":
                    saw_full = True
                if saw_full and r["深度档"] == 0 and r["水位"] == 0 and r["空"] == "是":
                    ok = True
                    break
            detail = "复位清零可见" if ok else "复位后未清零"
        elif code == "A07":
            ok = any(r["深度档"] == 1 and r["水位"] == 10 for r in rows)
            detail = "中环十写入队可见" if ok else "未见中环水位十"
        elif code == "A08":
            ok = bool(main["仿真"].get("通过"))
            detail = main["仿真"].get("日志摘要") or ""
        elif code == "A09":
            ok = any(r["深度档"] == 2 and r["水位"] == 20 for r in rows)
            detail = "深环二十写入队可见" if ok else "未见深环水位二十"
        elif code == "A10":
            ok = any(r["深度档"] == 2 and r["水位"] == 12 for r in rows)
            detail = "深环半出回落可见" if ok else "未见深环水位十二"
        elif code == "A11":
            ok = any(r["满"] == "是" and r["几乎满"] == "是" and r["深度档"] == 0 for r in rows)
            detail = "几乎满线可见" if ok else "未见几乎满"
        elif code == "A12":
            ok = sticky["满态同拍读写不误报"]["通过"] and any(
                r["满"] == "是" and r["水位"] == 8 for r in rows
            )
            detail = "同拍读写后满态守恒且不误报溢出" if ok else "同拍读写口径不符"
        elif code == "A13":
            ok = all(sticky[k]["通过"] for k in ("满写粘滞升起", "满写粘滞保持", "溢出导出"))
            detail = "溢出粘滞保持且前后导出可分" if ok else "溢出粘滞链不完整"
        elif code == "A14":
            ok = all(sticky[k]["通过"] for k in ("空读粘滞升起", "空读粘滞保持", "下溢导出"))
            detail = "下溢粘滞保持且前后导出可分" if ok else "下溢粘滞链不完整"
        elif code == "A15":
            ok = all(sticky[k]["通过"] for k in ("溢出清除", "下溢清除", "溢出导出", "下溢导出"))
            detail = "清除拍旗位落且满/空本身不丢" if ok else "清除前后状态不符"
        elif code == "A16":
            ok = sticky["邻档禁串"]["通过"]
            detail = sticky["邻档禁串"]["实况"]
        elif code == "A17":
            ok = all(ev[k]["通过"] for k in ("绿态粘住后可清除", "绿态下溢粘住后可清除", "红态导出可辨", "红绿时间戳可分"))
            detail = "红态不粘/自熄与绿态粘住可清除均有导出" if ok else "红绿证据不全"
        elif code == "A18":
            ok = all(r["综合"].get("通过") and int(r["综合"].get("锁存告警") or 0) == 0 for r in batch["轮"]) and len(batch["轮"]) >= 8
            detail = "八轮综合均无锁存告警" if ok else "综合八轮未全过或有锁存"
        else:
            ok = bool(main["仿真"].get("通过"))
            detail = "整包仿真口径"

        return {
            "编号": code,
            "标题": meta["标题"],
            "核对通过": bool(ok),
            "说明": detail,
            "轮编号": batch["编号"],
            "耗时毫秒": main["仿真"].get("耗时毫秒"),
            "进程异常": 0,
            "红态判失败": {
                name: (m.get("失败条数") or 0) > 0 for name, m in batch["变异"].items()
            },
        }

    def run_all_drills(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        self.ensure_batch()
        rows = [self.run_drill(d["编号"]) for d in DRILLS]
        ms = (time.perf_counter() - t0) * 1000
        fails = sum(1 for r in rows if not r["核对通过"])
        return {
            "轮编号": self._last_batch["编号"],
            "明细": rows,
            "未过条数": fails,
            "耗时毫秒": round(ms, 2),
            "进程异常合计": self.stats.process_faults,
            "整批通过": fails == 0,
        }
