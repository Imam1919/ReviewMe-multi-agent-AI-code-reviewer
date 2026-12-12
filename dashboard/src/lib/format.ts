// Small, dependency-free formatting helpers.

const rtf = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })

export function timeAgo(iso: string | null, now: Date = new Date()): string {
  if (!iso) return 'never'
  const seconds = Math.round((new Date(iso).getTime() - now.getTime()) / 1000)
  const abs = Math.abs(seconds)
  if (abs < 45) return 'just now'
  if (abs < 3600) return rtf.format(Math.round(seconds / 60), 'minute')
  if (abs < 86400) return rtf.format(Math.round(seconds / 3600), 'hour')
  if (abs < 86400 * 30) return rtf.format(Math.round(seconds / 86400), 'day')
  return new Date(iso).toLocaleDateString('en', { day: 'numeric', month: 'short', year: 'numeric' })
}

export function duration(ms: number | null): string {
  if (ms == null) return '—'
  if (ms < 1000) return `${ms} ms`
  const s = Math.round(ms / 1000)
  if (s < 60) return `${s} s`
  const m = Math.floor(s / 60)
  const rest = s % 60
  return rest ? `${m} min ${rest} s` : `${m} min`
}

export function compact(n: number): string {
  return new Intl.NumberFormat('en', { notation: n >= 10000 ? 'compact' : 'standard' }).format(n)
}

export function percent(part: number, whole: number): string {
  if (!whole) return '—'
  return `${Math.round((part / whole) * 100)}%`
}

export function shortSha(sha: string): string {
  return sha.slice(0, 7)
}

/** "openai/gpt-oss-120b @ https://api.groq.com/openai/v1" -> "openai/gpt-oss-120b (api.groq.com)" */
export function modelLabel(label: string | null): string {
  if (!label) return '—'
  const [model, url] = label.split(' @ ')
  if (!url) return model
  try {
    return `${model} (${new URL(url).host})`
  } catch {
    return model
  }
}

export function prUrl(repo: string, pr: number): string {
  return `https://github.com/${repo}/pull/${pr}`
}

/** GitHub anchors a line in a PR's "Files changed" tab as #diff-<sha256(path)>R<line>. */
export async function lineUrl(repo: string, pr: number, path: string, line: number): Promise<string> {
  const base = `${prUrl(repo, pr)}/files`
  if (!globalThis.crypto?.subtle) return base
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(path))
  const hex = Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, '0')).join('')
  return `${base}#diff-${hex}R${line}`
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString('en')} ${n === 1 ? one : many}`
}
