import { useState } from 'react'
import { Loaded, useData } from './App'
import { birr, call, moment, type Action, type CustomerDetail, type Json } from './api'
import { RiskTag } from './Dashboard'

const TITLES: Record<string, string> = {
  classify_reply: 'Read a reply', record_promise: 'Saved a promise', propose_payment_plan: 'Drafted a payment plan', create_payment_link: 'Made a pay link', flag_dispute: 'Flagged a dispute',
  schedule_followup: 'Scheduled a follow-up', send_reminder: 'Sent a reminder', extract_invoice: 'Drafted an invoice', waive_or_discount: 'Drafted a discount', apply_payment: 'Applied a payment',
  match_payment: 'Looked for the payer', undo_payment: 'Undid a payment', review_answer: 'You answered a payment question', thank_customer: 'Thanked the customer', reply: 'Replied',
  check_promise: 'Checked a promise', ask_owner_to_call: 'Asked you to call', rescore: 'Risk changed', approve_plan: 'You approved a plan', decline_plan: 'You declined a plan', edit_plan: 'You edited a plan',
  stop_messages: 'Customer turned messages off', start_messages: 'Customer turned messages on', connect_telegram: 'Connected Telegram', create_invoice: 'You added an invoice', change_policy: 'You changed the settings',
  invoice_draft_approved: 'You confirmed an invoice', invoice_draft_declined: 'You discarded an invoice', waiver_approved: 'You approved a discount', waiver_declined: 'You declined a discount',
  resolve_dispute: 'You resolved a dispute', model_error: 'The model failed', unknown_tool: 'The model asked for an unknown tool',
}
const str = (x: unknown) => (typeof x === 'string' ? x : '')
const num = (x: unknown) => (typeof x === 'number' ? x : 0)
const list = (x: unknown) => (Array.isArray(x) ? (x as Json[]) : [])

/** One line on what happened, from the recorded input and output. */
function gist({ tool, input: i, output: o }: Action): string {
  if (o.refused) return `Refused: ${str(o.refused)}`
  switch (tool) {
    case 'classify_reply': return `${str(o.intent).replace('_', ' ')} (${str(o.language)})`
    case 'record_promise': return list(o.promises).map((p) => `${str(p.amount)} birr on ${str(p.date)} for ${str(p.code)}`).join(', ')
    case 'send_reminder': case 'reply': return str(o.text)
    case 'match_payment': return `${birr(num(i.amount))} birr from ${str(i.payer) || 'an unnamed payer'}: ` + ({ auto: str(list(o.candidates)[0]?.customer) + ', ' + ((list(o.candidates)[0]?.reasons as string[]) ?? []).join(', '), ask_owner: 'not sure, asked you', own_transfer: 'your own money' }[str(o.result)] ?? '')
    case 'apply_payment': return list(o.allocations).map((a) => `${birr(num(a.amount))} birr to ${str(a.code)}${a.installment ? `, payment ${num(a.installment)}` : ''}`).concat(num(o.credit) ? [`${birr(num(o.credit))} birr kept as credit`] : []).join('; ')
    case 'undo_payment': return `${birr(num(i.amount))} birr taken back off`
    case 'check_promise': return `${str(i.code)}: ${birr(num(o.paid))} of ${birr(num(i.promised))} birr came, ${str(o.status).replace('_', ' ')}`
    case 'rescore': return `${str(i.was)} → ${str(o.band)} (${num(o.score)}): ${((o.reasons as string[]) ?? []).join(' · ')}`
    case 'ask_owner_to_call': return i.days_late ? `${num(i.days_late)} days late on ${str(i.code)}` : `${num(i.broken_30d)} broken promises in 30 days`
    case 'flag_dispute': return str(i.reason)
    default: return str(o.message)
  }
}

export function Timeline({ actions, onUndo, withCustomer }: { actions: Action[]; onUndo?: (id: string) => void; withCustomer?: boolean }) {
  return (
    <ol className="timeline">{actions.map((a) => (
      <li key={a.id} className={a.output.refused ? 'refused' : ''}>
        <time dateTime={a.created_at}>{moment(a.created_at)}</time>
        <div>
          <strong>{TITLES[a.tool] ?? a.tool}</strong>{withCustomer && a.customer && <> · <a href={`#/customer/${a.customer_id}`}>{a.customer}</a></>}{a.code && <span className="quiet"> {a.code}</span>}
          <p>{gist(a)}</p>
          <details><summary>Record</summary>
            <p className="quiet">Event: {a.event} · Decided by: {a.prompt_version === 'code' ? 'code' : a.prompt_version} · Run {a.run_id.slice(0, 8)}{a.approval_id && ` · Approval ${a.approval_id.slice(0, 8)}`}</p>
            <pre>{JSON.stringify({ input: a.input, output: a.output }, null, 2)}</pre></details>
        </div>
        {a.can_undo && onUndo && a.payment_event_id && <button className="plain" onClick={() => onUndo(a.payment_event_id!)}>Undo</button>}
      </li>
    ))}</ol>
  )
}

export function CustomerPage({ id }: { id: string }) {
  const from = useData<CustomerDetail>(`/api/customers/${id}`)
  const [note, setNote] = useState('')
  const undo = (event: string) => call<{ message: string }>(`/api/payments/${event}/undo`, 'POST').then((r) => { setNote(r.message); from.reload() }, (e: Error) => setNote(e.message))
  return <Loaded from={from}>{(u) => (
    <>
      <p><a href="#/">Overview</a></p>
      <h1>{u.name}</h1>
      <p><RiskTag band={u.risk_band} score={u.risk_score} /> {u.risk_reasons.join(' · ')}</p>
      <p className="quiet">{[u.contact_name, u.phone, u.email, u.on_telegram ? 'on Telegram' : 'not on Telegram yet', u.opted_out && 'messages off (they wrote STOP)', u.credit > 0 && `${birr(u.credit)} birr credit`].filter(Boolean).join(' · ')}</p>
      {u.aliases.length > 0 && <p className="quiet">Also pays as: {u.aliases.map((a) => (a.kind === 'name' ? a.value : `${a.kind === 'phone_last4' ? 'phone' : 'account'} …${a.value}`)).join(', ')}</p>}
      {note && <p role="status" className="note">{note}</p>}
      <div className="columns">
        <section><h2>What happened and why</h2>{u.timeline.length ? <Timeline actions={u.timeline} onUndo={undo} /> : <p className="quiet">Nothing yet.</p>}</section>
        <section><h2>Messages</h2>{u.messages.length === 0 && <p className="quiet">No messages yet.</p>}
          <ol className="chat">{u.messages.map((m) => (
            <li key={m.id} className={m.direction}><p>{m.text}</p><small>{moment(m.created_at)}{m.status === 'queued' && ' · waiting for 8:00'}{m.status === 'dropped' && ` · not sent (${m.status_reason})`}{m.status === 'failed' && ' · failed'}</small></li>
          ))}</ol></section>
      </div>
    </>
  )}</Loaded>
}
