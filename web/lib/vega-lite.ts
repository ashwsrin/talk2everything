const VEGA_LITE_SCHEMA_URL = 'https://vega.github.io/schema/vega-lite/v5.json'

export type VegaLiteParseResult = {
  spec: Record<string, unknown> | null;
  recovered: boolean;
  recoveryNote?: string;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

export function looksNumeric(value: unknown): boolean {
  if (typeof value === 'number') return Number.isFinite(value)
  if (typeof value !== 'string') return false
  const normalized = value.replace(/,/g, '').trim()
  if (!normalized) return false
  return Number.isFinite(Number(normalized))
}

function looksTemporalValue(value: unknown): boolean {
  if (value instanceof Date) return Number.isFinite(value.getTime())
  if (typeof value !== 'string') return false
  const raw = value.trim()
  if (!raw) return false
  if (/^(19|20)\d{2}([-\/]\d{1,2}){0,2}$/.test(raw)) return true
  if (/^Q[1-4]\s+(19|20)\d{2}$/i.test(raw)) return true
  if (/^(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*$/i.test(raw)) return true
  const parsed = Date.parse(raw)
  return Number.isFinite(parsed)
}

function hasTimeFieldName(field: string): boolean {
  return /(date|time|month|quarter|week|year|day)/i.test(field)
}

export function inferFieldTypeFromRows(
  rows: Record<string, unknown>[],
  field: string | undefined,
): 'quantitative' | 'nominal' | 'temporal' | null {
  if (!field || rows.length === 0) return null
  const values = rows
    .map((row) => row[field])
    .filter((value) => value !== null && value !== undefined)
  if (values.length === 0) return null

  const numericCount = values.filter(looksNumeric).length
  if (numericCount >= Math.max(1, Math.floor(values.length * 0.7))) {
    return 'quantitative'
  }

  const temporalCount = values.filter(looksTemporalValue).length
  if (hasTimeFieldName(field) && temporalCount >= Math.max(1, Math.floor(values.length / 2))) {
    return 'temporal'
  }

  return 'nominal'
}

function cloneRecord(value: Record<string, unknown>) {
  return JSON.parse(JSON.stringify(value)) as Record<string, unknown>
}

function extractBalancedObject(raw: string, startIndex: number): { json: string; endIndex: number } | null {
  let depth = 0
  let inString = false
  let escapeNext = false

  for (let index = startIndex; index < raw.length; index += 1) {
    const char = raw[index]

    if (escapeNext) {
      escapeNext = false
      continue
    }

    if (char === '\\') {
      if (inString) escapeNext = true
      continue
    }

    if (char === '"') {
      inString = !inString
      continue
    }

    if (inString) continue

    if (char === '{') depth += 1
    if (char === '}') {
      depth -= 1
      if (depth === 0) {
        return {
          json: raw.slice(startIndex, index + 1),
          endIndex: index + 1,
        }
      }
    }
  }

  return null
}

function extractFirstBalancedJsonObject(raw: string): string | null {
  const startIndex = raw.indexOf('{')
  if (startIndex === -1) return null
  return extractBalancedObject(raw, startIndex)?.json || null
}

function extractRecoveredRows(raw: string): Record<string, unknown>[] {
  const valuesMatch = /"values"\s*:\s*\[/i.exec(raw)
  if (!valuesMatch) return []

  const arrayStart = raw.indexOf('[', valuesMatch.index)
  if (arrayStart === -1) return []

  const rows: Record<string, unknown>[] = []
  let cursor = arrayStart + 1

  while (cursor < raw.length) {
    const nextObjectStart = raw.indexOf('{', cursor)
    if (nextObjectStart === -1) break
    const balanced = extractBalancedObject(raw, nextObjectStart)
    if (!balanced) break

    try {
      const parsed = JSON.parse(balanced.json)
      if (isRecord(parsed)) rows.push(parsed)
    } catch {
      break
    }

    cursor = balanced.endIndex
  }

  return rows
}

function extractStringField(raw: string, fieldName: string): string | null {
  const pattern = new RegExp(`"${fieldName}"\\s*:\\s*"((?:\\\\.|[^"\\\\])*)"`, 'i')
  const match = pattern.exec(raw)
  if (!match?.[1]) return null
  try {
    return JSON.parse(`"${match[1]}"`) as string
  } catch {
    return match[1]
  }
}

function getDistinctCount(rows: Record<string, unknown>[], field: string) {
  return new Set(
    rows
      .map((row) => row[field])
      .filter((value) => value !== null && value !== undefined && String(value).trim() !== '')
      .map((value) => String(value)),
  ).size
}

function pickSeriesField(rows: Record<string, unknown>[], categoricalFields: string[]): string | null {
  let bestField: string | null = null
  let bestScore = -Infinity

  categoricalFields.forEach((field) => {
    const distinctCount = getDistinctCount(rows, field)
    if (distinctCount <= 1) return
    let score = 0
    if (/(half|quarter|month|year|period|week|day|fy)/i.test(field)) score += 50
    if (/(type|status|category|segment|region|scenario)/i.test(field)) score += 20
    score += Math.max(0, 12 - distinctCount)
    if (distinctCount > Math.max(12, Math.floor(rows.length * 0.8))) score -= 15
    if (score > bestScore) {
      bestScore = score
      bestField = field
    }
  })

  return bestField
}

function pickPrimaryField(rows: Record<string, unknown>[], candidateFields: string[], seriesField: string | null): string | null {
  const filtered = candidateFields.filter((field) => field !== seriesField)
  let bestField: string | null = null
  let bestScore = -Infinity

  filtered.forEach((field) => {
    const distinctCount = getDistinctCount(rows, field)
    let score = distinctCount
    if (/(entity|name|account|customer|product|region|segment|category|code)/i.test(field)) score += 20
    if (/(half|quarter|month|year|period|week|day|date|time)/i.test(field)) score -= 10
    if (distinctCount >= Math.max(10, Math.floor(rows.length * 0.9))) score -= 15
    if (score > bestScore) {
      bestScore = score
      bestField = field
    }
  })

  return bestField
}

function buildFallbackSpecFromRows(
  rows: Record<string, unknown>[],
  title: string | null,
  recoveryNote: string,
): Record<string, unknown> | null {
  if (rows.length === 0) return null

  const fields = Object.keys(rows[0] || {})
  const numericFields = fields.filter((field) => inferFieldTypeFromRows(rows, field) === 'quantitative')
  const temporalFields = fields.filter((field) => inferFieldTypeFromRows(rows, field) === 'temporal')
  const categoricalFields = fields.filter((field) => inferFieldTypeFromRows(rows, field) === 'nominal')
  const metricField = numericFields[0]
  if (!metricField) return null

  const seriesField = pickSeriesField(rows, categoricalFields)
  const primaryField = pickPrimaryField(rows, categoricalFields, seriesField)
    || temporalFields[0]
    || fields.find((field) => field !== metricField)
    || metricField
  const primaryType = inferFieldTypeFromRows(rows, primaryField) || 'nominal'

  const baseSpec: Record<string, unknown> = {
    $schema: VEGA_LITE_SCHEMA_URL,
    title: title || 'Recovered visualization',
    data: { values: rows },
    width: 'container',
    height: 400,
    meta: {
      recovered: true,
      recovery_note: recoveryNote,
    },
  }

  if (primaryType === 'temporal') {
    return {
      ...baseSpec,
      mark: { type: 'line', point: true },
      encoding: {
        x: { field: primaryField, type: 'temporal' },
        y: { field: metricField, type: 'quantitative' },
        ...(seriesField ? { color: { field: seriesField, type: 'nominal' } } : {}),
        tooltip: [
          { field: primaryField, type: 'temporal' },
          ...(seriesField ? [{ field: seriesField, type: 'nominal' }] : []),
          { field: metricField, type: 'quantitative' },
        ],
      },
    }
  }

  if (seriesField) {
    return {
      ...baseSpec,
      mark: 'bar',
      encoding: {
        x: { field: primaryField, type: 'nominal', axis: { labelAngle: 0 } },
        xOffset: { field: seriesField, type: 'nominal' },
        y: { field: metricField, type: 'quantitative' },
        color: { field: seriesField, type: 'nominal' },
        tooltip: [
          { field: primaryField, type: 'nominal' },
          { field: seriesField, type: 'nominal' },
          { field: metricField, type: 'quantitative' },
        ],
      },
    }
  }

  return {
    ...baseSpec,
    mark: 'bar',
    encoding: {
      x: { field: primaryField, type: primaryType },
      y: { field: metricField, type: 'quantitative' },
      tooltip: [
        { field: primaryField, type: primaryType },
        { field: metricField, type: 'quantitative' },
      ],
    },
  }
}

export function parseVegaLiteSpec(spec: string | Record<string, unknown>): VegaLiteParseResult {
  if (isRecord(spec)) {
    return { spec: cloneRecord(spec), recovered: false }
  }

  const raw = (spec || '').trim()
  if (!raw) return { spec: null, recovered: false }

  try {
    const parsed = JSON.parse(raw)
    if (isRecord(parsed)) {
      return { spec: parsed, recovered: false }
    }
  } catch {
    // Fall through to best-effort recovery.
  }

  const balancedJson = extractFirstBalancedJsonObject(raw)
  if (balancedJson) {
    try {
      const parsed = JSON.parse(balancedJson)
      if (isRecord(parsed)) {
        return { spec: parsed, recovered: raw !== balancedJson }
      }
    } catch {
      // Continue into partial recovery.
    }
  }

  if (!raw.includes('$schema') && !raw.includes('vega-lite')) {
    return { spec: null, recovered: false }
  }

  const recoveredRows = extractRecoveredRows(raw)
  const recoveredSpec = buildFallbackSpecFromRows(
    recoveredRows,
    extractStringField(raw, 'title'),
    'Recovered from a partial Vega-Lite JSON block.',
  )
  if (!recoveredSpec) {
    return { spec: null, recovered: false }
  }

  return {
    spec: recoveredSpec,
    recovered: true,
    recoveryNote: 'Recovered from a partial Vega-Lite JSON block.',
  }
}
