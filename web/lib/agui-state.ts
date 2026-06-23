export type IntentToken = {
  type: 'metric' | 'dimension' | 'period' | 'filter' | 'action' | string;
  value: string;
  label: string;
}

export type MetricSummary = {
  label: string;
  value: string;
  sub: string;
}

export type BarDataPoint = {
  name: string;
  value: number;
  isNegative: boolean;
  groupName?: string;
  seriesName?: string;
  displayName?: string;
}

export type AnomalyFlag = {
  severity: 'warn' | 'info' | string;
  entityName: string;
  message: string;
  drillQuery?: string;
}

export type SchemaColumn = {
  name: string;
  type?: string;
}

export type SubjectAreaCandidate = {
  subject_area_name: string;
  confidence?: number | null;
  reasoning?: string | null;
}

export type SubjectAreaSummary = {
  question?: string;
  subject_area_name?: string | null;
  confidence?: number | null;
  ambiguous?: boolean;
  source?: string | null;
  reasoning?: string | null;
  matched_signals: string[];
  mapped_tables: string[];
  candidates: SubjectAreaCandidate[];
  warning?: string | null;
}

export type SamplePreviewField = {
  column_name: string;
  values: string[];
  total_distinct_values?: number;
}

export type SamplePreview = {
  table_name: string;
  row_count?: number;
  fields: SamplePreviewField[];
}

export type AnalysisInsights = {
  overview: string[];
  statistics: string[];
  anomalies: string[];
  trends: string[];
  correlations: string[];
}

export type SchemaOptions = {
  metrics: Array<{ value: string; label: string; column: string }>;
  dimensions: Array<{ value: string; label: string; column: string }>;
  periods: string[];
  filters: Array<{ value: string; label: string }>;
  columns: SchemaColumn[];
  source?: string;
}

export type TableCandidate = {
  table_name: string;
  similarity_score?: number | null;
  reasoning?: string | null;
  object_type?: string | null;
}

export type WorkingTable = TableCandidate & {
  role?: string | null;
  metadata_loaded?: boolean;
  sample_checked?: boolean;
  sql_used?: boolean;
}

export type NL2SQLLineageEntry = {
  kind: string;
  label: string;
  tool_name: string;
  sql?: string;
  row_count?: number;
  row_limit?: number | null;
  truncated?: boolean;
  timestamp?: string;
}

export type NL2SQLState = {
  isVisible: boolean;
  originalQuery: string;
  detectedToolName: string | null;
  runStatus: 'idle' | 'running' | 'finished' | 'error';
  sql: string;
  tableName: string;
  subjectArea: SubjectAreaSummary | null;
  tableCandidates: TableCandidate[];
  workingTables: WorkingTable[];
  metrics: MetricSummary[];
  chartData: BarDataPoint[];
  anomalies: AnomalyFlag[];
  schemaOptions: SchemaOptions | null;
  metadataColumns: SchemaColumn[];
  sampleColumns: string[];
  samplePreviews: SamplePreview[];
  analysisInsights: AnalysisInsights | null;
  suggestions: string[];
  intentTokens: IntentToken[];
  lineage: NL2SQLLineageEntry[];
  rowCount: number | null;
  rowLimit: number | null;
  resultTruncated: boolean;
  message: string | null;
  activeTab: 'overview' | 'schema' | 'lineage' | 'suggest';
}

export function ensureSelectedTableCandidate(
  tableName: string,
  tableCandidates: TableCandidate[] | null | undefined,
): TableCandidate[] {
  const normalizedTableName = String(tableName || '').trim()
  const cleanedCandidates = Array.isArray(tableCandidates)
    ? tableCandidates
        .filter((candidate): candidate is TableCandidate =>
          Boolean(candidate && typeof candidate.table_name === 'string' && candidate.table_name.trim()),
        )
        .map((candidate) => ({
          ...candidate,
          table_name: candidate.table_name.trim(),
        }))
    : []

  const dedupedCandidates: TableCandidate[] = []
  const seen = new Set<string>()
  for (const candidate of cleanedCandidates) {
    if (seen.has(candidate.table_name)) continue
    seen.add(candidate.table_name)
    dedupedCandidates.push(candidate)
  }

  if (!normalizedTableName || seen.has(normalizedTableName)) {
    return dedupedCandidates
  }

  return [
    {
      table_name: normalizedTableName,
      similarity_score: null,
      reasoning: null,
      object_type: null,
    },
    ...dedupedCandidates,
  ]
}

function normalizeTableName(value: string | null | undefined): string {
  return String(value || '').trim()
}

function getTableLookupKey(value: string | null | undefined): string {
  const normalized = normalizeTableName(value)
  if (!normalized) return ''
  const parts = normalized.split('.')
  return (parts[parts.length - 1] || normalized).toUpperCase()
}

function preferWorkingTableRole(currentRole: string | null | undefined, incomingRole: string | null | undefined): string | null {
  const priority: Record<string, number> = {
    primary: 3,
    joined: 2,
    context: 1,
    metadata: 1,
    sample: 1,
  }
  const current = String(currentRole || '').trim().toLowerCase()
  const incoming = String(incomingRole || '').trim().toLowerCase()
  if (!incoming) return current || null
  return (priority[incoming] || 0) >= (priority[current] || 0) ? incoming : (current || null)
}

function dedupeTextValues(values: Array<string | null | undefined>) {
  const seen = new Set<string>()
  const deduped: string[] = []
  values.forEach((value) => {
    const normalized = String(value || '').trim()
    if (!normalized) return
    const key = normalized.toLowerCase()
    if (seen.has(key)) return
    seen.add(key)
    deduped.push(normalized)
  })
  return deduped
}

export function mergeWorkingTables(
  existing: WorkingTable[] | null | undefined,
  incoming: WorkingTable[] | null | undefined,
  tableCandidates: TableCandidate[] | null | undefined,
  fallbackTableName?: string | null,
): WorkingTable[] {
  const mergedByKey = new Map<string, WorkingTable>()
  const candidates = Array.isArray(tableCandidates) ? tableCandidates : []

  const apply = (items: WorkingTable[] | null | undefined) => {
    if (!Array.isArray(items)) return
    items.forEach((item) => {
      if (!item || typeof item.table_name !== 'string') return
      const tableName = normalizeTableName(item.table_name)
      const lookupKey = getTableLookupKey(tableName)
      if (!tableName || !lookupKey) return
      const current = mergedByKey.get(lookupKey) || {
        table_name: tableName,
        similarity_score: null,
        reasoning: null,
        object_type: null,
        role: null,
        metadata_loaded: false,
        sample_checked: false,
        sql_used: false,
      }
      const next: WorkingTable = {
        ...current,
        table_name: current.table_name || tableName,
        role: preferWorkingTableRole(current.role, item.role),
        metadata_loaded: Boolean(current.metadata_loaded) || Boolean(item.metadata_loaded),
        sample_checked: Boolean(current.sample_checked) || Boolean(item.sample_checked),
        sql_used: Boolean(current.sql_used) || Boolean(item.sql_used),
      }
      if (item.similarity_score != null) next.similarity_score = item.similarity_score
      if (item.reasoning) next.reasoning = item.reasoning
      if (item.object_type) next.object_type = item.object_type
      mergedByKey.set(lookupKey, next)
    })
  }

  apply(existing)
  apply(incoming)

  candidates.forEach((candidate) => {
    const lookupKey = getTableLookupKey(candidate.table_name)
    if (!lookupKey) return
    const current = mergedByKey.get(lookupKey)
    if (!current) return
    mergedByKey.set(lookupKey, {
      ...current,
      similarity_score: current.similarity_score ?? candidate.similarity_score ?? null,
      reasoning: current.reasoning || candidate.reasoning || null,
      object_type: current.object_type || candidate.object_type || null,
    })
  })

  if (mergedByKey.size === 0) {
    const fallbackName = normalizeTableName(fallbackTableName || '')
    if (fallbackName) {
      mergedByKey.set(getTableLookupKey(fallbackName), {
        table_name: fallbackName,
        similarity_score: null,
        reasoning: null,
        object_type: null,
        role: 'primary',
        metadata_loaded: false,
        sample_checked: false,
        sql_used: false,
      })
    }
  }

  const rolePriority: Record<string, number> = { primary: 3, joined: 2 }
  return [...mergedByKey.values()].sort((a, b) => {
    const roleDelta = (rolePriority[String(b.role || '').toLowerCase()] || 0) - (rolePriority[String(a.role || '').toLowerCase()] || 0)
    if (roleDelta !== 0) return roleDelta
    const sqlDelta = Number(Boolean(b.sql_used)) - Number(Boolean(a.sql_used))
    if (sqlDelta !== 0) return sqlDelta
    const metadataDelta = Number(Boolean(b.metadata_loaded)) - Number(Boolean(a.metadata_loaded))
    if (metadataDelta !== 0) return metadataDelta
    const sampleDelta = Number(Boolean(b.sample_checked)) - Number(Boolean(a.sample_checked))
    if (sampleDelta !== 0) return sampleDelta
    return a.table_name.localeCompare(b.table_name)
  })
}

export function mergeSamplePreviews(
  existing: SamplePreview[] | null | undefined,
  incoming: SamplePreview[] | null | undefined,
): SamplePreview[] {
  const mergedByKey = new Map<string, SamplePreview>()

  const apply = (items: SamplePreview[] | null | undefined) => {
    if (!Array.isArray(items)) return
    items.forEach((item) => {
      if (!item || typeof item.table_name !== 'string') return
      const tableName = normalizeTableName(item.table_name)
      const lookupKey = getTableLookupKey(tableName)
      if (!tableName || !lookupKey) return
      const current = mergedByKey.get(lookupKey) || {
        table_name: tableName,
        row_count: 0,
        fields: [],
      }
      const fieldsByColumn = new Map(
        current.fields.map((field) => [field.column_name, { ...field, values: [...field.values] }]),
      )
      item.fields.forEach((field) => {
        if (!field || typeof field.column_name !== 'string') return
        const existingField = fieldsByColumn.get(field.column_name)
        const mergedValues = dedupeTextValues([...(existingField?.values || []), ...field.values]).slice(0, 4)
        fieldsByColumn.set(field.column_name, {
          column_name: field.column_name,
          values: mergedValues,
          total_distinct_values: Math.max(
            Number(existingField?.total_distinct_values || 0),
            Number(field.total_distinct_values || field.values.length || 0),
            mergedValues.length,
          ),
        })
      })
      mergedByKey.set(lookupKey, {
        table_name: tableName,
        row_count: Math.max(Number(current.row_count || 0), Number(item.row_count || 0)),
        fields: [...fieldsByColumn.values()].slice(0, 4),
      })
    })
  }

  apply(existing)
  apply(incoming)
  return [...mergedByKey.values()]
}

export function createEmptyNL2SQLState(): NL2SQLState {
  return {
    isVisible: false,
    originalQuery: '',
    detectedToolName: null,
    runStatus: 'idle',
    sql: '',
    tableName: 'AI_FCCS_RATIOS_V',
    subjectArea: null,
    tableCandidates: [],
    workingTables: [],
    metrics: [],
    chartData: [],
    anomalies: [],
    schemaOptions: null,
    metadataColumns: [],
    sampleColumns: [],
    samplePreviews: [],
    analysisInsights: null,
    suggestions: [],
    intentTokens: [],
    lineage: [],
    rowCount: null,
    rowLimit: null,
    resultTruncated: false,
    message: null,
    activeTab: 'overview',
  }
}

type SnapshotPayload = Partial<{
  sql: string;
  table_name: string | null;
  tool_name: string;
  subject_area: SubjectAreaSummary;
  working_tables: WorkingTable[];
  metrics: MetricSummary[];
  chart_data: BarDataPoint[];
  anomalies: AnomalyFlag[];
  table_candidates: TableCandidate[];
  metadata_columns: SchemaColumn[];
  sample_columns: string[];
  sample_previews: SamplePreview[];
  analysis_insights: AnalysisInsights;
  suggestions: string[];
  run_status: NL2SQLState['runStatus'];
  lineage_entry: NL2SQLLineageEntry;
  row_count: number;
  row_limit: number | null;
  result_truncated: boolean;
  message: string | null;
}>

export function mergeNL2SQLSnapshot(
  state: NL2SQLState,
  snapshot: SnapshotPayload | null | undefined,
): NL2SQLState {
  if (!snapshot) return state

  const nextTableName = snapshot.table_name || state.tableName
  const nextTableCandidates = snapshot.table_candidates || state.tableCandidates
  const nextLineage = [...state.lineage]
  if (snapshot.lineage_entry) {
    const key = `${snapshot.lineage_entry.kind}:${snapshot.lineage_entry.tool_name}:${snapshot.lineage_entry.sql || ''}`
    const existing = new Set(
      state.lineage.map((entry) => `${entry.kind}:${entry.tool_name}:${entry.sql || ''}`),
    )
    if (!existing.has(key)) nextLineage.push(snapshot.lineage_entry)
  }

  return {
    ...state,
    isVisible: true,
    detectedToolName: snapshot.tool_name || state.detectedToolName,
    runStatus: snapshot.run_status || state.runStatus,
    sql: snapshot.sql || state.sql,
    tableName: nextTableName,
    subjectArea: snapshot.subject_area || state.subjectArea,
    tableCandidates: ensureSelectedTableCandidate(
      nextTableName,
      nextTableCandidates,
    ),
    workingTables: mergeWorkingTables(
      state.workingTables,
      snapshot.working_tables,
      nextTableCandidates,
      nextTableName,
    ),
    metrics: snapshot.metrics || state.metrics,
    chartData: snapshot.chart_data || state.chartData,
    anomalies: snapshot.anomalies || state.anomalies,
    metadataColumns: snapshot.metadata_columns || state.metadataColumns,
    sampleColumns: snapshot.sample_columns || state.sampleColumns,
    samplePreviews: mergeSamplePreviews(state.samplePreviews, snapshot.sample_previews),
    analysisInsights: snapshot.analysis_insights || state.analysisInsights,
    suggestions: snapshot.suggestions || state.suggestions,
    lineage: nextLineage,
    rowCount: typeof snapshot.row_count === 'number' ? snapshot.row_count : state.rowCount,
    rowLimit: typeof snapshot.row_limit === 'number' ? snapshot.row_limit : state.rowLimit,
    resultTruncated: typeof snapshot.result_truncated === 'boolean'
      ? snapshot.result_truncated
      : state.resultTruncated,
    message: typeof snapshot.message === 'string' ? snapshot.message : state.message,
  }
}
