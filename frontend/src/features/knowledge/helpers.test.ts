import { describe, expect, it } from 'vitest'
import { buildKnowledgePayload, formatBytes, isBusy, pageLabel, parseRetrievalForm, statusTone } from './helpers'

describe('knowledge helpers', () => {
  it('formats sizes', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(2048)).toBe('2.0 KB')
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB')
  })

  it('maps statuses to tones and busy states', () => {
    expect(statusTone('ready')).toBe('success')
    expect(statusTone('failed')).toBe('destructive')
    expect(statusTone('processing')).toBe('warning')
    expect(statusTone('empty')).toBe('secondary')
    expect(isBusy('pending')).toBe(true)
    expect(isBusy('ready')).toBe(false)
  })

  it('validates and builds retrieval settings', () => {
    const ok = parseRetrievalForm(
      { chunkStrategy: 'recursive', chunkSize: '800', chunkOverlap: '100', topK: '4', similarityThreshold: '0.4', rerank: 'lexical' },
      20,
    )
    expect(ok.errors).toEqual({})
    expect(ok.settings).toEqual({
      chunkStrategy: 'recursive', chunkSize: 800, chunkOverlap: 100, topK: 4, similarityThreshold: 0.4, rerank: 'lexical',
    })
    expect(parseRetrievalForm({}, 20).settings).toEqual({})
  })

  it('reports field errors instead of building settings', () => {
    const bad = parseRetrievalForm(
      { chunkSize: '50', chunkOverlap: '999', topK: '99', similarityThreshold: '2' },
      20,
    )
    expect(bad.settings).toBeUndefined()
    expect(Object.keys(bad.errors).sort()).toEqual(['chunkOverlap', 'chunkSize', 'similarityThreshold', 'topK'])
    expect(parseRetrievalForm({ topK: '2.5' }, 20).errors.topK).toBeTruthy()
  })

  it('builds the agent knowledge payload, omitting empty overrides', () => {
    expect(
      buildKnowledgePayload([
        { knowledgeBaseId: 'a', topK: '3', similarityThreshold: '' },
        { knowledgeBaseId: 'b', topK: '', similarityThreshold: '0.5' },
        { knowledgeBaseId: 'c', topK: '', similarityThreshold: '' },
      ]),
    ).toEqual([
      { knowledge_base_id: 'a', retrieval_configuration: { topK: 3 } },
      { knowledge_base_id: 'b', retrieval_configuration: { similarityThreshold: 0.5 } },
      { knowledge_base_id: 'c', retrieval_configuration: {} },
    ])
  })

  it('formats page labels', () => {
    expect(pageLabel('3')).toBe('p. 3')
    expect(pageLabel(null)).toBe('')
  })
})
