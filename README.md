# 环队 · 同步环形队列观测台（粘滞溢出/下溢）

## 语义

- `full` / `empty` / 水位 是**状态本身**，粘滞旗位**不替代**它们。
- 满态纯写企图（无同拍读出腾位）→ 升起 `ovf_sticky`；空态读企图 → 升起 `unf_sticky`。
- 旗位一旦升起即保持，只能由显式清除脉冲熄灭；清除前任何合法读写都不得熄旗。
- 清除脉冲按深度档隔离，只清当前选中档；邻档五写入队与邻档清除不得清掉本档未清除的粘滞。
- 满写不涨水位、空读不降水位；满态同拍读写属合法出入，不误报溢出。

## 结构

| 路径 | 说明 |
| --- | --- |
| `rtl/ring_fifo.v` | 单档环队 + 粘滞位 + 显式清除 |
| `rtl/ring_fifo_top.v` | 8/16/32 三档封装，清除按档路由 |
| `tb/tb_ring_fifo.v` | 分段演阵，`-Ptb_ring_fifo.PHASE=1..8`，八轮共用同一套犯规/清除场景 |
| `tb/mutants/` | 红态变体：只闪一拍 / 合法读写自熄 / 满空冒充 |
| `backend/app/workspace.py` | 八轮批次（每轮仿真 + 综合，同轮时间戳）、粘滞独立推导、红绿证据、门闩 |
| `synth/check_latches.ys` | yosys 锁存硬断言（`select -assert-none` 真单元） |

## 门闩

进程异常=0、八轮仿真对拍全过、八轮综合锁存告警=0、耗时守机况上限、
满写抑制、空读抑制、粘滞保持、邻档禁串、红绿证据、同轮对读。

其中「粘滞保持」与红绿证据不信任测试台 PASS，而是由后端从节拍表与 `EXPORT` 事件独立推导；
三个红态变体必须被判失败，绿态必须清除前后导出可分且时间戳不同。

## 本地运行

```bash
# 后端（需 iverilog、yosys）
cd backend
uvicorn app.main:app --host 0.0.0.0 --port 13020

# 前端
cd frontend
npm install && npm run dev
```

容器：`docker compose up --build`（后端镜像内已装 iverilog/yosys）。

## 测试

```bash
cd backend
python -m pytest tests -q
```

`tests/test_red_negative.py` 会把正式 `rtl/ring_fifo.v` 临时换成红态变体，
确认门闩与红绿证据全部转红后才恢复——防止「用满信号文案冒充溢出粘滞」与
「清除前旗已自行熄灭却报通过」两类负例蒙混过关。
