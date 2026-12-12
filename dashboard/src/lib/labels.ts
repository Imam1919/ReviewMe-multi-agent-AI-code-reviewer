import type { ReviewStatus, Severity } from './api'

// Shared labels and style lookups. Kept out of component files so React Fast Refresh works.

export const SEVERITIES: Severity[] = ['critical', 'high', 'medium', 'low']

export const SEVERITY_STYLE: Record<Severity, { label: string; shape: string; cls: string; bar: string }> = {
  critical: { label: 'Critical', shape: '◆', cls: 'text-critical bg-critical-wash', bar: 'bg-critical' },
  high: { label: 'High', shape: '▲', cls: 'text-high bg-high-wash', bar: 'bg-high' },
  medium: { label: 'Medium', shape: '●', cls: 'text-medium bg-medium-wash', bar: 'bg-medium' },
  low: { label: 'Low', shape: '○', cls: 'text-low bg-low-wash', bar: 'bg-low' },
}

export function severityBar(s: Severity): string {
  return SEVERITY_STYLE[s]?.bar ?? 'bg-low'
}

export function severityLabel(s: Severity): string {
  return SEVERITY_STYLE[s]?.label ?? s
}

export function isActive(status: ReviewStatus): boolean {
  return status === 'queued' || status === 'running'
}

/** Multi-line or code-shaped suggestions get a code block; plain advice stays prose. */
export function looksLikeCode(text: string): boolean {
  const t = text.trim()
  if (t.includes('\n') || t.startsWith('```')) return true
  return /^(if|for|def|return|import|from|const|let|await|async|with|try|SELECT|[\w.]+\()/.test(t) && !/\.\s+[A-Z]/.test(t)
}

const REVIEWER_NAMES: Record<string, string> = {
  security: 'Security reviewer',
  style: 'Style & performance reviewer',
  generalist: 'Single reviewer (baseline)',
}

export function reviewerTitle(key: string): string {
  return REVIEWER_NAMES[key] ?? key
}

/** "security+style" -> "Security + Style & performance" */
export function reviewerName(key: string): string {
  return key
    .split('+')
    .map((k) => REVIEWER_NAMES[k]?.replace(' reviewer', '') ?? k)
    .join(' + ')
}

export const buttonPrimary =
  'inline-flex items-center justify-center gap-2 rounded-md bg-ink px-4 py-2 text-sm font-medium text-paper ' +
  'hover:bg-ink/90 disabled:cursor-not-allowed disabled:opacity-50'

export const buttonQuiet =
  'inline-flex items-center justify-center gap-2 rounded-md border border-rule-strong bg-surface px-3 py-1.5 ' +
  'text-sm font-medium text-ink hover:border-ink disabled:cursor-not-allowed disabled:opacity-50'
