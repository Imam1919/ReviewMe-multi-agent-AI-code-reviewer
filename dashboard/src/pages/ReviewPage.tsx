import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useParams } from 'react-router'
import { Breadcrumbs } from '../components/Layout'
import { Empty, ErrorState, ExternalLink, Loading, ModelText, SeverityTag, StatusBadge } from '../components/ui'
import { api, type Finding, type ReviewDetail, type Severity } from '../lib/api'
import { SEVERITIES, buttonQuiet, isActive, looksLikeCode, reviewerName, severityBar, severityLabel } from '../lib/labels'
import { compact, duration, lineUrl, modelLabel, plural, prUrl, shortSha, timeAgo } from '../lib/format'

export function ReviewPage() {
  const id = Number(useParams().id)
  const review = useQuery({
    queryKey: ['review', id],
    queryFn: () => api.review(id),
    refetchInterval: (q) => (q.state.data && isActive(q.state.data.status) ? 3000 : false),
  })

  if (review.isPending) return <Loading />
  if (review.isError) return <ErrorState error={review.error} onRetry={() => review.refetch()} />
  const r = review.data

  return (
    <>
      <Breadcrumbs
        items={[
          { label: 'Reviews', to: '/' },
          { label: r.repo_full_name, to: `/repos/${r.repository_id}` },
          { label: `Pull request #${r.pr_number}` },
        ]}
      />
      <h1 className="text-2xl font-semibold leading-snug tracking-tight">{r.pr_title || 'Untitled pull request'}</h1>
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
        <StatusBadge status={r.status} />
        <span className="text-pencil">
          #{r.pr_number} by {r.pr_author || 'unknown'}
        </span>
        <ExternalLink href={prUrl(r.repo_full_name, r.pr_number)}>Open pull request</ExternalLink>
        {r.github_review_url && <ExternalLink href={r.github_review_url}>See the review on GitHub</ExternalLink>}
      </div>

      <StatusNotice review={r} />

      <div className="mt-8 grid gap-10 lg:grid-cols-[minmax(0,1fr)_260px]">
        <div className="min-w-0">
          {r.summary && (
            <section aria-labelledby="summary-h">
              <h2 id="summary-h" className="sr-only">
                Summary
              </h2>
              <blockquote className="border-l-4 border-highlight pl-4 text-[16px] leading-relaxed">
                <ModelText text={r.summary} />
              </blockquote>
            </section>
          )}
          {r.status === 'done' && <Findings review={r} />}
        </div>
        <aside className="lg:sticky lg:top-6 lg:self-start">
          <Details review={r} />
        </aside>
      </div>
    </>
  )
}

function isIncomplete(r: ReviewDetail): boolean {
  const s = r.stats ?? {}
  return Boolean(s.failed_parts || s.llm_failures)
}

function StatusNotice({ review: r }: { review: ReviewDetail }) {
  const qc = useQueryClient()
  const retry = useMutation({
    mutationFn: () => api.retry(r.id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['review', r.id] }),
  })

  if (isActive(r.status))
    return (
      <p className="mt-6 rounded-md border border-rule bg-surface px-4 py-3 text-sm" role="status">
        The reviewers are working on this pull request. This page updates by itself.
        {r.error && <span className="mt-1 block text-pencil">{r.error}</span>}
      </p>
    )
  if (r.status === 'failed')
    return (
      <div role="alert" className="mt-6 rounded-md border border-critical/30 bg-critical-wash px-4 py-3 text-sm">
        <p className="font-medium text-critical">This review failed after {plural(r.attempts, 'attempt')}.</p>
        {r.error && <p className="mt-1 break-words font-mono text-xs text-ink">{r.error}</p>}
        <button className={`${buttonQuiet} mt-3`} onClick={() => retry.mutate()} disabled={retry.isPending}>
          {retry.isPending ? 'Starting…' : 'Retry review'}
        </button>
        {retry.isError && <p className="mt-2 text-critical">{(retry.error as Error).message}</p>}
      </div>
    )
  if (r.status === 'done' && isIncomplete(r))
    return (
      <div role="alert" className="mt-6 rounded-md border border-medium/30 bg-medium-wash px-4 py-3 text-sm">
        <p className="font-medium text-medium">Some files weren't reviewed.</p>
        <p className="mt-1 break-words text-ink">
          {r.error?.replace(/^Incomplete: /, '') ??
            'Some AI calls failed, so parts of this pull request were not checked.'}
        </p>
        <p className="mt-1 text-pencil">Reviewing again checks the whole pull request and posts a new review.</p>
        <button className={`${buttonQuiet} mt-3`} onClick={() => retry.mutate()} disabled={retry.isPending}>
          {retry.isPending ? 'Starting…' : 'Review again'}
        </button>
        {retry.isError && <p className="mt-2 text-critical">{(retry.error as Error).message}</p>}
      </div>
    )
  if (r.status === 'skipped' || r.status === 'superseded')
    return (
      <p className="mt-6 rounded-md border border-rule bg-surface px-4 py-3 text-sm text-pencil">
        {r.status === 'skipped' ? 'Nothing was posted. ' : ''}
        {r.error}
      </p>
    )
  return null
}

function Details({ review: r }: { review: ReviewDetail }) {
  const rows: [string, ReactNode][] = [
    ['Commit', <span key="sha" className="font-mono">{shortSha(r.head_sha)}</span>],
    ['Reviewed', <span key="when" title={new Date(r.created_at).toLocaleString()}>{timeAgo(r.created_at)}</span>],
    ['Time taken', duration(r.duration_ms)],
    ['Model', <span key="model" className="break-words">{modelLabel(r.llm_model)}</span>],
    ['AI calls', r.llm_calls.toLocaleString('en')],
    ['Tokens', compact(r.tokens)],
    ['Mode', r.mode ?? '—'],
  ]
  return (
    <dl className="divide-y divide-rule rounded-md border border-rule bg-surface text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="flex justify-between gap-4 px-4 py-2">
          <dt className="text-pencil">{k}</dt>
          <dd className="text-right">{v}</dd>
        </div>
      ))}
    </dl>
  )
}

// ---------------------------------------------------------------------------------------
// Findings, laid out like a code margin: line number gutter + severity marker + note
// ---------------------------------------------------------------------------------------

function Findings({ review }: { review: ReviewDetail }) {
  const all = review.findings_list
  const [hidden, setHidden] = useState<Set<Severity>>(new Set())
  const counts = useMemo(() => {
    const c: Partial<Record<Severity, number>> = {}
    for (const f of all) c[f.severity] = (c[f.severity] ?? 0) + 1
    return c
  }, [all])
  const visible = all.filter((f) => !hidden.has(f.severity))
  const byFile = useMemo(() => {
    const m = new Map<string, Finding[]>()
    for (const f of visible) m.set(f.path, [...(m.get(f.path) ?? []), f])
    return [...m.entries()]
  }, [visible])
  const rated = all.filter((f) => f.feedback !== 0).length

  if (!all.length)
    return (
      <div className="mt-8">
        <Empty title="No findings">The reviewers didn't find anything worth flagging in this pull request.</Empty>
      </div>
    )

  return (
    <section aria-labelledby="findings-h" className="mt-10">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="findings-h" className="text-lg font-semibold">
            {plural(all.length, 'finding')}
          </h2>
          <p className="text-sm text-pencil">
            You've rated {rated} of {all.length}. Your ratings show which reviewer to trust.
          </p>
        </div>
        <fieldset className="flex flex-wrap gap-2">
          <legend className="sr-only">Show severities</legend>
          {SEVERITIES.filter((s) => counts[s]).map((s) => {
            const on = !hidden.has(s)
            return (
              <label
                key={s}
                className={`flex cursor-pointer items-center gap-1.5 rounded-md border px-2 py-1 text-sm ${on ? 'border-rule-strong bg-surface' : 'border-rule text-faint'}`}
              >
                <input
                  type="checkbox"
                  className="size-3.5 accent-ink"
                  checked={on}
                  onChange={() =>
                    setHidden((h) => {
                      const n = new Set(h)
                      if (on) n.add(s)
                      else n.delete(s)
                      return n
                    })
                  }
                />
                {severityLabel(s)} <span className="tabular-nums text-pencil">{counts[s]}</span>
              </label>
            )
          })}
        </fieldset>
      </div>

      {byFile.length === 0 ? (
        <Empty title="Every finding is hidden by the filters above" />
      ) : (
        <div className="space-y-6">
          {byFile.map(([path, findings]) => (
            <div key={path} className="overflow-hidden rounded-md border border-rule bg-surface">
              <h3 className="flex items-center justify-between gap-3 border-b border-rule bg-paper/60 px-4 py-2">
                <span className="break-all font-mono text-[13px] font-medium">{path}</span>
                <span className="shrink-0 text-xs text-pencil">{plural(findings.length, 'finding')}</span>
              </h3>
              <ol>
                {findings.map((f) => (
                  <FindingRow key={f.id} finding={f} review={review} />
                ))}
              </ol>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}

function FindingRow({ finding: f, review }: { finding: Finding; review: ReviewDetail }) {
  const qc = useQueryClient()
  const [href, setHref] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    lineUrl(review.repo_full_name, review.pr_number, f.path, f.line).then((u) => live && setHref(u))
    return () => {
      live = false
    }
  }, [review.repo_full_name, review.pr_number, f.path, f.line])

  const feedback = useMutation({
    mutationFn: (value: -1 | 0 | 1) => api.setFeedback(f.id, value),
    onMutate: async (value) => {
      // Show the change immediately; roll back if the server says no
      await qc.cancelQueries({ queryKey: ['review', review.id] })
      const before = qc.getQueryData<ReviewDetail>(['review', review.id])
      qc.setQueryData<ReviewDetail>(['review', review.id], (old) =>
        old && {
          ...old,
          findings_list: old.findings_list.map((x) => (x.id === f.id ? { ...x, feedback: value } : x)),
        },
      )
      return { before }
    },
    onError: (_e, _v, ctx) => ctx?.before && qc.setQueryData(['review', review.id], ctx.before),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['review', review.id] })
      qc.invalidateQueries({ queryKey: ['stats'] })
    },
  })

  const vote = (v: 1 | -1) => feedback.mutate(f.feedback === v ? 0 : v)

  return (
    <li className="group grid grid-cols-[4.25rem_minmax(0,1fr)] border-b border-rule last:border-0 sm:grid-cols-[4.25rem_minmax(0,1fr)_auto]">
      {/* Gutter: the line number, with the severity marker on its edge like a diff marker */}
      <div className="relative row-span-2 border-r border-rule bg-paper/50 py-4 pr-3 text-right font-mono text-[13px] text-pencil group-hover:bg-highlight-soft sm:row-span-1">
        <span aria-label={`Line ${f.line}`}>{f.line}</span>
        <span aria-hidden="true" className={`absolute inset-y-0 right-[-1px] w-[3px] ${severityBar(f.severity)}`} />
      </div>

      <div className="min-w-0 px-4 py-4">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <SeverityTag severity={f.severity} />
          <h4 className="font-semibold">{f.title}</h4>
        </div>
        <p className="mt-0.5 text-xs text-pencil">
          {reviewerName(f.reviewer)}
          {f.reviewer.includes('+') ? ' (both flagged it)' : ''}, {Math.round(f.confidence * 100)}% confident
          {!f.is_inline && ', listed in the summary only'}
        </p>
        <p className="mt-2 max-w-[72ch]">
          <ModelText text={f.message} />
        </p>
        {f.suggestion && (
          <div className="mt-3">
            <p className="text-xs font-medium text-pencil">Suggested fix</p>
            {looksLikeCode(f.suggestion) ? (
              <pre className="mt-1 max-w-full overflow-x-auto whitespace-pre-wrap rounded-md bg-paper px-3 py-2 font-mono text-[13px] leading-relaxed">
                {f.suggestion.replace(/^```\w*\n?|```$/g, '')}
              </pre>
            ) : (
              <p className="mt-0.5 max-w-[72ch] text-ink">
                <ModelText text={f.suggestion} />
              </p>
            )}
          </div>
        )}
        {href && (
          <ExternalLink href={href} className="mt-2 inline-block text-sm">
            View line {f.line} on GitHub
          </ExternalLink>
        )}
      </div>

      <div className="col-start-2 flex items-start gap-1 px-4 pb-4 sm:col-start-3 sm:flex-col sm:py-4 sm:pl-0">
        <FeedbackButton active={f.feedback === 1} onClick={() => vote(1)} label="Helpful" icon="👍" />
        <FeedbackButton active={f.feedback === -1} onClick={() => vote(-1)} label="Not helpful" icon="👎" />
      </div>
    </li>
  )
}

function FeedbackButton({ active, onClick, label, icon }: { active: boolean; onClick: () => void; label: string; icon: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      title={active ? `Marked ${label.toLowerCase()}. Click to clear.` : `Mark ${label.toLowerCase()}`}
      className={
        'flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs font-medium ' +
        (active ? 'border-ink bg-highlight text-ink' : 'border-rule bg-surface text-pencil hover:border-rule-strong hover:text-ink')
      }
    >
      <span aria-hidden="true">{icon}</span>
      {label}
    </button>
  )
}
