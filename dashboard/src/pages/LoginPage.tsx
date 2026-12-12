import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'

export function LoginPage() {
  const { data } = useQuery({ queryKey: ['auth-config'], queryFn: api.authConfig })
  const dev = data?.mode === 'dev'
  const error = new URLSearchParams(window.location.search).get('error')

  return (
    <main className="mx-auto flex min-h-screen max-w-xl flex-col justify-center px-6 py-16">
      <div className="flex items-center gap-2 font-mono text-lg font-medium">
        <img src="/favicon.svg" alt="" className="size-8" />
        reviewbot
      </div>
      <h1 className="mt-8 text-3xl font-semibold leading-tight tracking-tight">
        See what the AI reviewer said on every pull request, and whether it helped.
      </h1>
      <p className="mt-4 max-w-prose text-pencil">
        {dev
          ? 'This server is in local dev mode, so you can see every repository in its database without signing in.'
          : "Sign in with the GitHub account that installed the App. You'll only see repositories that account can access."}
      </p>
      {error && (
        <p role="alert" className="mt-6 rounded-md bg-critical-wash px-4 py-3 text-sm text-critical">
          {error}
        </p>
      )}
      <a
        href={data?.login_url ?? '/auth/login'}
        className="mt-8 inline-flex w-fit items-center gap-3 rounded-md bg-ink px-5 py-3 font-medium text-paper hover:bg-ink/90"
      >
        {dev ? (
          'Continue as local developer'
        ) : (
          <>
            <svg aria-hidden="true" viewBox="0 0 16 16" className="size-5 fill-current">
              <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
            </svg>
            Sign in with GitHub
          </>
        )}
      </a>
      {dev && (
        <p className="mt-3 text-sm text-pencil">
          AUTH_MODE is set to dev, so there's no password. Don't use this mode on a public server.
        </p>
      )}
    </main>
  )
}
