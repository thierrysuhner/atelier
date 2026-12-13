/**
 * Where the Atelier's page should be: always at 127.0.0.1 (review of PR #21, 2026-12-13).
 *
 * The software in the run panel opens through a gateway on 127.0.0.1. An Atelier opened
 * at `localhost` was another site, so the browser dropped the software's own cookies in
 * the panel's iframe (`SameSite=Lax`, or every third-party cookie): a login answered, and
 * the next request was "not logged in". Opening the run at `localhost` instead would put
 * its cookies among those of every other app on `localhost` (cookies don't keep ports
 * apart), and its pages could send same-site requests to them. So the Atelier moves to
 * 127.0.0.1, where both servers listen anyway. Both names reach the same port.
 */
export function atelierAddress(href: string): string | null {
  let address: URL
  try {
    address = new URL(href)
  } catch {
    return null
  }
  const name = address.hostname
  if (name !== 'localhost' && !name.endsWith('.localhost')) return null
  address.hostname = '127.0.0.1'
  return address.toString()
}
