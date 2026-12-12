import { describe, expect, it } from 'vitest'
import { compact, duration, lineUrl, modelLabel, percent, plural, timeAgo } from './format'

describe('format helpers', () => {
  const now = new Date('2026-12-13T12:00:00Z')

  it('describes how long ago', () => {
    expect(timeAgo('2026-12-13T11:59:40Z', now)).toBe('just now')
    expect(timeAgo('2026-12-13T11:30:00Z', now)).toBe('30 minutes ago')
    expect(timeAgo('2026-12-12T12:00:00Z', now)).toBe('yesterday')
    expect(timeAgo(null, now)).toBe('never')
  })

  it('formats durations', () => {
    expect(duration(null)).toBe('—')
    expect(duration(120)).toBe('120 ms')
    expect(duration(42_000)).toBe('42 s')
    expect(duration(599_253)).toBe('9 min 59 s')
  })

  it('formats numbers', () => {
    expect(compact(950)).toBe('950')
    expect(compact(88243)).toBe('88K')
    expect(percent(1, 3)).toBe('33%')
    expect(percent(0, 0)).toBe('—')
    expect(plural(1, 'finding')).toBe('1 finding')
    expect(plural(3, 'finding')).toBe('3 findings')
  })

  it('shortens model labels', () => {
    expect(modelLabel('openai/gpt-oss-120b @ https://api.groq.com/openai/v1')).toBe(
      'openai/gpt-oss-120b (api.groq.com)',
    )
    expect(modelLabel('mock')).toBe('mock')
    expect(modelLabel(null)).toBe('—')
  })

  it('links to the exact line on GitHub', async () => {
    const url = await lineUrl('Imam1919/reviewbot', 2, 'reviewbot/cli.py', 203)
    // sha256("reviewbot/cli.py")
    expect(url).toMatch(/^https:\/\/github\.com\/Imam1919\/reviewbot\/pull\/2\/files#diff-[0-9a-f]{64}R203$/)
  })
})
