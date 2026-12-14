// Typed client for the reviewbot dashboard API (FastAPI, same origin).

export type Severity = 'critical' | 'high' | 'medium' | 'low'
export type ReviewStatus = 'queued' | 'running' | 'done' | 'failed' | 'superseded' | 'skipped'

export interface Me {
  login: string
  name: string | null
  avatar_url: string | null
  all_access: boolean
}

export interface AuthConfig {
  mode: 'github' | 'dev'
  login_url: string
}

export interface Repo {
  id: number
  full_name: string
  private: boolean
  enabled: boolean
  account_login: string
  reviews: number
  findings: number
  last_review_at: string | null
  last_status: ReviewStatus | null
}

export interface ReviewSettings {
  reviewers: Record<string, boolean>
  min_severity: Severity
  min_confidence: number
  max_inline_comments: number
  ignore: string[]
  max_lines_per_chunk: number
}

export interface RepoDetail extends Repo {
  settings: ReviewSettings
  overrides: Partial<ReviewSettings>
}

export interface Review {
  id: number
  repository_id: number
  repo_full_name: string
  pr_number: number
  pr_title: string
  pr_author: string
  head_sha: string
  status: ReviewStatus
  mode: string | null
  error: string | null
  attempts: number
  findings: number
  llm_model: string | null
  llm_calls: number
  tokens: number
  duration_ms: number | null
  github_review_url: string | null
  created_at: string
  finished_at: string | null
}

export interface Finding {
  id: number
  path: string
  line: number
  severity: Severity
  category: string
  title: string
  message: string
  suggestion: string | null
  confidence: number
  reviewer: string
  is_inline: boolean
  feedback: -1 | 0 | 1
  feedback_by: string | null
}

export interface ReviewDetail extends Review {
  summary: string | null
  stats: Record<string, unknown> | null
  findings_list: Finding[]
}

export interface ReviewPage {
  items: Review[]
  total: number
}

export interface Stats {
  reviews: number
  reviews_by_status: Partial<Record<ReviewStatus, number>>
  findings: number
  findings_by_severity: Partial<Record<Severity, number>>
  helpful: number
  not_helpful: number
  unrated: number
  tokens: number
  avg_duration_ms: number | null
  by_reviewer: { reviewer: string; findings: number; helpful: number; not_helpful: number }[]
  per_day: { date: string; reviews: number; findings: number }[]
}

export interface CatchUpResult {
  installations: number
  repositories: number
  pull_requests: number
  queued: number
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: 'same-origin',
    headers: {
      Accept: 'application/json',
      // Required by the server for every change (blocks cross-site requests)
      'X-Requested-With': 'reviewbot',
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...init.headers,
    },
  })
  if (!res.ok) {
    let message = `Request failed (${res.status})`
    try {
      const body = await res.json()
      if (typeof body.detail === 'string') message = body.detail
      else if (Array.isArray(body.detail)) message = body.detail.map((d: { msg: string }) => d.msg).join('; ')
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message)
  }
  return res.json() as Promise<T>
}

export const api = {
  authConfig: () => request<AuthConfig>('/api/auth/config'),
  me: () => request<Me>('/api/me'),
  repos: () => request<Repo[]>('/api/repos'),
  repo: (id: number) => request<RepoDetail>(`/api/repos/${id}`),
  reviews: (repoId: number, opts: { status?: string; limit?: number; offset?: number } = {}) => {
    const q = new URLSearchParams()
    if (opts.status) q.set('status', opts.status)
    q.set('limit', String(opts.limit ?? 25))
    q.set('offset', String(opts.offset ?? 0))
    return request<ReviewPage>(`/api/repos/${repoId}/reviews?${q}`)
  },
  review: (id: number) => request<ReviewDetail>(`/api/reviews/${id}`),
  stats: (repoId?: number) => request<Stats>(repoId ? `/api/stats?repo_id=${repoId}` : '/api/stats'),
  setFeedback: (findingId: number, value: -1 | 0 | 1) =>
    request<Finding>(`/api/findings/${findingId}/feedback`, {
      method: 'POST',
      body: JSON.stringify({ value }),
    }),
  saveSettings: (repoId: number, body: { enabled?: boolean; settings?: Partial<ReviewSettings> }) =>
    request<RepoDetail>(`/api/repos/${repoId}/settings`, { method: 'PUT', body: JSON.stringify(body) }),
  retry: (reviewId: number) => request<Review>(`/api/reviews/${reviewId}/retry`, { method: 'POST' }),
  catchUp: () => request<CatchUpResult>('/api/catch-up', { method: 'POST' }),
  logout: () =>
    fetch('/auth/logout', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-Requested-With': 'reviewbot' },
    }),
}
