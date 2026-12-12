import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Severity, Stats } from '../lib/api'
import { percent, plural } from '../lib/format'
import { SEVERITIES, reviewerTitle, severityBar } from '../lib/labels'
import { Empty, SeverityTag } from './ui'

// Chart colors are a validated pair (blue/orange, see README > Dashboard design).
// Text never uses series colors; values are always written out next to the marks.

function shortDate(iso: string) {
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString('en', { day: 'numeric', month: 'short', timeZone: 'UTC' })
}

function DayTooltip({ active, payload }: { active?: boolean; payload?: { payload: Stats['per_day'][number] }[] }) {
  if (!active || !payload?.length) return null
  const d = payload[0].payload
  return (
    <div className="rounded-md border border-rule bg-surface px-3 py-2 text-sm shadow-sm">
      <p className="font-medium">{shortDate(d.date)}</p>
      <p className="text-pencil">
        {plural(d.reviews, 'review')}, {plural(d.findings, 'finding')}
      </p>
    </div>
  )
}

export function ReviewsPerDay({ data }: { data: Stats['per_day'] }) {
  const total = data.reduce((n, d) => n + d.reviews, 0)
  if (!total) return <Empty title="No reviews in the last 30 days">Open a pull request to get one.</Empty>
  const peak = Math.max(...data.map((d) => d.reviews))
  return (
    <figure>
      <div className="h-44" role="img" aria-label={`Bar chart: ${plural(total, 'review')} over the last 30 days, at most ${peak} in one day`}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -24 }} barCategoryGap={2}>
            <CartesianGrid vertical={false} stroke="var(--color-rule)" strokeDasharray="2 4" />
            <XAxis
              dataKey="date"
              tickFormatter={shortDate}
              interval={6}
              tickLine={false}
              axisLine={{ stroke: 'var(--color-rule-strong)' }}
              tick={{ fill: 'var(--color-pencil)', fontSize: 12 }}
            />
            <YAxis
              allowDecimals={false}
              domain={[0, Math.max(2, peak)]}
              tickLine={false}
              axisLine={false}
              width={48}
              tick={{ fill: 'var(--color-pencil)', fontSize: 12 }}
            />
            <Tooltip content={<DayTooltip />} cursor={{ fill: 'var(--color-highlight-soft)' }} />
            <Bar dataKey="reviews" fill="var(--color-series-1)" radius={[4, 4, 0, 0]} maxBarSize={18} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="mt-2 text-sm text-pencil">
        {plural(total, 'review')} in the last 30 days, busiest day {peak}.
      </figcaption>
    </figure>
  )
}

export function SeverityBreakdown({ counts }: { counts: Stats['findings_by_severity'] }) {
  const total = SEVERITIES.reduce((n, s) => n + (counts[s] ?? 0), 0)
  if (!total) return <Empty title="No findings yet" />
  const max = Math.max(...SEVERITIES.map((s) => counts[s] ?? 0))
  return (
    <table className="w-full text-sm">
      <caption className="sr-only">Findings by severity</caption>
      <tbody>
        {SEVERITIES.map((s: Severity) => {
          const n = counts[s] ?? 0
          return (
            <tr key={s}>
              <th scope="row" className="w-24 py-1.5 pr-3 text-left font-normal">
                <SeverityTag severity={s} />
              </th>
              <td className="py-1.5">
                <div className="h-2.5 rounded-sm bg-paper" title={`${n} ${s}`}>
                  <div
                    className={`h-full rounded-sm ${severityBar(s)}`}
                    style={{ width: `${max ? (n / max) * 100 : 0}%`, minWidth: n ? 4 : 0 }}
                  />
                </div>
              </td>
              <td className="w-16 py-1.5 pl-3 text-right tabular-nums">{n}</td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}

export function UsefulnessByReviewer({ rows }: { rows: Stats['by_reviewer'] }) {
  if (!rows.length) return <Empty title="No findings to rate yet" />
  return (
    <div>
      <ul className="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-sm text-pencil" aria-label="Legend">
        <li className="flex items-center gap-1.5">
          <span aria-hidden="true" className="size-2.5 rounded-sm bg-series-1" />
          Marked helpful
        </li>
        <li className="flex items-center gap-1.5">
          <span aria-hidden="true" className="size-2.5 rounded-sm bg-series-2" />
          Marked not helpful
        </li>
        <li className="flex items-center gap-1.5">
          <span aria-hidden="true" className="size-2.5 rounded-sm bg-rule" />
          Not rated
        </li>
      </ul>
      <table className="w-full text-sm">
        <caption className="sr-only">How useful each reviewer's findings were</caption>
        <thead className="sr-only">
          <tr>
            <th>Reviewer</th>
            <th>Breakdown</th>
            <th>Helpful</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const unrated = r.findings - r.helpful - r.not_helpful
            const seg = (n: number) => `${(n / r.findings) * 100}%`
            const rated = r.helpful + r.not_helpful
            return (
              <tr key={r.reviewer} className="align-middle">
                <th scope="row" className="w-56 py-2 pr-3 text-left font-normal">
                  {reviewerTitle(r.reviewer)}
                  <span className="block text-xs text-pencil">{plural(r.findings, 'finding')}</span>
                </th>
                <td className="py-2">
                  <div className="flex h-3 gap-[2px]">
                    {r.helpful > 0 && <div className="rounded-l-sm bg-series-1" style={{ width: seg(r.helpful) }} title={`${r.helpful} helpful`} />}
                    {r.not_helpful > 0 && <div className="bg-series-2" style={{ width: seg(r.not_helpful) }} title={`${r.not_helpful} not helpful`} />}
                    {unrated > 0 && <div className="rounded-r-sm bg-rule" style={{ width: seg(unrated) }} title={`${unrated} not rated`} />}
                  </div>
                </td>
                <td className="w-52 whitespace-nowrap py-2 pl-3 text-right text-pencil tabular-nums">
                  {rated ? `${percent(r.helpful, rated)} helpful of ${rated} rated` : 'None rated yet'}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
