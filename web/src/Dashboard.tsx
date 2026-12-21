import { useState } from 'react'
import { Loaded, useData } from './App'
import { birr, day, type Band, type Dashboard, type Week } from './api'

export const RiskTag = ({ band, score }: { band: Band; score?: number }) => (
  <span className={`risk ${band}`}><i aria-hidden="true">{{ low: '●', medium: '◆', high: '▲' }[band]}</i>{band}{score !== undefined && ` ${score}`}</span>
)
const percent = (x: number | null) => (x === null ? '–' : `${Math.round(x * 100)}%`)

export function DashboardPage() {
  const from = useData<Dashboard>('/api/dashboard')
  return <Loaded from={from}>{(d) => {
    const overdue = d.aging['0-7'] + d.aging['8-30'] + d.aging['30+']
    return (
      <>
        <h1>{d.business}</h1>
        <section className="headline">
          <div><p className="big">{birr(d.outstanding)} <small>birr owed to you</small></p>
            <p>{overdue ? <>{birr(overdue)} birr of it is overdue: {birr(d.aging['0-7'])} up to a week, {birr(d.aging['8-30'])} up to a month, {birr(d.aging['30+'])} longer.</> : 'Nothing is overdue.'}</p></div>
          <dl>
            <div><dt>Came in, last 7 days</dt><dd>{birr(d.metrics.collected_7d)}</dd></div>
            <div><dt>Days to get paid</dt><dd>{d.metrics.days_to_pay ?? '–'}</dd></div>
            <div><dt>Paid within 7 days of due</dt><dd>{percent(d.metrics.paid_within_7d)}</dd></div>
            <div><dt>Promises kept</dt><dd>{percent(d.metrics.promises_kept)}</dd></div>
            <div><dt>Payment questions this week</dt><dd>{d.metrics.questions_7d}</dd></div>
          </dl>
        </section>
        <div className="columns">
          <Forecast weeks={d.forecast} />
          <section>
            <h2>Promised</h2>
            {d.promises.length === 0 ? <p className="quiet">No open promises.</p> : (
              <table><thead><tr><th>Day</th><th>Customer</th><th className="num">Birr</th></tr></thead>
                <tbody>{d.promises.map((p) => <tr key={p.code}><td>{day(p.promised_on)}</td><td>{p.name} <span className="quiet">{p.code}</span></td><td className="num">{birr(p.amount)}</td></tr>)}</tbody></table>
            )}
          </section>
        </div>
        <section>
          <h2>Customers by risk</h2>
          <div className="scroll"><table>
            <thead><tr><th>Customer</th><th>Risk</th><th>Why</th><th className="num">Owes</th><th className="num">Overdue</th></tr></thead>
            <tbody>{d.risk.map((r) => (
              <tr key={r.id}><td><a href={`#/customer/${r.id}`}>{r.name}</a></td><td><RiskTag band={r.risk_band} score={r.risk_score} /></td><td>{r.risk_reasons.join(' · ')}</td>
                <td className="num">{birr(r.owed)}</td><td className="num">{r.overdue ? birr(r.overdue) : '–'}</td></tr>
            ))}</tbody>
          </table></div>
        </section>
      </>
    )
  }}</Loaded>
}

/** The low figure is part of the expected one, so it is the solid base of each column. */
function Forecast({ weeks }: { weeks: Week[] }) {
  const [at, setAt] = useState<number | null>(null)
  const total = weeks.reduce((s, w) => s + w.expected, 0), low = weeks.reduce((s, w) => s + w.low, 0)
  const top = niceTop(Math.max(...weeks.map((w) => w.expected), 1) / 100)
  const H = 180, pct = (x: number) => (x / 100 / top) * H
  const whole = (x: number) => birr(Math.round(x / 100) * 100)
  return (
    <section>
      <h2>Next four weeks: about {whole(total)} birr, at least {whole(low)}</h2>
      <p className="legend"><span><i style={{ background: 'var(--sure)' }} />Promised or from low-risk customers</span><span><i style={{ background: 'var(--likely)' }} />Also expected</span></p>
      <div className="chart" role="img" aria-label="Expected cash by week; the table below has the figures">
        <div className="ticks" style={{ height: H }}>{[1, 0.5, 0].map((t) => <span key={t} style={{ bottom: t * H }}>{compact(top * t)}</span>)}</div>
        <div className="plot">
          {[1, 0.5, 0].map((t) => <hr key={t} style={{ top: H - t * H }} />)}
          {weeks.map((w, i) => {
            const more = w.expected - w.low
            return (
              <div key={w.from} className="week" tabIndex={0} onMouseEnter={() => setAt(i)} onMouseLeave={() => setAt(null)} onFocus={() => setAt(i)} onBlur={() => setAt(null)}>
                <div className="column" style={{ height: H }}>
                  <b>{w.expected ? compact(w.expected / 100) : ''}</b>
                  {more > 0 && <i className="end" style={{ height: Math.max(pct(more) - 2, 2), background: 'var(--likely)', marginBottom: w.low ? 2 : 0 }} />}
                  {w.low > 0 && <i className={more > 0 ? '' : 'end'} style={{ height: pct(w.low), background: 'var(--sure)' }} />}
                </div>
                <span>{day(w.from)}</span>
                {at === i && <div className="tip" role="status"><strong>{day(w.from)} – {day(w.to)}</strong><br />Expected {whole(w.expected)} birr<br />At least {whole(w.low)} birr</div>}
              </div>
            )
          })}
        </div>
      </div>
      <details><summary>As a table</summary>
        <table><thead><tr><th>Week</th><th className="num">At least</th><th className="num">Expected</th></tr></thead>
          <tbody>{weeks.map((w) => <tr key={w.from}><td>{day(w.from)} – {day(w.to)}</td><td className="num">{whole(w.low)}</td><td className="num">{whole(w.expected)}</td></tr>)}</tbody></table>
      </details>
    </section>
  )
}
const compact = (x: number) => (x >= 10000 ? `${Number((x / 1000).toFixed(1))}K` : Math.round(x).toLocaleString('en-US'))
function niceTop(x: number): number {
  const p = 10 ** Math.floor(Math.log10(x))
  return [1, 2, 4, 5, 6, 8, 10].map((m) => m * p).find((v) => v >= x * 1.08) ?? 20 * p
}
