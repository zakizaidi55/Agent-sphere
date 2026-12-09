const SENSITIVE = /(secret|token|password|passwd|authorization|api[_-]?key|credential|cookie|private[_-]?key)/i

/** Defence in depth on top of the server-side masking: secret-looking keys are never rendered. */
export function maskSensitive(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(maskSensitive)
  if (value && typeof value === 'object') {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([k, v]) => [k, SENSITIVE.test(k) ? '••••••' : maskSensitive(v)]),
    )
  }
  return value
}

export function prettyJson(value: unknown, maxChars = 6000): string {
  const text = JSON.stringify(maskSensitive(value), null, 2) ?? ''
  return text.length > maxChars ? `${text.slice(0, maxChars)}\n… (${text.length - maxChars} more characters)` : text
}
