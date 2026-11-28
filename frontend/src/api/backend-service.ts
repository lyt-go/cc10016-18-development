import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// 跨模块数据流 API
export async function buildMigrationFromLocations(trackIndividual: string): Promise<any> {
  const response = await request(`/api/cross/migration/from-locations?track_individual=${encodeURIComponent(trackIndividual)}`)
  if (!response.ok) throw new Error('迁徙路线生成失败')
  return await response.json()
}

export async function analyzeBehavior(speciesName: string): Promise<any> {
  const response = await request(`/api/cross/analysis/from-behavior?species_name=${encodeURIComponent(speciesName)}`)
  if (!response.ok) throw new Error('行为分析失败')
  return await response.json()
}

export async function triggerThreatFromPatrol(patrolId: number): Promise<any> {
  const response = await request(`/api/cross/threat/from-patrol/${patrolId}`, { method: 'POST' })
  if (!response.ok) throw new Error('威胁评估触发失败')
  return await response.json()
}

export async function updateSpeciesFromCensus(censusId: number): Promise<any> {
  const response = await request(`/api/cross/species/from-census/${censusId}`, { method: 'POST' })
  if (!response.ok) throw new Error('普查同步失败')
  return await response.json()
}

export async function linkRescueToSpecies(rescueId: number): Promise<any> {
  const response = await request(`/api/cross/species/from-rescue/${rescueId}`, { method: 'POST' })
  if (!response.ok) throw new Error('救护关联失败')
  return await response.json()
}

export async function checkDeviceLocations(deviceCode: string): Promise<any> {
  const response = await request(`/api/cross/locations/from-device?device_code=${encodeURIComponent(deviceCode)}`)
  if (!response.ok) throw new Error('设备信号检查失败')
  return await response.json()
}

export async function createResearchFromGenetic(sampleId: number): Promise<any> {
  const response = await request(`/api/cross/research/from-genetic/${sampleId}`, { method: 'POST' })
  if (!response.ok) throw new Error('研究成果生成失败')
  return await response.json()
}

export async function buildAnnualSummary(year: number): Promise<any> {
  const response = await request(`/api/cross/annual-summary?year=${year}`)
  if (!response.ok) throw new Error('年度总结生成失败')
  return await response.json()
}

export async function loadDataQuality(): Promise<any> {
  const response = await request('/api/cross/overview/data-quality')
  if (!response.ok) throw new Error('数据质量概览读取失败')
  return await response.json()
}

// 栖息地调查：补录放归核定材料（拟放归小片区、适配物种、报告有效期至）
export async function updateHabitatReleaseFields(
  id: number,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/habitat_survey/${id}/release-fields`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

// 放归工作流 API
export type ReleaseCandidateInput = { 区域: string; 拟放归小片区: string }

export async function submitReleaseIntake(
  rescueId: number,
  candidates: ReleaseCandidateInput[],
  handler = '值班员',
): Promise<any> {
  const response = await request('/api/cross/release/intakes', {
    method: 'POST',
    body: JSON.stringify({ rescue_id: rescueId, candidates, handler }),
  })
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}))
    throw new Error(detail.detail ?? '放归受理提交失败')
  }
  return await response.json()
}

export async function listReleaseIntakes(): Promise<any> {
  const response = await request('/api/cross/release/intakes')
  if (!response.ok) throw new Error('放归待办读取失败')
  return await response.json()
}

export async function getReleaseIntake(intakeId: number): Promise<any> {
  const response = await request(`/api/cross/release/intakes/${intakeId}`)
  if (!response.ok) throw new Error('放归受理单读取失败')
  return await response.json()
}

export async function confirmRelease(
  intakeId: number,
  payload: {
    actual_region: string
    actual_subarea: string
    actual_object: string
    operator?: string
  },
): Promise<any> {
  const response = await request(`/api/cross/release/intakes/${intakeId}/confirm`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}))
    throw new Error(detail.detail ?? '确认放归失败')
  }
  return await response.json()
}

export async function listReleaseRecords(animal?: string): Promise<any> {
  const query = animal ? `?animal=${encodeURIComponent(animal)}` : ''
  const response = await request(`/api/cross/release/records${query}`)
  if (!response.ok) throw new Error('放归历史读取失败')
  return await response.json()
}
