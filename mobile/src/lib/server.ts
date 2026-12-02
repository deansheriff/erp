/** The organisation's server address, entered once on first launch. */

const LOCAL = /^(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+)(:\d+)?$/;

/**
 * Turns what someone typed ("erp.example.com", "https://erp.example.com/login") into the
 * server's origin. HTTPS is assumed; plain HTTP is only accepted when typed explicitly for
 * a local development address. Returns null when it isn't an address.
 */
export function normaliseServer(input: string): string | null {
  let text = input.trim();
  if (!text) return null;
  const explicitHttp = /^http:\/\//i.test(text);
  if (!/^https?:\/\//i.test(text)) text = `https://${text}`;
  let url: URL;
  try {
    url = new URL(text);
  } catch {
    return null;
  }
  const host = url.host.toLowerCase();
  if (!host || !/^[a-z0-9.-]+(:\d+)?$/.test(host)) return null;
  if (!host.includes('.') && !host.startsWith('localhost')) return null;
  if (explicitHttp) {
    return LOCAL.test(host) ? `http://${host}` : null;
  }
  return `https://${host}`;
}
