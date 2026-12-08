import { useSaveDraft } from '@/features/workflows/api'
import { useWorkflowEditorStore } from '@/features/workflows/editor-store'
import { useEffect, useRef, useState } from 'react'

export type AutosaveStatus = 'idle' | 'saving' | 'saved' | 'error'

const AUTOSAVE_DEBOUNCE_MS = 1500

/** Debounced autosave: persists the current draft definition a short time
 * after the user stops editing. Manual "Save" always flushes immediately. */
export function useAutosave(workflowId: string | undefined) {
  const [status, setStatus] = useState<AutosaveStatus>('idle')
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const { mutate, isPending } = useSaveDraft({
    onSuccess: () => {
      setStatus('saved')
      useWorkflowEditorStore.getState().markSaved()
    },
    onError: () => setStatus('error'),
  })

  const isDirty = useWorkflowEditorStore((s) => s.isDirty)
  const revision = useWorkflowEditorStore((s) => s.revision)

  const save = () => {
    if (!workflowId) return
    const { name, description, toDefinition } = useWorkflowEditorStore.getState()
    const definition = toDefinition()
    setStatus('saving')
    mutate({ workflowId, name, description, definition })
  }

  useEffect(() => {
    if (!workflowId || !isDirty) return
    if (timerRef.current) clearTimeout(timerRef.current)
    timerRef.current = setTimeout(save, AUTOSAVE_DEBOUNCE_MS)
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isDirty, revision, workflowId])

  return { status, isPending, saveNow: save }
}
