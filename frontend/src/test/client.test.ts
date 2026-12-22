import { describe, expect, it, vi } from 'vitest'
import { api, ApiError, UNREACHABLE_MESSAGE } from '../api/client'

function reply(body: string, status = 200) {
  const fetch = vi.fn().mockResolvedValue(new Response(body, { status }))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

describe('client API', () => {
  it('interroge /api avec les paramètres du contrat', async () => {
    const fetch = reply('{"period":"2024-06-30","total":0,"items":[]}')
    await api.holdings('102909', '2024-06-30', 25, 50)
    expect(fetch.mock.calls[0]?.[0]).toBe('/api/funds/102909/holdings?period=2024-06-30&limit=25&offset=50')
  })

  it('omet la période facultative du consensus', async () => {
    const fetch = reply('{"period":null,"items":[]}')
    await api.consensus(null)
    expect(fetch.mock.calls[0]?.[0]).toBe('/api/consensus')
  })

  it('envoie le corps JSON des collectes', async () => {
    const fetch = reply('{"id":1}', 202)
    await api.createJob(['102909'], null)
    expect(fetch.mock.calls[0]?.[1]).toMatchObject({ method: 'POST', body: '{"ciks":["102909"],"limit":null}' })
  })

  it('reprend le message {detail}', async () => {
    reply('{"detail":"Un job est déjà actif."}', 409)
    await expect(api.jobs()).rejects.toMatchObject({ kind: 'http', status: 409, message: 'Un job est déjà actif.' })
  })

  it('lit les erreurs de validation en liste', async () => {
    reply('{"detail":[{"msg":"valeur trop petite"},{"msg":"champ requis"}]}', 422)
    await expect(api.jobs()).rejects.toThrow('valeur trop petite ; champ requis')
  })

  it.each([
    ['<html>oups</html>', 200],
    ['Internal Server Error', 500],
  ])('signale une réponse non JSON (%s)', async (body, status) => {
    reply(body, status)
    await expect(api.funds()).rejects.toMatchObject({ kind: 'invalid', status })
  })

  it.each([
    ['', 500],
    ['Bad Gateway', 502],
  ])('reconnaît un backend arrêté derrière le proxy (%s %i)', async (body, status) => {
    reply(body, status)
    await expect(api.funds()).rejects.toMatchObject({ kind: 'unreachable', message: UNREACHABLE_MESSAGE })
  })

  it('signale un backend injoignable avec la commande à lancer', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    const error = await api.status().catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).message).toContain('uv run gxy serve')
  })

  it("laisse passer l'abandon d'une requête", async () => {
    const controller = new AbortController()
    controller.abort()
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('abandon', 'AbortError')))
    await expect(api.funds(controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
  })
})
