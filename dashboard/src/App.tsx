import { useQuery } from '@tanstack/react-query'
import { Route, Routes } from 'react-router'
import { Layout } from './components/Layout'
import { Empty, ErrorState, Loading } from './components/ui'
import { ApiError, api } from './lib/api'
import { LoginPage } from './pages/LoginPage'
import { OverviewPage } from './pages/OverviewPage'
import { RepoPage } from './pages/RepoPage'
import { ReviewPage } from './pages/ReviewPage'

export default function App() {
  const me = useQuery({ queryKey: ['me'], queryFn: api.me, retry: false })

  if (me.isPending) return <Loading label="Checking who you are" />
  if (me.isError) {
    if (me.error instanceof ApiError && me.error.status === 401) return <LoginPage />
    return (
      <main className="mx-auto max-w-xl px-6 py-16">
        <ErrorState error={me.error} onRetry={() => me.refetch()} />
      </main>
    )
  }

  return (
    <Layout me={me.data}>
      <Routes>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/repos/:id" element={<RepoPage />} />
        <Route path="/reviews/:id" element={<ReviewPage />} />
        <Route path="*" element={<Empty title="This page doesn't exist">Check the address, or go back to the overview.</Empty>} />
      </Routes>
    </Layout>
  )
}
