import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Unauthorized, call, token, type Inbox } from './api'
import { CustomerPage } from './Customer'
import { DashboardPage } from './Dashboard'
import { ActivityPage, InboxPage, InvoicesPage, SettingsPage } from './Pages'
import { PhonePage } from './Phone'

/** Loads data, and again after `reload()`. */
export function useData<T>(path: string) {
  const [state, set] = useState<{ data?: T; error?: string }>({})
  const reload = useCallback(() => {
    call<T>(path).then((data) => set({ data }), (e: Error) => {
      if (e instanceof Unauthorized) window.dispatchEvent(new Event('signed-out'))
      set((s) => ({ ...s, error: e.message }))
    })
  }, [path])
  useEffect(() => { set({}); reload() }, [reload])
  return { ...state, reload }
}

export function Loaded<T>({ from, children }: { from: { data?: T; error?: string }; children: (data: T) => ReactNode }) {
  if (from.data !== undefined) return <>{from.error && <p className="error" role="alert">{from.error}</p>}{children(from.data)}</>
  return from.error ? <p className="error" role="alert">{from.error}</p> : <p className="quiet">Loading…</p>
}

const PAGES = [['', 'Overview'], ['invoices', 'Invoices'], ['questions', 'Questions'], ['activity', 'Activity'], ['settings', 'Settings']] as const

export function App() {
  const [route, setRoute] = useState(location.hash.slice(2))
  const [signedIn, setSignedIn] = useState(!!token.get())
  const [waiting, setWaiting] = useState(0)
  const [local, setLocal] = useState(false)
  useEffect(() => {
    const go = () => { setRoute(location.hash.slice(2)); scrollTo(0, 0) }
    const out = () => { token.clear(); setSignedIn(false) }
    addEventListener('hashchange', go)
    addEventListener('signed-out', out)
    return () => { removeEventListener('hashchange', go); removeEventListener('signed-out', out) }
  }, [])
  useEffect(() => {
    if (!signedIn) return
    call<Inbox>('/api/inbox').then((i) => setWaiting(i.approvals.length + i.reviews.length), () => {})
    fetch('/dev/state').then((r) => setLocal(r.ok && !!r.headers.get('content-type')?.includes('json')), () => {})
  }, [route, signedIn])
  if (!signedIn) return <SignIn onDone={() => setSignedIn(true)} />
  const [page, id] = route.split('/')
  return (
    <>
      <header>
        <a className="brand" href="#/">Birr Collect</a>
        <nav>
          {[...PAGES, ...(local ? [['phone', 'Test phones'] as const] : [])].map(([key, label]) => (
            <a key={key} href={`#/${key}`} aria-current={page === key ? 'page' : undefined}>
              {label}{key === 'questions' && waiting > 0 && <span className="count" aria-label={`${waiting} waiting`}>{waiting}</span>}
            </a>
          ))}
        </nav>
      </header>
      <main>
        {page === '' ? <DashboardPage /> : page === 'invoices' ? <InvoicesPage /> : page === 'questions' ? <InboxPage onChange={setWaiting} />
          : page === 'activity' ? <ActivityPage /> : page === 'settings' ? <SettingsPage /> : page === 'customer' && id ? <CustomerPage key={id} id={id} />
          : page === 'phone' ? <PhonePage /> : <p>That page doesn't exist. <a href="#/">Go to the overview</a></p>}
      </main>
    </>
  )
}

function SignIn({ onDone }: { onDone: () => void }) {
  const [error, setError] = useState('')
  return (
    <form className="signin" onSubmit={(e) => {
      e.preventDefault()
      token.set(String(new FormData(e.currentTarget).get('token')).trim())
      call('/api/inbox').then(onDone, (err: Error) => { token.clear(); setError(err instanceof Unauthorized ? "That token isn't right." : err.message) })
    }}>
      <h1>Birr Collect</h1>
      <label htmlFor="token">Owner token</label>
      <input id="token" name="token" type="password" autoComplete="current-password" required autoFocus />
      <button>Sign in</button>
      {error && <p className="error" role="alert">{error}</p>}
      <p className="quiet">This is OWNER_API_TOKEN from the server's .env file. On a local server without one it is <code>local-owner-token</code>.</p>
    </form>
  )
}
