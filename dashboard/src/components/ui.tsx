import type { ReactNode } from 'react'
import type { ReviewStatus, Severity } from '../lib/api'
import { SEVERITY_STYLE } from '../lib/labels'

// ---------------------------------------------------------------------------------------
// Severity: color + a distinct shape + the word, so it never depends on color alone
// ---------------------------------------------------------------------------------------

export function SeverityTag({ severity }: { severity: Severity }) {
  const s = SEVERITY_STYLE[severity] ?? SEVERITY_STYLE.low
  return (
    <span className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium ${s.cls}`}>
      <span aria-hidden="true" className="text-[10px] leading-none">
        {s.shape}
      </span>
      {s.label}
    </span>
  )
}


// ---------------------------------------------------------------------------------------
// Review status
// ---------------------------------------------------------------------------------------

const STATUS: Record<ReviewStatus, { label: string; cls: string; dot: string; pulse?: boolean }> = {
  queued: { label: 'Waiting', cls: 'text-pencil', dot: 'bg-faint' },
  running: { label: 'Reviewing', cls: 'text-link', dot: 'bg-link', pulse: true },
  done: { label: 'Posted', cls: 'text-good', dot: 'bg-good' },
  failed: { label: 'Failed', cls: 'text-critical', dot: 'bg-critical' },
  superseded: { label: 'Replaced by a newer commit', cls: 'text-pencil', dot: 'bg-rule-strong' },
  skipped: { label: 'Skipped', cls: 'text-pencil', dot: 'bg-rule-strong' },
}

export function StatusBadge({ status }: { status: ReviewStatus | null }) {
  if (!status) return <span className="text-faint">No reviews yet</span>
  const s = STATUS[status] ?? STATUS.queued
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap text-sm ${s.cls}`}>
      <span aria-hidden="true" className={`size-2 rounded-full ${s.dot} ${s.pulse ? 'pulse-dot' : ''}`} />
      {s.label}
    </span>
  )
}


// ---------------------------------------------------------------------------------------
// States
// ---------------------------------------------------------------------------------------

export function Loading({ label = 'Loading' }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 py-10 text-pencil">
      <span aria-hidden="true" className="size-2 rounded-full bg-faint pulse-dot" />
      {label}…
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const message = error instanceof Error ? error.message : 'Something went wrong.'
  return (
    <div role="alert" className="my-6 rounded-md border border-critical/30 bg-critical-wash px-4 py-3 text-sm">
      <p className="font-medium text-critical">Couldn't load this page</p>
      <p className="mt-1 text-ink">{message}</p>
      {onRetry && (
        <button onClick={onRetry} className="mt-2 font-medium text-link underline-offset-2 hover:underline">
          Try again
        </button>
      )}
    </div>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-md border border-dashed border-rule-strong px-5 py-8 text-center">
      <p className="font-medium">{title}</p>
      {children && <div className="mx-auto mt-1 max-w-prose text-sm text-pencil">{children}</div>}
    </div>
  )
}

// ---------------------------------------------------------------------------------------
// Buttons & links
// ---------------------------------------------------------------------------------------

export function ExternalLink({ href, children, className = '' }: { href: string; children: ReactNode; className?: string }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className={`text-link underline-offset-2 hover:underline ${className}`}
    >
      {children}
      <span className="sr-only"> (opens on GitHub)</span>
    </a>
  )
}

// ---------------------------------------------------------------------------------------
// Model text: render `inline code` (the reviewers use Markdown backticks), drop ** bold **
// ---------------------------------------------------------------------------------------

export function ModelText({ text }: { text: string }) {
  const parts = text.replace(/\*\*/g, '').split(/(`[^`]+`)/g)
  return (
    <>
      {parts.map((part, i) =>
        part.startsWith('`') && part.endsWith('`') && part.length > 2 ? (
          <code key={i} className="rounded bg-paper px-1 font-mono text-[0.9em]">
            {part.slice(1, -1)}
          </code>
        ) : (
          part
        ),
      )}
    </>
  )
}

