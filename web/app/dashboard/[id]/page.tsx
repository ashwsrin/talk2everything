'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useParams } from 'next/navigation';
import Header from '../../components/Header';
import PaginatedTable from '../../components/PaginatedTable';
import VegaLiteEmbed from '../../components/VegaLiteEmbed';
import { useApiConfig } from '../../contexts/ApiConfigContext';

type VizSize = 'small' | 'medium' | 'large';

interface RuntimeViz {
  id: number;
  title: string;
  sql_query: string;
  vega_spec: Record<string, unknown> | string;
  viz_type?: string;
  x_field?: string | null;
  y_field?: string | null;
  z_field?: string | null;
  size: VizSize;
  order_index: number;
  rows_count: number;
  runtime_error?: string | null;
}

interface DashboardRuntime {
  id: number;
  name: string;
  visualizations: RuntimeViz[];
}

interface ExplainResponse {
  overview: string;
  insights: string[];
  caveats: string[];
  row_count: number;
  sample_size: number;
  truncated: boolean;
}

const USER_NAME = 'John Doe';

function sizeClass(size: VizSize): string {
  if (size === 'small') return 'col-span-1';
  if (size === 'large') return 'col-span-1 md:col-span-2 lg:col-span-3';
  return 'col-span-1 md:col-span-2';
}

function sizeHeight(size: VizSize): number {
  if (size === 'small') return 260;
  if (size === 'large') return 520;
  return 380;
}

function buildSizedSpec(spec: Record<string, unknown> | string, size: VizSize): Record<string, unknown> | string {
  let parsed: Record<string, unknown>;
  try {
    parsed = typeof spec === 'string' ? JSON.parse(spec) as Record<string, unknown> : { ...spec };
  } catch {
    return spec;
  }
  parsed.width = 'container';
  parsed.height = sizeHeight(size);
  parsed.autosize = { type: 'fit', contains: 'padding', resize: true };
  return parsed;
}

function vizMinHeightClass(size: VizSize): string {
  if (size === 'small') return 'min-h-[240px]';
  if (size === 'large') return 'min-h-[460px]';
  return 'min-h-[340px]';
}

function extractRowsFromSpec(spec: Record<string, unknown> | string): Record<string, unknown>[] {
  try {
    const parsed = typeof spec === 'string' ? JSON.parse(spec) as Record<string, unknown> : spec;
    const data = parsed?.data as { values?: unknown } | undefined;
    if (!Array.isArray(data?.values)) return [];
    return data.values.filter((row): row is Record<string, unknown> => !!row && typeof row === 'object' && !Array.isArray(row));
  } catch {
    return [];
  }
}

export default function DashboardPage() {
  const params = useParams<{ id: string }>();
  const dashboardId = Number(params?.id);
  const { apiBaseUrl } = useApiConfig();

  const [dashboard, setDashboard] = useState<DashboardRuntime | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [minimized, setMinimized] = useState<Record<number, boolean>>({});
  const [fullscreenViz, setFullscreenViz] = useState<RuntimeViz | null>(null);
  const [sqlViz, setSqlViz] = useState<RuntimeViz | null>(null);
  const [rawDataViz, setRawDataViz] = useState<RuntimeViz | null>(null);
  const [explainViz, setExplainViz] = useState<RuntimeViz | null>(null);
  const [explainLoading, setExplainLoading] = useState(false);
  const [explainError, setExplainError] = useState<string | null>(null);
  const [explainCache, setExplainCache] = useState<Record<number, ExplainResponse>>({});
  const [resizeMenuVizId, setResizeMenuVizId] = useState<number | null>(null);
  const [draggingId, setDraggingId] = useState<number | null>(null);
  const [deleteVizId, setDeleteVizId] = useState<number | null>(null);

  const sortedVisualizations = useMemo(
    () => (dashboard?.visualizations ?? []).slice().sort((a, b) => (a.order_index - b.order_index) || (a.id - b.id)),
    [dashboard]
  );

  const loadDashboard = useCallback(async () => {
    if (!Number.isFinite(dashboardId)) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/api/dashboards/${dashboardId}/runtime?user_name=${encodeURIComponent(USER_NAME)}`);
      if (!res.ok) {
        const text = await res.text();
        throw new Error(text || 'Failed to load dashboard');
      }
      const data = await res.json();
      setDashboard({
        id: data.id,
        name: data.name,
        visualizations: Array.isArray(data.visualizations) ? data.visualizations : [],
      });
      setExplainCache({});
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load dashboard');
      setDashboard(null);
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl, dashboardId]);

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  const updateVizSize = useCallback(async (viz: RuntimeViz, size: VizSize) => {
    if (!dashboard || viz.size === size) return;
    const previous = dashboard;
    const updated: DashboardRuntime = {
      ...dashboard,
      visualizations: dashboard.visualizations.map((v) => (v.id === viz.id ? { ...v, size } : v)),
    };
    setDashboard(updated);
    setSaving(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/dashboards/${dashboard.id}/visualizations/${viz.id}?user_name=${encodeURIComponent(USER_NAME)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ size }),
      });
      if (!res.ok) {
        const text = await res.text();
        throw new Error(text || 'Failed to save size');
      }
    } catch {
      setDashboard(previous);
    } finally {
      setSaving(false);
    }
  }, [apiBaseUrl, dashboard]);

  const persistOrder = useCallback(async (visualizations: RuntimeViz[]) => {
    if (!dashboard) return;
    const payload = visualizations.map((v, index) => ({ id: v.id, order_index: index + 1 }));
    await fetch(`${apiBaseUrl}/api/dashboards/${dashboard.id}/visualizations/reorder?user_name=${encodeURIComponent(USER_NAME)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items: payload }),
    });
  }, [apiBaseUrl, dashboard]);

  const moveViz = useCallback((fromId: number, toId: number) => {
    if (!dashboard || fromId === toId) return;
    const current = sortedVisualizations;
    const from = current.findIndex((v) => v.id === fromId);
    const to = current.findIndex((v) => v.id === toId);
    if (from < 0 || to < 0) return;

    const next = current.slice();
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    const reindexed = next.map((v, index) => ({ ...v, order_index: index + 1 }));
    setDashboard({ ...dashboard, visualizations: reindexed });
    persistOrder(reindexed).catch(() => {
      loadDashboard();
    });
  }, [dashboard, sortedVisualizations, persistOrder, loadDashboard]);

  const deleteVisualization = useCallback(async () => {
    if (!dashboard || deleteVizId == null) return;
    const vizId = deleteVizId;
    setDeleteVizId(null);
    setSaving(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/dashboards/${dashboard.id}/visualizations/${vizId}?user_name=${encodeURIComponent(USER_NAME)}`, {
        method: 'DELETE',
      });
      if (!res.ok) {
        throw new Error('Delete failed');
      }
      setDashboard({
        ...dashboard,
        visualizations: dashboard.visualizations.filter((v) => v.id !== vizId),
      });
    } catch {
      await loadDashboard();
    } finally {
      setSaving(false);
    }
  }, [apiBaseUrl, dashboard, deleteVizId, loadDashboard]);

  const openExplain = useCallback(async (viz: RuntimeViz) => {
    setExplainViz(viz);
    setExplainError(null);

    if (explainCache[viz.id]) {
      return;
    }

    const rows = extractRowsFromSpec(viz.vega_spec);
    if (rows.length === 0) {
      setExplainError('No visualization data is available to explain.');
      return;
    }

    setExplainLoading(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/dashboards/explain`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: viz.title,
          sql_query: viz.sql_query,
          viz_type: viz.viz_type,
          x_field: viz.x_field,
          y_field: viz.y_field,
          z_field: viz.z_field,
          rows,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(typeof data?.detail === 'string' ? data.detail : 'Failed to explain visualization');
      }
      setExplainCache((prev) => ({ ...prev, [viz.id]: data as ExplainResponse }));
    } catch (e) {
      setExplainError(e instanceof Error ? e.message : 'Failed to explain visualization');
    } finally {
      setExplainLoading(false);
    }
  }, [apiBaseUrl, explainCache]);

  const activeExplanation = explainViz ? explainCache[explainViz.id] : null;

  if (!Number.isFinite(dashboardId)) {
    return <div className="p-8 text-app-text">Invalid dashboard id.</div>;
  }

  return (
    <div className="flex flex-col h-screen w-full overflow-hidden bg-app-bg text-app-text">
      <Header />
      <main className="flex-1 overflow-y-auto px-4 py-4 md:px-6 md:py-5">
        <div className="mx-auto max-w-7xl space-y-4">
          <section className="rounded-xl border border-app-border bg-app-surface px-4 py-3 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <p className="text-xs uppercase tracking-wide text-app-text-muted">Analytics Dashboard</p>
                  <span className="rounded-full bg-app-selected-bg px-2 py-0.5 text-[11px] text-app-text-muted">
                    {sortedVisualizations.length} viz
                  </span>
                </div>
                <h1 className="truncate text-2xl font-semibold leading-tight">{dashboard?.name ?? 'Dashboard'}</h1>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={loadDashboard}
                  disabled={loading || saving}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-app-accent px-2.5 text-sm font-medium text-white disabled:opacity-60"
                  title="Refresh dashboard data"
                >
                  <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582M20 20v-5h-.581M5.07 15A8 8 0 0019 9M18.93 9A8 8 0 005 15" />
                  </svg>
                  <span className="hidden sm:inline">{loading ? 'Refreshing...' : 'Refresh Data'}</span>
                </button>
              </div>
            </div>
          </section>

          {error && (
            <div className="rounded-lg border border-red-400/50 bg-red-500/10 px-4 py-3 text-sm text-red-600 dark:text-red-300">
              {error}
            </div>
          )}

          {loading && (
            <div className="rounded-lg border border-app-border bg-app-surface px-4 py-10 text-center text-app-text-muted">
              Loading dashboard...
            </div>
          )}

          {!loading && sortedVisualizations.length === 0 && (
            <div className="rounded-lg border border-dashed border-app-border bg-app-surface px-4 py-10 text-center text-app-text-muted">
              No visualizations yet. Run a SQL query in chat and add it to this dashboard.
            </div>
          )}

          {!loading && sortedVisualizations.length > 0 && (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 auto-rows-min items-start">
              {sortedVisualizations.map((viz) => (
                <article
                  key={viz.id}
                  className={`self-start rounded-xl border border-app-border bg-app-surface shadow-sm ${sizeClass(viz.size)} ${draggingId === viz.id ? 'opacity-60' : ''}`}
                  draggable
                  onDragStart={() => setDraggingId(viz.id)}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={() => {
                    if (draggingId != null) moveViz(draggingId, viz.id);
                    setDraggingId(null);
                    setResizeMenuVizId(null);
                  }}
                  onDragEnd={() => {
                    setDraggingId(null);
                    setResizeMenuVizId(null);
                  }}
                >
                  <header className="relative flex items-center gap-2 border-b border-app-border px-2.5 py-2">
                    <h2 className="min-w-0 flex-1 truncate text-[15px] font-semibold leading-tight" title={viz.title}>{viz.title}</h2>
                    <div className="ml-auto flex items-center gap-0.5 rounded-md border border-app-border/80 bg-app-bg/40 px-1 py-0.5">
                      <span className="mr-1 hidden rounded-full bg-app-selected-bg px-2 py-0.5 text-[11px] text-app-text-muted sm:inline-flex">{viz.rows_count} rows</span>
                      <button type="button" onClick={() => openExplain(viz)} className="flex h-7 w-7 items-center justify-center rounded text-app-text-muted hover:bg-app-sidebar-item-hover" title="Explain visualization" disabled={!!viz.runtime_error}>
                        <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 3a7 7 0 00-4.95 11.95c.5.5.95 1.08 1.2 1.74L9 19h6l.75-2.31c.25-.66.7-1.24 1.2-1.74A7 7 0 0012 3zm-2 18h4m-3-8h2" /></svg>
                      </button>
                      <button type="button" onClick={() => setRawDataViz(viz)} className="flex h-7 w-7 items-center justify-center rounded text-app-text-muted hover:bg-app-sidebar-item-hover" title="Show raw data">
                        <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 5h18M3 12h18M3 19h18M8 5v14M16 5v14" /></svg>
                      </button>
                      <button type="button" onClick={() => setSqlViz(viz)} className="flex h-7 w-7 items-center justify-center rounded text-app-text-muted hover:bg-app-sidebar-item-hover" title="Show SQL">
                        <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 9h8M8 13h6m-9 8h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v14a2 2 0 002 2z" /></svg>
                      </button>
                      <div className="relative">
                        <button
                          type="button"
                          onClick={() => setResizeMenuVizId((current) => current === viz.id ? null : viz.id)}
                          className="flex h-7 w-7 items-center justify-center rounded text-app-text-muted hover:bg-app-sidebar-item-hover"
                          title={`Resize visualization (${viz.size})`}
                        >
                          <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 7h16M7 12h10M10 17h4" />
                          </svg>
                        </button>
                        {resizeMenuVizId === viz.id && (
                          <div className="absolute right-0 top-9 z-20 w-36 rounded-xl border border-app-border bg-app-surface p-1.5 shadow-xl">
                            {(['small', 'medium', 'large'] as VizSize[]).map((size) => (
                              <button
                                key={size}
                                type="button"
                                onClick={() => {
                                  updateVizSize(viz, size);
                                  setResizeMenuVizId(null);
                                }}
                                className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-sm capitalize ${
                                  viz.size === size
                                    ? 'bg-app-selected-bg font-semibold text-app-text'
                                    : 'text-app-text-muted hover:bg-app-sidebar-item-hover'
                                }`}
                              >
                                <span>{size}</span>
                                {viz.size === size && (
                                  <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                                  </svg>
                                )}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                      <button type="button" onClick={() => setMinimized((prev) => ({ ...prev, [viz.id]: !prev[viz.id] }))} className="flex h-7 w-7 items-center justify-center rounded text-app-text-muted hover:bg-app-sidebar-item-hover" title={minimized[viz.id] ? 'Expand' : 'Minimize'}>
                        <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d={minimized[viz.id] ? 'M12 4v16m8-8H4' : 'M20 12H4'} /></svg>
                      </button>
                      <button type="button" onClick={() => setFullscreenViz(viz)} className="flex h-7 w-7 items-center justify-center rounded text-app-text-muted hover:bg-app-sidebar-item-hover" title="Fullscreen">
                        <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 8V4h4M20 8V4h-4M4 16v4h4M20 16v4h-4" /></svg>
                      </button>
                      <button type="button" onClick={() => setDeleteVizId(viz.id)} className="flex h-7 w-7 items-center justify-center rounded text-red-500 hover:bg-red-500/10" title="Delete">
                        <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" /></svg>
                      </button>
                    </div>
                  </header>

                  {!minimized[viz.id] && (
                    <div className="p-2.5">
                      {viz.runtime_error ? (
                        <div className="rounded border border-red-400/40 bg-red-500/10 px-3 py-2 text-xs text-red-600 dark:text-red-300">
                          {viz.runtime_error}
                        </div>
                      ) : (
                        <VegaLiteEmbed
                          spec={buildSizedSpec(viz.vega_spec, viz.size)}
                          minHeightClassName={vizMinHeightClass(viz.size)}
                        />
                      )}
                    </div>
                  )}
                </article>
              ))}
            </div>
          )}
        </div>
      </main>

      {sqlViz && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onClick={() => setSqlViz(null)}>
          <div className="w-full max-w-3xl rounded-xl border border-app-border bg-app-surface p-4 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-lg font-semibold">{sqlViz.title}</h3>
              <button type="button" onClick={() => setSqlViz(null)} className="rounded p-1 hover:bg-app-sidebar-item-hover" aria-label="Close SQL modal">
                <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /></svg>
              </button>
            </div>
            <pre className="max-h-[60vh] overflow-auto rounded-lg border border-app-border bg-app-bg p-3 text-xs"><code>{sqlViz.sql_query}</code></pre>
          </div>
        </div>
      )}

      {rawDataViz && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onClick={() => setRawDataViz(null)}>
          <div className="w-full max-w-6xl rounded-xl border border-app-border bg-app-surface p-4 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 flex items-center justify-between gap-3">
              <div>
                <h3 className="text-lg font-semibold">{rawDataViz.title}</h3>
                <p className="text-sm text-app-text-muted">Raw query result</p>
              </div>
              <button type="button" onClick={() => setRawDataViz(null)} className="rounded p-1 hover:bg-app-sidebar-item-hover" aria-label="Close raw data modal">
                <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /></svg>
              </button>
            </div>
            <div className="max-h-[70vh] overflow-auto rounded-lg border border-app-border bg-app-bg p-3">
              {(() => {
                const rows = extractRowsFromSpec(rawDataViz.vega_spec);
                const columns = rows.length > 0 ? Object.keys(rows[0]) : [];
                if (rows.length === 0 || columns.length === 0) {
                  return <div className="px-2 py-8 text-center text-sm text-app-text-muted">No raw data available for this visualization.</div>;
                }
                return <PaginatedTable columns={columns} data={rows} pageSize={15} />;
              })()}
            </div>
          </div>
        </div>
      )}

      {explainViz && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onClick={() => { setExplainViz(null); setExplainError(null); }}>
          <div className="w-full max-w-3xl rounded-2xl border border-app-border bg-app-surface shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="border-b border-app-border px-5 py-4">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs font-semibold uppercase tracking-[0.18em] text-app-text-muted">Explain Visualization</p>
                  <h3 className="mt-1 truncate text-xl font-semibold">{explainViz.title}</h3>
                  <p className="mt-1 text-sm text-app-text-muted">
                    {explainViz.rows_count} row{explainViz.rows_count === 1 ? '' : 's'} analyzed
                  </p>
                </div>
                <button type="button" onClick={() => { setExplainViz(null); setExplainError(null); }} className="rounded p-1 hover:bg-app-sidebar-item-hover" aria-label="Close explain modal">
                  <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /></svg>
                </button>
              </div>
            </div>

            <div className="max-h-[70vh] overflow-y-auto px-5 py-4">
              {explainLoading && !activeExplanation ? (
                <div className="space-y-3">
                  <div className="rounded-2xl border border-app-border bg-app-bg/70 p-4">
                    <div className="h-3 w-28 animate-pulse rounded bg-app-border" />
                    <div className="mt-3 h-4 w-full animate-pulse rounded bg-app-border" />
                    <div className="mt-2 h-4 w-10/12 animate-pulse rounded bg-app-border" />
                  </div>
                  <div className="grid gap-3 md:grid-cols-2">
                    {[0, 1, 2, 3].map((item) => (
                      <div key={item} className="rounded-2xl border border-app-border bg-app-bg/70 p-4">
                        <div className="h-4 w-full animate-pulse rounded bg-app-border" />
                        <div className="mt-2 h-4 w-5/6 animate-pulse rounded bg-app-border" />
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="space-y-4">
                  {explainError && (
                    <div className="rounded-xl border border-red-400/50 bg-red-500/10 px-4 py-3 text-sm text-red-600 dark:text-red-300">
                      {explainError}
                    </div>
                  )}

                  {activeExplanation && (
                    <>
                      <section className="rounded-2xl border border-app-border bg-gradient-to-br from-app-selected-bg/70 via-app-surface to-app-bg px-4 py-4">
                        <div className="mb-2 flex items-center gap-2">
                          <span className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-app-accent/15 text-app-accent">
                            <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 10V3L4 14h7v7l9-11h-7z" /></svg>
                          </span>
                          <p className="text-sm font-semibold">Summary</p>
                        </div>
                        <p className="text-sm leading-6 text-app-text">{activeExplanation.overview}</p>
                      </section>

                      <section>
                        <div className="mb-2 flex items-center justify-between gap-2">
                          <h4 className="text-sm font-semibold uppercase tracking-wide text-app-text-muted">Key Insights</h4>
                          <span className="rounded-full bg-app-bg px-2 py-1 text-[11px] text-app-text-muted">
                            {activeExplanation.sample_size}/{activeExplanation.row_count} rows
                          </span>
                        </div>
                        {activeExplanation.insights.length > 0 ? (
                          <div className="grid gap-3 md:grid-cols-2">
                            {activeExplanation.insights.map((insight, index) => (
                              <div key={`${explainViz.id}-insight-${index}`} className="rounded-2xl border border-app-border bg-app-bg/70 px-4 py-3">
                                <p className="text-sm leading-6 text-app-text">{insight}</p>
                              </div>
                            ))}
                          </div>
                        ) : (
                          <div className="rounded-xl border border-dashed border-app-border px-4 py-4 text-sm text-app-text-muted">
                            No additional insights were generated for this visualization.
                          </div>
                        )}
                      </section>

                      {activeExplanation.caveats.length > 0 && (
                        <section className="rounded-2xl border border-app-border bg-app-bg/70 px-4 py-4">
                          <h4 className="mb-2 text-sm font-semibold uppercase tracking-wide text-app-text-muted">Notes</h4>
                          <div className="space-y-2">
                            {activeExplanation.caveats.map((note, index) => (
                              <p key={`${explainViz.id}-note-${index}`} className="text-sm leading-6 text-app-text-muted">
                                {note}
                              </p>
                            ))}
                          </div>
                        </section>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {fullscreenViz && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={() => setFullscreenViz(null)}>
          <div className="h-[90vh] w-[95vw] rounded-xl border border-app-border bg-app-surface p-4 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-lg font-semibold">{fullscreenViz.title}</h3>
              <button type="button" onClick={() => setFullscreenViz(null)} className="rounded p-1 hover:bg-app-sidebar-item-hover" aria-label="Close fullscreen">
                <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /></svg>
              </button>
            </div>
            <div className="h-[calc(90vh-4.5rem)] overflow-auto rounded-lg border border-app-border bg-app-bg p-2">
              <VegaLiteEmbed spec={buildSizedSpec(fullscreenViz.vega_spec, 'large')} />
            </div>
          </div>
        </div>
      )}

      {deleteVizId !== null && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onClick={() => setDeleteVizId(null)}>
          <div className="w-full max-w-sm rounded-xl border border-app-border bg-app-surface p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <h3 className="text-lg font-semibold">Delete visualization?</h3>
            <p className="mt-2 text-sm text-app-text-muted">This action cannot be undone.</p>
            <div className="mt-4 flex justify-end gap-2">
              <button type="button" onClick={() => setDeleteVizId(null)} className="rounded-lg border border-app-border px-3 py-2 text-sm hover:bg-app-sidebar-item-hover">
                Cancel
              </button>
              <button type="button" onClick={deleteVisualization} className="rounded-lg bg-red-600 px-3 py-2 text-sm text-white hover:bg-red-700">
                Delete
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
