import { useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { api, type Me } from '../lib/api'

export function Layout({ me, children }: { me: Me; children: ReactNode }) {
  const qc = useQueryClient()

  async function signOut() {
    await api.logout()
    qc.clear()
    window.location.assign('/')
  }

  return (
    <div className="min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-3">
        Skip to content
      </a>
      <header className="border-b border-rule bg-surface">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-5 py-3">
          <Link to="/" className="flex items-center gap-2 font-mono text-[15px] font-medium tracking-tight">
            <img src="/favicon.svg" alt="" className="size-6" />
            reviewbot
          </Link>
          <div className="flex items-center gap-3 text-sm">
            {me.all_access && (
              <span className="rounded bg-highlight px-1.5 py-0.5 text-xs font-medium" title="AUTH_MODE=dev">
                Local dev mode
              </span>
            )}
            {me.avatar_url ? (
              <img src={me.avatar_url} alt="" className="size-7 rounded-full border border-rule" />
            ) : null}
            <span className="hidden text-pencil sm:inline">{me.name || me.login}</span>
            <button onClick={signOut} className="text-pencil underline-offset-2 hover:text-ink hover:underline">
              Sign out
            </button>
          </div>
        </div>
      </header>
      <main id="main" className="mx-auto max-w-6xl px-5 pb-16 pt-8">
        {children}
      </main>
    </div>
  )
}

export function Breadcrumbs({ items }: { items: { label: string; to?: string }[] }) {
  return (
    <nav aria-label="Breadcrumb" className="mb-2 text-sm text-pencil">
      <ol className="flex flex-wrap items-center gap-1.5">
        {items.map((item, i) => (
          <li key={i} className="flex items-center gap-1.5">
            {i > 0 && <span aria-hidden="true" className="text-faint">/</span>}
            {item.to ? (
              <Link to={item.to} className="underline-offset-2 hover:text-ink hover:underline">
                {item.label}
              </Link>
            ) : (
              <span aria-current="page" className="text-ink">
                {item.label}
              </span>
            )}
          </li>
        ))}
      </ol>
    </nav>
  )
}
