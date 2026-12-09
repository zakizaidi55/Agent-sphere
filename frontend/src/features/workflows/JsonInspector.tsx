import { prettyJson } from '@/features/workflows/mask'

/** Collapsible payload viewer. Without permission the content is replaced, not just hidden by CSS. */
export function JsonInspector({ title, value, allowed, testId }: { title: string; value: unknown; allowed: boolean; testId?: string }) {
  const empty = value == null || (typeof value === 'object' && Object.keys(value as object).length === 0)
  return (
    <details className="rounded border p-2 text-xs" data-testid={testId}>
      <summary className="cursor-pointer select-none font-medium">{title}</summary>
      {!allowed ? (
        <p className="mt-2 text-muted-foreground">Hidden: viewing run data requires the “execute workflows” permission.</p>
      ) : empty ? (
        <p className="mt-2 text-muted-foreground">No data.</p>
      ) : (
        <>
          <pre className="mt-2 max-h-64 overflow-auto rounded bg-muted p-2">{prettyJson(value)}</pre>
          <p className="mt-1 text-[11px] text-muted-foreground">Secret-looking values are masked.</p>
        </>
      )}
    </details>
  )
}
