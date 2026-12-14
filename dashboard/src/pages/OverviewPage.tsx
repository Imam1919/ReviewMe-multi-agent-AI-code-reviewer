import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { ReviewsPerDay, SeverityBreakdown, UsefulnessByReviewer } from '../components/Charts'
import { Empty, ErrorState, Loading, StatusBadge } from '../components/ui'
import { api, type Stats } from '../lib/api'
import { compact, duration, percent, plural, timeAgo } from '../lib/format'
import { buttonQuiet } from '../lib/labels'

export function StatStrip({ stats }: { stats: Stats }) {
  const posted = stats.reviews_by_status.done ?? 0
  const rated = stats.helpful + stats.not_helpful
  const items: { value: string; label: ReactNode }[] = [
    { value: posted.toLocaleString('en'), label: <>reviews posted <span className="text-faint">of {stats.reviews}</span></> },
    { value: stats.findings.toLocaleString('en'), label: 'findings' },
    {
      value: percent(stats.helpful, rated),
      label: rated ? <>rated helpful <span className="text-faint">({rated} rated)</span></> : 'rated helpful (none rated yet)',
    },
    { value: duration(stats.avg_duration_ms), label: 'average review time' },
    { value: compact(stats.tokens), label: 'tokens used' },
  ]
  return (
    <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-rule bg-rule sm:grid-cols-3 lg:grid-cols-5">
      {items.map((item, i) => (
        <div key={i} className="flex flex-col bg-surface px-4 py-3">
          <dt className="order-2 text-sm text-pencil">{item.label}</dt>
          <dd className="order-1 text-2xl font-semibold tabular-nums tracking-tight">{item.value}</dd>
        </div>
      ))}
    </dl>
  )
}

export function Section({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="mt-10">
      <div className="mb-3 flex items-baseline justify-between gap-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  )
}

function CatchUpButton() {
  const qc = useQueryClient()
  const run = useMutation({
    mutationFn: api.catchUp,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['repos'] })
      qc.invalidateQueries({ queryKey: ['stats'] })
      qc.invalidateQueries({ queryKey: ['reviews'] })
    },
  })
  return (
    <div className="flex flex-wrap items-center justify-end gap-3">
      <span role="status" aria-live="polite" className="text-sm text-pencil">
        {run.isSuccess &&
          (run.data.queued
            ? `Queued ${plural(run.data.queued, 'review')}.`
            : `Nothing missed in ${plural(run.data.pull_requests, 'open pull request')}.`)}
        {run.isError && <span className="text-critical">{(run.error as Error).message}</span>}
      </span>
      <button
        className={buttonQuiet}
        onClick={() => run.mutate()}
        disabled={run.isPending}
        title="Reviews open pull requests whose latest commit hasn't been reviewed, for example because the server was asleep"
      >
        {run.isPending ? 'Checking GitHub…' : 'Check for missed pull requests'}
      </button>
    </div>
  )
}

export function OverviewPage() {
  const repos = useQuery({ queryKey: ['repos'], queryFn: api.repos })
  const stats = useQuery({ queryKey: ['stats'], queryFn: () => api.stats() })

  if (repos.isPending || stats.isPending) return <Loading />
  if (repos.isError) return <ErrorState error={repos.error} onRetry={() => repos.refetch()} />
  if (stats.isError) return <ErrorState error={stats.error} onRetry={() => stats.refetch()} />

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Reviews</h1>
      <p className="mt-1 text-pencil">Every pull request your reviewbot App has looked at.</p>

      <div className="mt-6">
        <StatStrip stats={stats.data} />
      </div>

      <Section title="Repositories" aside={<CatchUpButton />}>
        {repos.data.length === 0 ? (
          <Empty title="No repositories yet">
            Install your GitHub App on a repository (App settings, then Install App), and it will show
            up here after its first pull request.
          </Empty>
        ) : (
          <div className="overflow-x-auto rounded-md border border-rule bg-surface">
            <table className="w-full min-w-[600px] text-sm">
              <thead>
                <tr className="border-b border-rule text-left text-pencil">
                  <th scope="col" className="px-4 py-2.5 font-medium">Repository</th>
                  <th scope="col" className="px-4 py-2.5 font-medium">Latest review</th>
                  <th scope="col" className="px-4 py-2.5 text-right font-medium">Reviews</th>
                  <th scope="col" className="px-4 py-2.5 text-right font-medium">Findings</th>
                </tr>
              </thead>
              <tbody>
                {repos.data.map((r) => (
                  <tr key={r.id} className="border-b border-rule last:border-0 hover:bg-highlight-soft">
                    <td className="px-4 py-3">
                      <Link to={`/repos/${r.id}`} className="font-medium underline-offset-2 hover:underline">
                        {r.full_name}
                      </Link>
                      {r.private && <span className="ml-2 rounded border border-rule px-1.5 text-xs text-pencil">Private</span>}
                      {!r.enabled && <span className="ml-2 rounded bg-low-wash px-1.5 text-xs text-low">Paused</span>}
                    </td>
                    <td className="px-4 py-3">
                      <span className="flex flex-wrap items-center gap-x-2">
                        <StatusBadge status={r.last_status} />
                        {r.last_review_at && <span className="text-pencil">{timeAgo(r.last_review_at)}</span>}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">{r.reviews}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{r.findings}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <div className="grid gap-x-10 lg:grid-cols-[3fr_2fr]">
        <Section title="Reviews per day">
          <ReviewsPerDay data={stats.data.per_day} />
        </Section>
        <Section title="Findings by severity">
          <SeverityBreakdown counts={stats.data.findings_by_severity} />
        </Section>
      </div>

      <Section title="Which reviewer is most useful">
        <p className="-mt-1 mb-4 max-w-prose text-sm text-pencil">
          Based on the 👍 and 👎 you give findings on each review page.
        </p>
        <UsefulnessByReviewer rows={stats.data.by_reviewer} />
      </Section>
    </>
  )
}
