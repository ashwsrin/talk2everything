'use client';

import type { NL2SQLState } from '../../../lib/agui-state';

export default function CompactNL2SQLPanel({
  state,
  streamPhase,
  onUseSuggestion,
}: {
  state: NL2SQLState;
  streamPhase: string | null;
  onUseSuggestion: (query: string) => void;
}) {
  const statusTone =
    state.runStatus === 'error'
      ? 'border-red-500/40 bg-red-500/10 text-red-700 dark:text-red-300'
      : state.runStatus === 'running'
        ? 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300'
        : 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300';
  const selectedCandidate = state.tableCandidates.find((candidate) => candidate.table_name === state.tableName)
    ?? (state.tableName
      ? {
        table_name: state.tableName,
        similarity_score: null,
        reasoning: null,
        object_type: null,
      }
      : null)
    ?? state.tableCandidates[0]
    ?? null;
  const workingTables = state.workingTables.length > 0
    ? state.workingTables
    : selectedCandidate
      ? [{
        ...selectedCandidate,
        role: 'primary',
        metadata_loaded: state.metadataColumns.length > 0,
        sample_checked: state.sampleColumns.length > 0,
        sql_used: Boolean(state.sql.trim()),
      }]
      : [];
  const workingTableKeys = new Set(workingTables.map((table) => table.table_name.toUpperCase()));
  const alternativeCandidates = state.tableCandidates.filter((candidate) => !workingTableKeys.has(candidate.table_name.toUpperCase()));

  return (
    <section className="xl:hidden rounded-[1.4rem] border border-app-border bg-app-surface/88 p-4 shadow-[0_18px_42px_-28px_rgba(0,0,0,0.4)] backdrop-blur-sm">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-[11px] uppercase tracking-[0.2em] text-app-text-muted">NL2SQL Canvas</div>
          <h2 className="mt-1 truncate text-sm font-semibold text-app-text">
            {state.tableName || 'Structured analysis'}
          </h2>
          {state.originalQuery && (
            <p className="mt-1 line-clamp-2 text-xs text-app-text-muted">{state.originalQuery}</p>
          )}
        </div>
        <span className={`shrink-0 rounded-full border px-2 py-1 text-[11px] font-medium capitalize ${statusTone}`}>
          {state.runStatus}
        </span>
      </div>

      <div className="mt-3 flex flex-wrap gap-2 text-[11px] text-app-text-muted">
        {streamPhase && (
          <span className="rounded-full border border-app-border bg-app-bg/70 px-2 py-1">
            Phase: {streamPhase}
          </span>
        )}
        {state.detectedToolName && (
          <span className="rounded-full border border-app-border bg-app-bg/70 px-2 py-1">
            Tool: {state.detectedToolName.split('.').pop()}
          </span>
        )}
        {state.lineage.length > 0 && (
          <span className="rounded-full border border-app-border bg-app-bg/70 px-2 py-1">
            {state.lineage.length} steps
          </span>
        )}
      </div>

      {state.intentTokens.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {state.intentTokens.slice(0, 6).map((token) => (
            <span
              key={`${token.type}-${token.value}`}
              className="rounded-full border border-app-border bg-app-bg/70 px-2 py-1 text-[11px] text-app-text"
            >
              {token.label}
            </span>
          ))}
        </div>
      )}

      {workingTables.length > 0 && (
        <div className="mt-3">
          <div className="text-xs font-semibold text-app-text">Working tables</div>
          <div className="mt-2 space-y-2">
            {workingTables.slice(0, 2).map((table) => (
              <div key={table.table_name} className="rounded-2xl border border-app-border bg-app-bg/70 px-3 py-2">
                <div className="text-sm font-medium text-app-text">{table.table_name}</div>
                <div className="mt-1 flex flex-wrap gap-1.5 text-[11px] text-app-text-muted">
                  {table.role && (
                    <span className="rounded-full border border-app-border bg-app-surface px-2 py-1">
                      {table.role === 'primary' ? 'Base table' : table.role === 'joined' ? 'Joined' : 'Context'}
                    </span>
                  )}
                  {table.sql_used && (
                    <span className="rounded-full border border-app-border bg-app-surface px-2 py-1">Used in SQL</span>
                  )}
                </div>
                {table.reasoning && (
                  <p className="mt-1 text-[11px] text-app-text-muted">{table.reasoning}</p>
                )}
              </div>
            ))}
          </div>
          {alternativeCandidates.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {alternativeCandidates.slice(0, 2).map((candidate) => (
                <span
                  key={candidate.table_name}
                  className="rounded-full border border-app-border bg-app-bg/70 px-2 py-1 text-[11px] text-app-text"
                >
                  {candidate.table_name}
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      {state.metrics.length > 0 && (
        <div className="mt-3 grid grid-cols-2 gap-2">
          {state.metrics.slice(0, 4).map((metric) => (
            <div key={`${metric.label}-${metric.value}`} className="rounded-2xl border border-app-border bg-app-bg/65 px-3 py-2">
              <div className="text-[11px] uppercase tracking-wide text-app-text-muted">{metric.label}</div>
              <div className="mt-1 text-sm font-semibold text-app-text">{metric.value}</div>
              <div className="text-[11px] text-app-text-muted">{metric.sub}</div>
            </div>
          ))}
        </div>
      )}

      {state.anomalies[0] && (
        <div className="mt-3 rounded-2xl border border-app-border bg-app-bg/65 px-3 py-3">
          <div className="text-xs font-semibold text-app-text">Highlighted signal</div>
          <div className="mt-1 text-sm text-app-text">{state.anomalies[0].entityName}</div>
          <p className="mt-1 text-xs text-app-text-muted">{state.anomalies[0].message}</p>
        </div>
      )}

      {state.suggestions.length > 0 && (
        <div className="mt-3 space-y-2">
          {state.suggestions.slice(0, 2).map((suggestion, index) => (
            <button
              key={`${suggestion}-${index}`}
              type="button"
              onClick={() => onUseSuggestion(suggestion)}
              className="w-full rounded-2xl border border-app-border bg-app-bg/70 px-3 py-2 text-left text-sm text-app-text transition-colors hover:bg-app-selected-bg"
            >
              {suggestion}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
