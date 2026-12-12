import { Link } from 'react-router'
import type { Review } from '../lib/api'
import { duration, plural, shortSha, timeAgo } from '../lib/format'
import { StatusBadge } from './ui'

export function ReviewsTable({ reviews, showRepo = false }: { reviews: Review[]; showRepo?: boolean }) {
  return (
    <div className="overflow-x-auto rounded-md border border-rule bg-surface">
      <table className="w-full min-w-[640px] text-sm">
        <thead>
          <tr className="border-b border-rule text-left text-pencil">
            <th scope="col" className="px-4 py-2.5 font-medium">Pull request</th>
            <th scope="col" className="px-4 py-2.5 font-medium">Status</th>
            <th scope="col" className="px-4 py-2.5 text-right font-medium">Findings</th>
            <th scope="col" className="px-4 py-2.5 text-right font-medium">Time taken</th>
            <th scope="col" className="px-4 py-2.5 text-right font-medium">When</th>
          </tr>
        </thead>
        <tbody>
          {reviews.map((r) => (
            <tr key={r.id} className="border-b border-rule last:border-0 hover:bg-highlight-soft">
              <td className="px-4 py-3">
                <Link to={`/reviews/${r.id}`} className="font-medium underline-offset-2 hover:underline">
                  <span className="text-pencil">#{r.pr_number}</span> {r.pr_title || 'Untitled pull request'}
                </Link>
                <span className="mt-0.5 block text-xs text-pencil">
                  {showRepo && <>{r.repo_full_name}, </>}
                  by {r.pr_author || 'unknown'} at <span className="font-mono">{shortSha(r.head_sha)}</span>
                </span>
              </td>
              <td className="px-4 py-3">
                <StatusBadge status={r.status} />
              </td>
              <td className="px-4 py-3 text-right tabular-nums">
                {r.status === 'done' ? plural(r.findings, 'finding') : <span className="text-faint">—</span>}
              </td>
              <td className="px-4 py-3 text-right tabular-nums text-pencil">{duration(r.duration_ms)}</td>
              <td className="px-4 py-3 text-right text-pencil" title={new Date(r.created_at).toLocaleString()}>
                {timeAgo(r.created_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
