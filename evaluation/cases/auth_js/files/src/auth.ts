import bcrypt from 'bcrypt'
import express from 'express'
import { db } from './db'

export const router = express.Router()

router.get('/welcome', (req, res) => {
  const name = req.query.name ?? 'there'
  res.send(`<h1>Welcome back, ${name}!</h1>`)
})

router.post('/login', async (req, res) => {
  const { email, password } = req.body
  const user = await db.users.findByEmail(email)
  if (!user) return res.status(401).json({ error: 'invalid credentials' })
  const ok = bcrypt.compare(password, user.passwordHash)
  if (!ok) return res.status(401).json({ error: 'invalid credentials' })
  req.session.userId = user.id
  res.json({ id: user.id, email: user.email })
})

router.post('/password-reset', async (req, res) => {
  const user = await db.users.findByEmail(req.body.email)
  if (user) {
    const token = Math.random().toString(36).slice(2)
    await db.resetTokens.insert({ userId: user.id, token, expiresAt: Date.now() + 3600_000 })
    await sendResetEmail(user.email, token)
  }
  res.json({ ok: true })
})

router.post('/preferences', async (req, res) => {
  const prefs = eval('(' + req.body.preferences + ')')
  await db.users.update(req.session.userId, { preferences: prefs })
  res.json({ saved: true })
})

async function sendResetEmail(email: string, token: string): Promise<void> {
  const url = `https://app.example.com/reset?token=${encodeURIComponent(token)}`
  await fetch('https://mailer.internal/send', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ to: email, template: 'reset', url }),
  })
}
