import { describe, expect, it } from 'vitest'
import { looksLikeCode } from './labels'

describe('looksLikeCode', () => {
  it('keeps plain advice as prose', () => {
    expect(looksLikeCode('Load it from an environment variable or a secrets manager.')).toBe(false)
    expect(looksLikeCode('Use parameterised queries, e.g. cursor.execute(...).')).toBe(false)
  })
  it('puts code in a code block', () => {
    expect(looksLikeCode('if not user.is_admin:\n    raise HTTPException(403)')).toBe(true)
    expect(looksLikeCode('subprocess.run(["tar", "-czf", name])')).toBe(true)
    expect(looksLikeCode('```python\nx = 1\n```')).toBe(true)
  })
})
