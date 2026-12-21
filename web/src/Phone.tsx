import { useCallback, useEffect, useRef, useState } from 'react'
import { moment } from './api'

type Msg = { id: string; chat_id: number; direction: 'in' | 'out'; text: string; buttons: [string, string][][] | null; created_at: string }
type State = { chats: { chat_id: number; name: string }[]; messages: Msg[]; now: string }
const post = (path: string, body: unknown = {}) => fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

/** Local only: be the owner and a customer without a Telegram bot. */
export function PhonePage() {
  const [s, set] = useState<State>()
  const [customer, setCustomer] = useState<number>()
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => fetch('/dev/state').then((r) => r.json()).then(set), [])
  useEffect(() => { void load() }, [load])
  if (!s?.chats.length) return <p className="quiet">No chats yet.</p>
  const act = async (go: () => Promise<unknown>) => { setBusy(true); try { await go(); await load() } finally { setBusy(false) } }
  const [owner, ...customers] = s.chats
  const other = customers.find((c) => c.chat_id === customer) ?? customers[0]
  const jump = (hours: number) => act(async () => { await post('/dev/clock', { now: new Date(Date.parse(s.now) + hours * 3600e3).toISOString() }); await post('/dev/tick') })
  return (
    <>
      <h1>Test phones</h1>
      <p className="quiet">Stands in for Telegram on this computer. It is {moment(s.now)} for the agent.</p>
      <div className="choices">
        <button className="plain" disabled={busy} onClick={() => act(() => post('/dev/tick'))}>Run the scheduler</button>
        <button className="plain" disabled={busy} onClick={() => jump(1)}>One hour later</button>
        <button className="plain" disabled={busy} onClick={() => jump(24)}>Next day</button>
        <button className="plain" disabled={busy} onClick={() => act(() => post('/dev/clock', { now: null }))}>Real time</button>
        <select aria-label="Customer" value={other?.chat_id} onChange={(e) => setCustomer(Number(e.target.value))}>{customers.map((c) => <option key={c.chat_id} value={c.chat_id}>{c.name}</option>)}</select>
      </div>
      <div className="columns even">{[owner, other].filter(Boolean).map((c) => <Chat key={c.chat_id} chat={c} messages={s.messages.filter((m) => m.chat_id === c.chat_id)} busy={busy} say={(x) => act(() => post('/dev/say', { chat_id: c.chat_id, ...x }))} />)}</div>
    </>
  )
}

function Chat({ chat, messages, busy, say }: { chat: { name: string }; messages: Msg[]; busy: boolean; say: (x: { text?: string; button?: string }) => void }) {
  const end = useRef<HTMLOListElement>(null)
  useEffect(() => { end.current?.scrollTo(0, end.current.scrollHeight) }, [messages.length])
  return (
    <section className="phone">
      <h2>{chat.name}</h2>
      {/* Seen from the phone's side: what they wrote is on the right. */}
      <ol className="chat" ref={end} tabIndex={0}>{messages.map((m) => (
        <li key={m.id} className={m.direction === 'in' ? 'out' : 'in'}><p>{m.text.split(/(https?:\/\/\S+)/).map((t, i) => (i % 2 ? <a key={i} href={t} target="_blank" rel="noreferrer">{t}</a> : t))}</p>
          {m.buttons?.map((row, r) => <div key={r} className="choices">{row.map(([label, data]) => <button key={data} className="plain" disabled={busy} onClick={() => say({ button: data })}>{label}</button>)}</div>)}
          <small>{moment(m.created_at)}</small></li>
      ))}</ol>
      <form onSubmit={(e) => { e.preventDefault(); const f = e.currentTarget; const text = String(new FormData(f).get('text')).trim(); if (text) { say({ text }); f.reset() } }}>
        <input name="text" aria-label={`Write as ${chat.name}`} placeholder="Write a message" autoComplete="off" /><button disabled={busy}>Send</button></form>
    </section>
  )
}
