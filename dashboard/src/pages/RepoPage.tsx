import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { useParams, useSearchParams } from 'react-router'
import { ReviewsPerDay, SeverityBreakdown, UsefulnessByReviewer } from '../components/Charts'
import { Breadcrumbs } from '../components/Layout'
import { ReviewsTable } from '../components/ReviewsTable'
import { Empty, ErrorState, Loading } from '../components/ui'
import { api, type RepoDetail, type ReviewSettings, type Severity } from '../lib/api'
import { SEVERITIES, buttonPrimary, buttonQuiet, isActive, severityLabel } from '../lib/labels'
import { Section, StatStrip } from './OverviewPage'

const TABS = [
  { id: 'reviews', label: 'Reviews' },
  { id: 'insights', label: 'Insights' },
  { id: 'settings', label: 'Settings' },
] as const
type Tab = (typeof TABS)[number]['id']

export function RepoPage() {
  const id = Number(useParams().id)
  const [params, setParams] = useSearchParams()
  const tab = (TABS.find((t) => t.id === params.get('tab'))?.id ?? 'reviews') as Tab
  const repo = useQuery({ queryKey: ['repo', id], queryFn: () => api.repo(id) })

  if (repo.isPending) return <Loading />
  if (repo.isError) return <ErrorState error={repo.error} onRetry={() => repo.refetch()} />
  const r = repo.data

  return (
    <>
      <Breadcrumbs items={[{ label: 'Reviews', to: '/' }, { label: r.full_name }]} />
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h1 className="text-2xl font-semibold tracking-tight">{r.full_name}</h1>
        {r.private && <span className="rounded border border-rule px-1.5 text-xs text-pencil">Private</span>}
        {!r.enabled && <span className="rounded bg-low-wash px-1.5 text-xs text-low">Paused: new pull requests aren't reviewed</span>}
      </div>
      <a
        href={`https://github.com/${r.full_name}`}
        target="_blank"
        rel="noreferrer"
        className="text-sm text-link underline-offset-2 hover:underline"
      >
        Open repository on GitHub
      </a>

      <div role="tablist" aria-label="Repository sections" className="mt-6 flex gap-1 border-b border-rule">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={tab === t.id}
            onClick={() => setParams(t.id === 'reviews' ? {} : { tab: t.id })}
            className={
              '-mb-px border-b-2 px-3 py-2 text-sm font-medium ' +
              (tab === t.id ? 'border-ink text-ink' : 'border-transparent text-pencil hover:text-ink')
            }
          >
            {t.label}
          </button>
        ))}
      </div>

      <div role="tabpanel" className="pt-6">
        {tab === 'reviews' && <ReviewsTab repoId={id} />}
        {tab === 'insights' && <InsightsTab repoId={id} />}
        {tab === 'settings' && <SettingsTab key={JSON.stringify([r.enabled, r.settings])} repo={r} />}
      </div>
    </>
  )
}

const STATUS_FILTERS = [
  { value: '', label: 'All reviews' },
  { value: 'done', label: 'Posted' },
  { value: 'failed', label: 'Failed' },
  { value: 'skipped', label: 'Skipped' },
  { value: 'superseded', label: 'Replaced by a newer commit' },
  { value: 'queued', label: 'Waiting' },
]
const PAGE = 20

function ReviewsTab({ repoId }: { repoId: number }) {
  const [status, setStatus] = useState('')
  const [offset, setOffset] = useState(0)
  const reviews = useQuery({
    queryKey: ['reviews', repoId, status, offset],
    queryFn: () => api.reviews(repoId, { status, limit: PAGE, offset }),
    // Keep checking while a review is still waiting or running
    refetchInterval: (q) => (q.state.data?.items.some((r) => isActive(r.status)) ? 4000 : false),
  })

  return (
    <>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <label className="flex items-center gap-2 text-sm">
          <span className="text-pencil">Show</span>
          <select
            value={status}
            onChange={(e) => {
              setStatus(e.target.value)
              setOffset(0)
            }}
            className="rounded-md border border-rule-strong bg-surface px-2 py-1.5"
          >
            {STATUS_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
        {reviews.data && reviews.data.total > 0 && (
          <span className="text-sm text-pencil">
            {offset + 1}–{Math.min(offset + PAGE, reviews.data.total)} of {reviews.data.total}
          </span>
        )}
      </div>
      {reviews.isPending ? (
        <Loading />
      ) : reviews.isError ? (
        <ErrorState error={reviews.error} onRetry={() => reviews.refetch()} />
      ) : reviews.data.items.length === 0 ? (
        <Empty title={status ? 'No reviews with this status' : 'No reviews yet'}>
          {!status && 'Open or update a pull request in this repository and the review will appear here.'}
        </Empty>
      ) : (
        <>
          <ReviewsTable reviews={reviews.data.items} />
          {reviews.data.total > PAGE && (
            <div className="mt-3 flex gap-2">
              <button className={buttonQuiet} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                Newer
              </button>
              <button
                className={buttonQuiet}
                disabled={offset + PAGE >= reviews.data.total}
                onClick={() => setOffset(offset + PAGE)}
              >
                Older
              </button>
            </div>
          )}
        </>
      )}
    </>
  )
}

function InsightsTab({ repoId }: { repoId: number }) {
  const stats = useQuery({ queryKey: ['stats', repoId], queryFn: () => api.stats(repoId) })
  if (stats.isPending) return <Loading />
  if (stats.isError) return <ErrorState error={stats.error} onRetry={() => stats.refetch()} />
  return (
    <>
      <StatStrip stats={stats.data} />
      <div className="grid gap-x-10 lg:grid-cols-[3fr_2fr]">
        <Section title="Reviews per day">
          <ReviewsPerDay data={stats.data.per_day} />
        </Section>
        <Section title="Findings by severity">
          <SeverityBreakdown counts={stats.data.findings_by_severity} />
        </Section>
      </div>
      <Section title="Which reviewer is most useful">
        <UsefulnessByReviewer rows={stats.data.by_reviewer} />
      </Section>
    </>
  )
}

// ---------------------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------------------

function SettingsTab({ repo }: { repo: RepoDetail }) {
  const qc = useQueryClient()
  const [enabled, setEnabled] = useState(repo.enabled)
  const [form, setForm] = useState<ReviewSettings>(repo.settings)
  const [ignoreText, setIgnoreText] = useState(repo.settings.ignore.join('\n'))
  const [saved, setSaved] = useState(false)

  const save = useMutation({
    mutationFn: () =>
      api.saveSettings(repo.id, {
        enabled,
        settings: {
          ...form,
          ignore: ignoreText.split('\n').map((l) => l.trim()).filter(Boolean),
        },
      }),
    onSuccess: (data) => {
      qc.setQueryData(['repo', repo.id], data)
      qc.invalidateQueries({ queryKey: ['repos'] })
      setSaved(true)
      setTimeout(() => setSaved(false), 3000)
    },
  })

  function submit(e: FormEvent) {
    e.preventDefault()
    setSaved(false)
    save.mutate()
  }

  const set = <K extends keyof ReviewSettings>(key: K, value: ReviewSettings[K]) =>
    setForm((f) => ({ ...f, [key]: value }))

  return (
    <form onSubmit={submit} className="max-w-2xl space-y-8">
      <p className="rounded-md border border-rule bg-surface px-4 py-3 text-sm text-pencil">
        These are the defaults for this repository. If the repository has a <code className="font-mono text-ink">.reviewbot.yml</code>{' '}
        file, anything in that file wins.
      </p>

      <fieldset>
        <legend className="font-semibold">Reviews</legend>
        <label className="mt-3 flex items-start gap-3">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} className="mt-1 size-4 accent-ink" />
          <span>
            Review new pull requests in this repository
            <span className="block text-sm text-pencil">Turn this off to pause the bot without uninstalling the App.</span>
          </span>
        </label>
      </fieldset>

      <fieldset>
        <legend className="font-semibold">Reviewers</legend>
        {[
          { key: 'security', label: 'Security', help: 'Injection, secrets, missing access checks, unsafe input handling.' },
          { key: 'style', label: 'Style & performance', help: 'Bugs, slow code, error handling, readability.' },
        ].map((r) => (
          <label key={r.key} className="mt-3 flex items-start gap-3">
            <input
              type="checkbox"
              checked={form.reviewers[r.key] ?? true}
              onChange={(e) => set('reviewers', { ...form.reviewers, [r.key]: e.target.checked })}
              className="mt-1 size-4 accent-ink"
            />
            <span>
              {r.label}
              <span className="block text-sm text-pencil">{r.help}</span>
            </span>
          </label>
        ))}
      </fieldset>

      <fieldset className="space-y-5">
        <legend className="font-semibold">What gets reported</legend>
        <label className="block">
          <span className="text-sm font-medium">Lowest severity to report</span>
          <select
            value={form.min_severity}
            onChange={(e) => set('min_severity', e.target.value as Severity)}
            className="mt-1 block rounded-md border border-rule-strong bg-surface px-2 py-1.5 text-sm"
          >
            {[...SEVERITIES].reverse().map((s) => (
              <option key={s} value={s}>
                {severityLabel(s)}
                {s === 'low' ? ' (report everything)' : ' and above'}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <span className="text-sm font-medium">Minimum confidence: {Math.round(form.min_confidence * 100)}%</span>
          <span className="block text-sm text-pencil">Findings the model is less sure about are dropped.</span>
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={form.min_confidence}
            onChange={(e) => set('min_confidence', Number(e.target.value))}
            className="mt-2 w-full max-w-sm accent-ink"
          />
        </label>

        <label className="block">
          <span className="text-sm font-medium">Most comments on the code per pull request</span>
          <span className="block text-sm text-pencil">The rest are listed in the summary comment.</span>
          <input
            type="number"
            min={1}
            max={100}
            value={form.max_inline_comments}
            onChange={(e) => set('max_inline_comments', Number(e.target.value))}
            className="mt-1 w-24 rounded-md border border-rule-strong bg-surface px-2 py-1.5 text-sm tabular-nums"
          />
        </label>
      </fieldset>

      <fieldset className="space-y-5">
        <legend className="font-semibold">Files</legend>
        <label className="block">
          <span className="text-sm font-medium">Skip these files</span>
          <span className="block text-sm text-pencil">One pattern per line, for example <code className="font-mono">*.lock</code> or <code className="font-mono">dist/*</code>.</span>
          <textarea
            value={ignoreText}
            onChange={(e) => setIgnoreText(e.target.value)}
            rows={6}
            spellCheck={false}
            className="mt-1 block w-full max-w-md rounded-md border border-rule-strong bg-surface px-3 py-2 font-mono text-sm"
          />
        </label>
        <label className="block">
          <span className="text-sm font-medium">Split large files every</span>
          <span className="flex items-center gap-2">
            <input
              type="number"
              min={20}
              max={2000}
              value={form.max_lines_per_chunk}
              onChange={(e) => set('max_lines_per_chunk', Number(e.target.value))}
              className="mt-1 w-24 rounded-md border border-rule-strong bg-surface px-2 py-1.5 text-sm tabular-nums"
            />
            <span className="text-sm text-pencil">changed lines. Smaller pieces suit free-tier rate limits.</span>
          </span>
        </label>
      </fieldset>

      <div className="flex items-center gap-4 border-t border-rule pt-5">
        <button type="submit" className={buttonPrimary} disabled={save.isPending}>
          {save.isPending ? 'Saving…' : 'Save settings'}
        </button>
        <span role="status" aria-live="polite" className="text-sm">
          {saved && <span className="text-good">Settings saved.</span>}
          {save.isError && <span className="text-critical">{(save.error as Error).message}</span>}
        </span>
      </div>
    </form>
  )
}
