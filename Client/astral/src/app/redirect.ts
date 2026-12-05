/** Only same-site paths are accepted as a return target, so ?redirect= can't send people elsewhere. */
export function safeRedirect(value: string | null): string | null {
  return value && value.startsWith('/') && !value.startsWith('//') ? value : null
}
