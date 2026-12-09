import { useCallback, useEffect, useMemo, useState } from 'react'

const tabs = ['队册廊', '水位牌', '入队席', '出队席', '波迹屏', '综合哨', '演阵表', '机况条']

async function api(path, opts) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const t = await res.text()
    throw new Error(t || res.statusText)
  }
  return res.json()
}

function Badge({ ok, text }) {
  return <span className={`badge ${ok ? 'ok' : 'bad'}`}>{text}</span>
}

function Flag({ name, value }) {
  const on = value === '是'
  return (
    <div className={`meter flag ${on ? 'lit' : ''}`}>
      <span className="k">{name}</span>
      <span className={`v ${on ? 'sticky' : 'ok'}`}>{value ?? '-'}</span>
    </div>
  )
}

function LevelGauge({ level, depth = 32 }) {
  const pct = Math.max(0, Math.min(100, ((Number(level) || 0) / depth) * 100))
  return (
    <div className="gauge-wrap">
      <div className="label">水位柱</div>
      <div className="gauge" aria-hidden="true">
        <div className="gauge-fill" style={{ height: `${pct}%` }} />
      </div>
      <div className="gauge-meta">{level ?? '-'} / {depth}</div>
    </div>
  )
}

function RoundStrip({ wave }) {
  const rounds = wave?.轮 || []
  if (!rounds.length) return null
  return (
    <div className="round-strip">
      {rounds.map((r) => (
        <div className={`round ${r.仿真通过 && r.综合通过 && !r.锁存告警 ? 'ok' : 'bad'}`} key={r.相位}>
          <span className="r-k">轮 {r.相位}</span>
          <span className="r-v">
            仿 {r.仿真通过 ? '过' : '未'} · 综 {r.综合通过 ? '过' : '未'} · 锁存 {r.锁存告警}
          </span>
          <span className="r-t">{r.轮时间}</span>
        </div>
      ))}
    </div>
  )
}

export default function App() {
  const [tab, setTab] = useState('队册廊')
  const [busy, setBusy] = useState(false)
  const [flash, setFlash] = useState('')
  const [status, setStatus] = useState(null)
  const [catalog, setCatalog] = useState(null)
  const [level, setLevel] = useState(null)
  const [wave, setWave] = useState(null)
  const [limits, setLimits] = useState(null)
  const [synth, setSynth] = useState(null)
  const [sticky, setSticky] = useState(null)
  const [evidence, setEvidence] = useState(null)
  const [drills, setDrills] = useState([])
  const [drillRows, setDrillRows] = useState([])
  const [exportText, setExportText] = useState('')
  const [batchId, setBatchId] = useState('')

  const depthHint = useMemo(() => {
    const last = (wave?.节拍 || []).slice(-1)[0]
    if (!last) return 32
    if (last.深度档 === 0) return 8
    if (last.深度档 === 1) return 16
    return 32
  }, [wave])

  const refreshStatus = useCallback(async () => {
    setStatus(await api('/api/status'))
  }, [])

  const loadTab = useCallback(
    async (name) => {
      setBusy(true)
      setFlash('')
      try {
        if (name === '机况条' || name === '队册廊') await refreshStatus()
        if (name === '队册廊') setCatalog(await api('/api/catalog'))
        if (name === '水位牌' || name === '入队席' || name === '出队席') {
          const [lv, wv] = await Promise.all([api('/api/level'), api('/api/wave')])
          setLevel(lv)
          setWave(wv)
          setBatchId(wv.轮编号)
        }
        if (name === '波迹屏') {
          const [wv, sk, ev] = await Promise.all([api('/api/wave'), api('/api/sticky'), api('/api/evidence')])
          setWave(wv)
          setSticky(sk)
          setEvidence(ev)
          setBatchId(wv.轮编号)
        }
        if (name === '综合哨') {
          const [lm, sk, wv] = await Promise.all([api('/api/limits'), api('/api/sticky'), api('/api/wave')])
          setLimits(lm.门槛)
          setSticky(sk)
          setWave(wv)
          setBatchId(lm.轮编号 || wv.轮编号)
        }
        if (name === '演阵表') {
          const d = await api('/api/drills')
          setDrills(d.演阵 || [])
        }
      } catch (e) {
        setFlash(String(e.message || e))
      } finally {
        setBusy(false)
      }
    },
    [refreshStatus],
  )

  useEffect(() => {
    loadTab(tab)
  }, [tab, loadTab])

  useEffect(() => {
    refreshStatus().catch(() => {})
  }, [refreshStatus])

  async function pullRounds(r) {
    setLevel({
      水位: r.仿真?.末态水位,
      满: r.仿真?.末态满,
      空: r.仿真?.末态空,
      溢出粘滞: r.仿真?.末态溢出粘滞,
      下溢粘滞: r.仿真?.末态下溢粘滞,
      仿真通过: r.仿真?.通过,
      说明: r.仿真?.日志摘要,
      轮编号: r.批次,
    })
    const [wv, sk, ev, lm] = await Promise.all([
      api('/api/wave'),
      api('/api/sticky'),
      api('/api/evidence'),
      api('/api/limits'),
    ])
    setWave(wv)
    setSticky(sk)
    setEvidence(ev)
    setLimits(lm.门槛)
    setBatchId(r.批次)
  }

  async function runBatch() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/batch/run', { method: 'POST' })
      const main = r.批次?.轮?.slice(-1)[0]
      await pullRounds({ 仿真: main?.仿真, 综合: main?.综合, 批次: r.批次?.编号 })
      setSynth(main?.综合)
      setFlash(`八轮批次 ${r.批次?.编号} · ${r.批次?.耗时毫秒} ms · 主轮仿真${main?.仿真?.通过 ? '过' : '未过'}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runSynth() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/synth/run', { method: 'POST' })
      setSynth(r.综合)
      await pullRounds({ 仿真: r.仿真, 综合: r.综合, 批次: r.批次 })
      setFlash(r.综合?.通过 ? `综合通过 · 锁存告警 ${r.综合?.锁存告警} · 轮 ${r.批次}` : r.综合?.说明)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runDrill(code) {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/drill/run', {
        method: 'POST',
        body: JSON.stringify({ 编号: code }),
      })
      setDrillRows((prev) => [r.结果, ...prev].slice(0, 20))
      setLimits(r.门槛)
      setBatchId(r.结果?.轮编号)
      setFlash(`${r.结果.标题} · ${r.结果.核对通过 ? '核对通过' : '未过'} · 轮 ${r.结果.轮编号}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runAllDrills() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/drill/run-all', { method: 'POST' })
      setDrillRows(r.明细 || [])
      setLimits(r.门槛)
      setBatchId(r.轮编号)
      setFlash(`整批演阵 · 未过 ${r.未过条数} · 耗时 ${r.耗时毫秒} ms · 轮 ${r.轮编号}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function exportSummary() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/export/summary')
      setExportText(r.正文 || '')
      setBatchId(r.轮编号)
      setFlash(`摘要已导出 · 轮 ${r.轮编号} · ${r.整包通过 ? '门闩全过' : '仍有门未过'}`)
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  const headCopy = {
    队册廊: '三套环深入册。粘滞旗位按档独立保存，邻档扰动不串。',
    水位牌: '满、空、水位与溢出/下溢粘滞。取主轮清除前快照，清除后另列同轮对照。',
    入队席: '写口激励看水位是否抬升；满时不得再涨，满写企图须升溢出粘滞。',
    出队席: '读口激励看水位是否回落；空时不得再降，空读企图须升下溢粘滞。',
    波迹屏: '主轮节拍与导出事件。犯规段、旗位、导出时间戳同轮可对读。',
    综合哨: '八轮综合夹在各清除拍前后；锁存告警须为零，红态证据须判失败。',
    演阵表: '粘滞、清除、邻档与红绿证据演阵。跑完再回综合哨核对同轮门闩。',
    机况条: '服务计数与工具链就绪。八轮批次内仿真与综合同轮记录。',
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand-mark">
          <h1>环队</h1>
          <span>同步环形队列观测台 · 粘滞溢出/下溢</span>
        </div>
        <div className="live-chips">
          {batchId && <span className="chip">轮 {batchId}</span>}
          <span className={`chip ${status?.仿真器就绪 ? 'on' : 'off'}`}>
            仿真器 {status?.仿真器就绪 ? '就绪' : '未就绪'}
          </span>
          <span className={`chip ${status?.综合器就绪 ? 'on' : 'off'}`}>
            综合器 {status?.综合器就绪 ? '就绪' : '未就绪'}
          </span>
          <span className="chip">仿真 {status?.仿真次数 ?? 0}</span>
          <span className="chip">综合 {status?.综合次数 ?? 0}</span>
        </div>
      </header>

      <div className="workspace">
        <nav className="rail" aria-label="观测面">
          {tabs.map((name) => (
            <button
              key={name}
              type="button"
              className={tab === name ? 'on' : ''}
              onClick={() => setTab(name)}
            >
              {name}
            </button>
          ))}
        </nav>

        <main className="stage">
          <div className="stage-head">
            <div>
              <h2>{tab}</h2>
              <p>{headCopy[tab]}</p>
            </div>
            <div className="ops">
              {(tab === '水位牌' || tab === '入队席' || tab === '出队席' || tab === '波迹屏' || tab === '综合哨') && (
                <button className="btn" disabled={busy} onClick={runBatch}>跑八轮批次</button>
              )}
              {tab === '综合哨' && (
                <button className="btn ghost" disabled={busy} onClick={runSynth}>主轮综合</button>
              )}
              {(tab === '波迹屏' || tab === '综合哨') && (
                <button className="btn ghost" disabled={busy} onClick={exportSummary}>导出队况摘要</button>
              )}
              {tab === '演阵表' && (
                <button className="btn" disabled={busy} onClick={runAllDrills}>跑全部演阵</button>
              )}
              <button className="btn ghost" disabled={busy} onClick={() => loadTab(tab)}>刷新本面</button>
            </div>
          </div>

          {tab === '队册廊' && (
            <div className="slot-grid">
              {(catalog?.实例 || []).map((p) => (
                <article className="slot" key={p.编号}>
                  <span className="code">{p.编号}</span>
                  <strong>{p.队名}</strong>
                  <dl>
                    <dt>深度</dt><dd>{p.深度}</dd>
                    <dt>位宽</dt><dd>{p.位宽}</dd>
                    <dt>几乎满线</dt><dd>{p.几乎满线}</dd>
                    <dt>几乎空线</dt><dd>{p.几乎空线}</dd>
                  </dl>
                  <p className="note">{p.说明}</p>
                </article>
              ))}
            </div>
          )}

          {(tab === '水位牌' || tab === '入队席' || tab === '出队席') && (
            <div className="layout-split">
              <LevelGauge level={level?.水位} depth={depthHint} />
              <div>
                <div className="meter-row">
                  <div className="meter">
                    <span className="k">水位</span>
                    <span className="v">{level?.水位 ?? '-'}</span>
                  </div>
                  <div className="meter">
                    <span className="k">{tab === '出队席' ? '空' : '满'}</span>
                    <span className="v">{tab === '出队席' ? (level?.空 ?? '-') : (level?.满 ?? '-')}</span>
                  </div>
                  <div className="meter">
                    <span className="k">仿真</span>
                    <span className={`v ${level?.仿真通过 ? 'ok' : 'bad'}`}>
                      {level?.仿真通过 ? '通过' : '未过/未知'}
                    </span>
                  </div>
                </div>
                <div className="meter-row">
                  <Flag name="溢出粘滞（满写犯规）" value={level?.溢出粘滞} />
                  <Flag name="下溢粘滞（空读犯规）" value={level?.下溢粘滞} />
                  <div className="meter">
                    <span className="k">快照</span>
                    <span className="v small">{level?.快照标记 || '-'} · {level?.快照时间 || '-'}</span>
                  </div>
                </div>
                {level?.清除后 && (
                  <div className="meter-row">
                    <div className="meter">
                      <span className="k">清除后·满</span>
                      <span className="v">{level.清除后.满 ?? '-'}</span>
                    </div>
                    <div className="meter">
                      <span className="k">清除后·水位</span>
                      <span className="v">{level.清除后.水位 ?? '-'}</span>
                    </div>
                    <div className="meter">
                      <span className="k">清除后·旗位</span>
                      <span className={`v ${level.清除后.溢出粘滞 === '否' ? 'ok' : 'bad'}`}>
                        {level.清除后.溢出粘滞 ?? '-'} · {level.清除后.快照时间}
                      </span>
                    </div>
                  </div>
                )}
                <p className="note">
                  {tab === '入队席' && '满时写口不得抬水位；满写企图须升溢出粘滞，保持到显式清除。'}
                  {tab === '出队席' && '空时读口不得下水；空读企图须升下溢粘滞，保持到显式清除。'}
                  {tab === '水位牌' && (level?.说明 || '尚未跑批次时，打开本面会自动取同轮水位。')}
                </p>
              </div>
            </div>
          )}

          {tab === '波迹屏' && (
            <>
              <p className="note">
                轮 {wave?.轮编号} · {wave?.轮时间} · {wave?.摘要}（节拍与导出取主轮，可对读）
              </p>
              <RoundStrip wave={wave} />
              {sticky && (
                <div className="wave-board" style={{ marginBottom: '0.85rem' }}>
                  <table>
                    <thead>
                      <tr><th>粘滞检查</th><th>结果</th><th>实况</th></tr>
                    </thead>
                    <tbody>
                      {Object.entries(sticky.检查 || {}).map(([k, v]) => (
                        <tr key={k}>
                          <td>{k}</td>
                          <td><Badge ok={!!v.通过} text={v.通过 ? '过' : '未过'} /></td>
                          <td className="wrap">{v.实况}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="wave-board">
                <table>
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>节拍</th>
                      <th>深度档</th>
                      <th>写</th>
                      <th>读</th>
                      <th>满</th>
                      <th>空</th>
                      <th>水位</th>
                      <th>溢出粘滞</th>
                      <th>下溢粘滞</th>
                      <th>清溢</th>
                      <th>清下</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(wave?.节拍 || []).slice(-90).map((r) => {
                      const risk =
                        (r.溢出粘滞 === '是' && r.写使能 === '是' && r.满 === '是') ||
                        (r.下溢粘滞 === '是' && r.读使能 === '是' && r.空 === '是')
                      return (
                        <tr key={`${r.仿真时间}-${r.节拍}`} className={risk ? 'risk' : ''}>
                          <td>{r.仿真时间}</td>
                          <td>{r.节拍}</td>
                          <td>{r.深度档}</td>
                          <td>{r.写使能}</td>
                          <td>{r.读使能}</td>
                          <td>{r.满}</td>
                          <td>{r.空}</td>
                          <td>{r.水位}</td>
                          <td className={r.溢出粘滞 === '是' ? 'flag-on' : ''}>{r.溢出粘滞}</td>
                          <td className={r.下溢粘滞 === '是' ? 'flag-on' : ''}>{r.下溢粘滞}</td>
                          <td>{r.溢出清除}</td>
                          <td>{r.下溢清除}</td>
                        </tr>
                      )
                    })}
                    {!(wave?.节拍 || []).length && (
                      <tr><td colSpan={12}>尚未跑批次，或节拍为空。</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
              {evidence && (
                <table className="plain-table" style={{ marginTop: '0.85rem' }}>
                  <thead>
                    <tr><th>导出证据</th><th>结果</th><th>实况</th></tr>
                  </thead>
                  <tbody>
                    {Object.entries(evidence.检查 || {}).map(([k, v]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td><Badge ok={!!v.通过} text={v.通过 ? '过' : '未过'} /></td>
                        <td>{v.实况}</td>
                      </tr>
                    ))}
                    {(evidence.绿态?.导出 || []).map((e) => (
                      <tr key={`g-${e.序号}`}>
                        <td className="note">绿 · {e.标记}</td>
                        <td>t={e.仿真时间}</td>
                        <td>溢出粘滞={e.溢出粘滞} · 下溢粘滞={e.下溢粘滞} · 满={e.满} · 空={e.空} · 水位={e.水位}</td>
                      </tr>
                    ))}
                    {Object.entries(evidence.红态 || {}).map(([name, info]) =>
                      (info.导出 || []).slice(0, 4).map((e) => (
                        <tr key={`r-${name}-${e.序号}`} className="risk-row">
                          <td className="note">红 · {name}</td>
                          <td>t={e.仿真时间}</td>
                          <td>溢出粘滞={e.溢出粘滞} · 下溢粘滞={e.下溢粘滞} · 满={e.满} · 空={e.空} · 水位={e.水位}</td>
                        </tr>
                      )),
                    )}
                  </tbody>
                </table>
              )}
              {exportText && <div className="export-box">{exportText}</div>}
            </>
          )}

          {tab === '综合哨' && (
            <>
              <RoundStrip wave={wave} />
              {synth && (
                <div className="meter-row">
                  <div className="meter">
                    <span className="k">锁存告警（主轮）</span>
                    <span className={`v ${synth.锁存告警 ? 'bad' : 'ok'}`}>{synth.锁存告警}</span>
                  </div>
                  <div className="meter">
                    <span className="k">综合耗时（主轮）</span>
                    <span className="v">{synth.耗时毫秒} ms</span>
                  </div>
                  <div className="meter">
                    <span className="k">轮编号</span>
                    <span className="v small">{batchId || '-'}</span>
                  </div>
                </div>
              )}
              {sticky && (
                <table className="plain-table" style={{ marginBottom: '0.85rem' }}>
                  <thead>
                    <tr><th>粘滞检查</th><th>结果</th><th>实况</th></tr>
                  </thead>
                  <tbody>
                    {Object.entries(sticky.检查 || {}).map(([k, v]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td><Badge ok={!!v.通过} text={v.通过 ? '过' : '未过'} /></td>
                        <td>{v.实况}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {evidence && (
                <table className="plain-table" style={{ marginBottom: '0.85rem' }}>
                  <thead>
                    <tr><th>红绿证据</th><th>结果</th><th>实况</th></tr>
                  </thead>
                  <tbody>
                    {Object.entries(evidence.检查 || {}).map(([k, v]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td><Badge ok={!!v.通过} text={v.通过 ? '过' : '未过'} /></td>
                        <td>{v.实况}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <table className="plain-table">
                <thead>
                  <tr>
                    <th>门闩</th>
                    <th>结果</th>
                    <th>说明</th>
                  </tr>
                </thead>
                <tbody>
                  {limits &&
                    Object.entries(limits).map(([k, g]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td><Badge ok={!!g.通过} text={g.通过 ? '通过' : '未过'} /></td>
                        <td>{g.说明}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
              {exportText && <div className="export-box">{exportText}</div>}
            </>
          )}

          {tab === '演阵表' && (
            <div className="twin">
              <table className="plain-table">
                <thead>
                  <tr>
                    <th>编号</th>
                    <th>标题</th>
                    <th>期望</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {drills.map((d) => (
                    <tr key={d.编号}>
                      <td>{d.编号}</td>
                      <td>
                        <div>{d.标题}</div>
                        <div className="note">{d.说明}</div>
                      </td>
                      <td>{d.期望}</td>
                      <td>
                        <button className="btn ghost" disabled={busy} onClick={() => runDrill(d.编号)}>
                          跑演阵
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div>
                <h2 style={{ margin: '0 0 0.55rem', fontSize: '1.1rem' }}>最近结果</h2>
                {!drillRows.length && <p className="note">尚未跑演阵。</p>}
                <table className="plain-table">
                  <thead>
                    <tr>
                      <th>编号</th>
                      <th>结果</th>
                      <th>说明</th>
                      <th>轮</th>
                    </tr>
                  </thead>
                  <tbody>
                    {drillRows.map((r, i) => (
                      <tr key={`${r.编号}-${i}`}>
                        <td>{r.编号}</td>
                        <td><Badge ok={!!r.核对通过} text={r.核对通过 ? '通过' : '未过'} /></td>
                        <td>{r.说明}</td>
                        <td className="note">{r.轮编号}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab === '机况条' && status && (
            <div className="meter-row">
              <div className="meter"><span className="k">仿真次数</span><span className="v">{status.仿真次数}</span></div>
              <div className="meter"><span className="k">综合次数</span><span className="v">{status.综合次数}</span></div>
              <div className="meter"><span className="k">演阵次数</span><span className="v">{status.演阵次数}</span></div>
              <div className="meter"><span className="k">进程异常</span><span className="v">{status.进程异常}</span></div>
              <div className="meter">
                <span className="k">仿真器</span>
                <span className={`v ${status.仿真器就绪 ? 'ok' : 'bad'}`}>
                  {status.仿真器就绪 ? '就绪' : '未就绪'}
                </span>
              </div>
              <div className="meter">
                <span className="k">综合器</span>
                <span className={`v ${status.综合器就绪 ? 'ok' : 'bad'}`}>
                  {status.综合器就绪 ? '就绪' : '未就绪'}
                </span>
              </div>
              <div className="meter">
                <span className="k">当前轮</span>
                <span className="v small">{status.轮编号 || '-'}</span>
              </div>
            </div>
          )}

          {flash && <p className="flash">{flash}</p>}
        </main>
      </div>
    </div>
  )
}
