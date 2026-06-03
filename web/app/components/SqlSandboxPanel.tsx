'use client';

import { useState, useEffect, useCallback, useRef } from 'react';

// ---------------------------------------------------------------------------
// Validation (Layer 1 — client-side)
// ---------------------------------------------------------------------------
const _FORBIDDEN_SQL = /\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|EXECUTE|MERGE|CREATE)\b/i;

function validateReadOnlySql(sql: string): string | null {
    const s = (sql || '').trim();
    if (!s) return 'Query is empty';
    if (s.includes(';')) return 'Semicolons not allowed';
    if (!/^\s*(SELECT|WITH)\s/i.test(s)) return 'Must start with SELECT or WITH';
    if (_FORBIDDEN_SQL.test(s)) return 'Forbidden keyword detected (only SELECT allowed)';
    return null;
}

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------
interface SqlSandboxPanelProps {
    originalSql: string;
    apiBaseUrl: string;
    conversationId: number | null;
    messageId: string;
    messages: unknown[];
    userQuestion?: string;
    disableEdit?: boolean;
    dashboardsEnabled?: boolean;
    onSandboxRun: (editedSql: string) => void;
}

type DashboardOption = { id: number; name: string };

type DashboardSuggestion = {
    title: string;
    viz_type: string;
    x_field?: string | null;
    y_field?: string | null;
    z_field?: string | null;
    size: 'small' | 'medium' | 'large';
    vega_spec?: Record<string, unknown>;
};

function isRecord(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value);
}

function apiErrorMessage(data: unknown, fallback: string): string {
    if (isRecord(data) && typeof data.detail === 'string') return data.detail;
    if (typeof data === 'string' && data) return data;
    return fallback;
}

function normalizeSuggestion(value: unknown): DashboardSuggestion | null {
    if (!isRecord(value) || typeof value.viz_type !== 'string') return null;
    const rawSize = typeof value.size === 'string' ? value.size : 'medium';
    const size = rawSize === 'small' || rawSize === 'large' ? rawSize : 'medium';
    return {
        title: typeof value.title === 'string' ? value.title : 'Visualization',
        viz_type: value.viz_type,
        x_field: typeof value.x_field === 'string' ? value.x_field : null,
        y_field: typeof value.y_field === 'string' ? value.y_field : null,
        z_field: typeof value.z_field === 'string' ? value.z_field : null,
        size,
        vega_spec: isRecord(value.vega_spec) ? value.vega_spec : undefined,
    };
}

// ---------------------------------------------------------------------------
// Component — an editable SQL code viewer.
// Execution + analysis + new message creation is handled by the parent.
// ---------------------------------------------------------------------------
export default function SqlSandboxPanel({
    originalSql,
    apiBaseUrl,
    userQuestion,
    disableEdit = false,
    dashboardsEnabled = true,
    onSandboxRun,
}: SqlSandboxPanelProps) {
    const [isEditing, setIsEditing] = useState(false);
    const [editedSql, setEditedSql] = useState(originalSql);
    const [error, setError] = useState<string | null>(null);
    const [copied, setCopied] = useState(false);
    const [addModalOpen, setAddModalOpen] = useState(false);
    const [addLoading, setAddLoading] = useState(false);
    const [addSaving, setAddSaving] = useState(false);
    const [addError, setAddError] = useState<string | null>(null);
    const [addSuccess, setAddSuccess] = useState<string | null>(null);
    const [dashboards, setDashboards] = useState<DashboardOption[]>([]);
    const [suggestions, setSuggestions] = useState<DashboardSuggestion[]>([]);
    const [selectedSuggestionIndex, setSelectedSuggestionIndex] = useState(0);
    const [targetMode, setTargetMode] = useState<'existing' | 'new'>('existing');
    const [selectedDashboardId, setSelectedDashboardId] = useState<number | null>(null);
    const [newDashboardName, setNewDashboardName] = useState('');
    const [popoverStyle, setPopoverStyle] = useState<{ top: number; left: number; width: number; maxHeight: number } | null>(null);
    const textareaRef = useRef<HTMLTextAreaElement>(null);
    const rootRef = useRef<HTMLDivElement>(null);
    const addPopoverRef = useRef<HTMLDivElement>(null);
    const addButtonRef = useRef<HTMLButtonElement>(null);
    const userName = 'John Doe';

    // Focus textarea when entering edit mode
    useEffect(() => {
        if (isEditing && textareaRef.current) {
            textareaRef.current.focus();
        }
    }, [isEditing]);

    const copyToClipboard = useCallback(() => {
        navigator.clipboard.writeText(isEditing ? editedSql : originalSql).then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 2000);
        });
    }, [isEditing, editedSql, originalSql]);

    const startEditing = useCallback(() => {
        setEditedSql(originalSql);
        setIsEditing(true);
        setError(null);
    }, [originalSql]);

    const cancelEditing = useCallback(() => {
        setIsEditing(false);
        setError(null);
    }, []);

    const handleRun = useCallback(() => {
        const rejection = validateReadOnlySql(editedSql);
        if (rejection) { setError(rejection); return; }
        setError(null);
        setIsEditing(false);
        onSandboxRun(editedSql);
    }, [editedSql, onSandboxRun]);

    const parseResponse = useCallback(async (response: Response): Promise<unknown> => {
        const text = await response.text();
        if (!text) return null;
        try {
            return JSON.parse(text);
        } catch {
            return text;
        }
    }, []);

    const formatVizTypeLabel = useCallback((vizType: string): string => {
        const labels: Record<string, string> = {
            combo: 'Bar + Line',
            grouped_bar: 'Grouped Bar',
            stacked_bar: 'Stacked Bar',
            normalized_stacked_bar: '100% Stacked Bar',
            scatter_bubble: 'Scatter Bubble',
            kpi: 'KPI',
        };
        if (labels[vizType]) return labels[vizType];
        return (vizType || '')
            .split('_')
            .map((p) => p ? p[0].toUpperCase() + p.slice(1) : p)
            .join(' ');
    }, []);

    const loadSuggestions = useCallback(async () => {
        setAddLoading(true);
        setAddError(null);
        try {
            const response = await fetch(`${apiBaseUrl}/api/dashboards/suggestions?user_name=${encodeURIComponent(userName)}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sql_query: originalSql,
                    user_question: (userQuestion || '').trim() || undefined,
                }),
            });
            const data = await parseResponse(response);
            if (!response.ok) {
                throw new Error(apiErrorMessage(data, 'Failed to fetch dashboard suggestions'));
            }
            const dashboardList = isRecord(data) && Array.isArray(data.dashboards) ? data.dashboards : [];
            const suggestionList = isRecord(data) && Array.isArray(data.suggestions) ? data.suggestions : [];
            const normalizedDashboards = dashboardList
                .filter((d): d is DashboardOption => isRecord(d) && typeof d.id === 'number' && typeof d.name === 'string')
                .map((d) => ({ id: d.id, name: d.name }));
            const normalizedSuggestions = suggestionList
                .map(normalizeSuggestion)
                .filter((s): s is DashboardSuggestion => !!s);
            setDashboards(normalizedDashboards);
            setSuggestions(normalizedSuggestions);
            setSelectedSuggestionIndex(0);
            if (normalizedDashboards.length > 0) {
                setTargetMode('existing');
                setSelectedDashboardId(normalizedDashboards[0].id);
            } else {
                setTargetMode('new');
                setSelectedDashboardId(null);
            }
        } catch (e) {
            setAddError(e instanceof Error ? e.message : 'Failed to fetch dashboard suggestions');
        } finally {
            setAddLoading(false);
        }
    }, [apiBaseUrl, originalSql, userQuestion, parseResponse]);

    const openAddModal = useCallback(() => {
        setAddModalOpen(true);
        setAddError(null);
        setAddSuccess(null);
        setNewDashboardName('');
        loadSuggestions();
    }, [loadSuggestions]);

    const closeAddModal = useCallback(() => {
        setAddModalOpen(false);
        setAddLoading(false);
        setAddSaving(false);
    }, []);

    useEffect(() => {
        if (!addModalOpen) return;
        const onDocMouseDown = (event: MouseEvent) => {
            const target = event.target as Node;
            if (addPopoverRef.current?.contains(target)) return;
            if (rootRef.current?.contains(target)) return;
            closeAddModal();
        };
        document.addEventListener('mousedown', onDocMouseDown);
        return () => document.removeEventListener('mousedown', onDocMouseDown);
    }, [addModalOpen, closeAddModal]);

    useEffect(() => {
        if (!addModalOpen) return;
        const updatePlacement = () => {
            const buttonRect = addButtonRef.current?.getBoundingClientRect();
            if (!buttonRect) return;
            const viewportW = window.innerWidth || document.documentElement.clientWidth || 1280;
            const viewportH = window.innerHeight || document.documentElement.clientHeight || 900;
            const horizontalMargin = 8;
            const verticalGap = 8;
            const desiredWidth = viewportW < 640 ? viewportW - 16 : Math.min(480, viewportW - 16);
            const maxLeft = viewportW - desiredWidth - horizontalMargin;
            const left = Math.max(horizontalMargin, Math.min(buttonRect.right - desiredWidth, maxLeft));

            const availableBelow = viewportH - buttonRect.bottom - verticalGap - horizontalMargin;
            const availableAbove = buttonRect.top - verticalGap - horizontalMargin;
            const preferAbove = availableBelow < 320 && availableAbove > availableBelow;
            const maxHeight = Math.max(220, Math.min(520, preferAbove ? availableAbove : availableBelow));
            let top = preferAbove
                ? buttonRect.top - verticalGap - maxHeight
                : buttonRect.bottom + verticalGap;

            top = Math.max(horizontalMargin, Math.min(top, viewportH - maxHeight - horizontalMargin));
            setPopoverStyle({ top, left, width: desiredWidth, maxHeight });
        };

        updatePlacement();
        window.addEventListener('resize', updatePlacement);
        window.addEventListener('scroll', updatePlacement, true);
        return () => {
            window.removeEventListener('resize', updatePlacement);
            window.removeEventListener('scroll', updatePlacement, true);
        };
    }, [addModalOpen]);

    const saveToDashboard = useCallback(async () => {
        const suggestion = suggestions[selectedSuggestionIndex] || suggestions[0];
        if (!suggestion) {
            setAddError('No visualization suggestion available.');
            return;
        }
        setAddSaving(true);
        setAddError(null);
        setAddSuccess(null);
        try {
            let dashboardId = selectedDashboardId;
            if (targetMode === 'new') {
                const name = newDashboardName.trim();
                if (!name) {
                    throw new Error('Please enter a dashboard name.');
                }
                const createRes = await fetch(`${apiBaseUrl}/api/dashboards`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name, user_name: userName }),
                });
                const createData = await parseResponse(createRes);
                if (!createRes.ok) {
                    throw new Error(apiErrorMessage(createData, 'Failed to create dashboard'));
                }
                dashboardId = isRecord(createData) && typeof createData.id === 'number' ? createData.id : null;
            }
            if (!dashboardId) {
                throw new Error('Please select a dashboard.');
            }
            const createVizRes = await fetch(`${apiBaseUrl}/api/dashboards/${dashboardId}/visualizations?user_name=${encodeURIComponent(userName)}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    title: suggestion.title,
                    sql_query: originalSql,
                    viz_type: suggestion.viz_type,
                    x_field: suggestion.x_field,
                    y_field: suggestion.y_field,
                    z_field: suggestion.z_field,
                    size: suggestion.size || 'medium',
                    vega_spec: suggestion.vega_spec,
                }),
            });
            const vizData = await parseResponse(createVizRes);
            if (!createVizRes.ok) {
                throw new Error(apiErrorMessage(vizData, 'Failed to add visualization'));
            }
            setAddSuccess('Visualization added to dashboard.');
            setTimeout(() => {
                closeAddModal();
            }, 700);
        } catch (e) {
            setAddError(e instanceof Error ? e.message : 'Failed to save visualization');
        } finally {
            setAddSaving(false);
        }
    }, [suggestions, selectedSuggestionIndex, selectedDashboardId, targetMode, newDashboardName, apiBaseUrl, originalSql, closeAddModal, parseResponse]);

    return (
        <div ref={rootRef} className="relative my-2 border border-gray-600/50 rounded-lg overflow-visible">
            {/* Header */}
            <div className="flex items-center justify-between bg-gray-800 dark:bg-gray-900 px-3 py-1.5 border-b border-gray-600">
                <span className="text-xs font-mono text-gray-400 uppercase tracking-wide">SQL</span>
                <div className="flex items-center gap-1">
                    <button type="button" onClick={copyToClipboard}
                        className="p-1 rounded text-gray-400 hover:text-white hover:bg-gray-600 transition-colors" title="Copy">
                        {copied ? <span className="text-xs text-green-400">Copied!</span> : (
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h2m8 0h2a2 2 0 012 2v2m2 4a2 2 0 01-2 2h-8a2 2 0 01-2-2v-8a2 2 0 012-2h2" />
                            </svg>
                        )}
                    </button>
                    {!isEditing && dashboardsEnabled && (
                        <button
                            ref={addButtonRef}
                            type="button"
                            onClick={openAddModal}
                            className="p-1 rounded text-gray-400 hover:text-white hover:bg-gray-600 transition-colors"
                            title="Add to dashboard"
                        >
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 7h18M7 3v4m10-4v4M8 13h8M12 9v8m9 4H3a2 2 0 01-2-2V7a2 2 0 012-2h18a2 2 0 012 2v12a2 2 0 01-2 2z" />
                            </svg>
                        </button>
                    )}
                    {!isEditing && !disableEdit && (
                        <button type="button" onClick={startEditing}
                            className="px-2 py-0.5 rounded text-xs font-medium bg-blue-600 hover:bg-blue-500 text-white transition-colors flex items-center gap-1" title="Edit & Re-run this SQL">
                            <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                            </svg>
                            Edit &amp; Re-run
                        </button>
                    )}
                </div>
            </div>

            {/* SQL display or editor */}
            {isEditing ? (
                <div>
                    <textarea
                        ref={textareaRef}
                        value={editedSql}
                        onChange={(e) => setEditedSql(e.target.value)}
                        className="w-full bg-gray-700 dark:bg-gray-800 text-gray-100 text-sm font-mono p-4 focus:outline-none focus:ring-2 focus:ring-blue-500 resize-y"
                        rows={Math.max(4, editedSql.split('\n').length + 1)}
                        spellCheck={false}
                    />
                    <div className="flex items-center gap-2 px-3 py-2 bg-gray-800 dark:bg-gray-900 border-t border-gray-600">
                        <button type="button" onClick={handleRun}
                            className="px-3 py-1 rounded text-xs font-medium bg-green-600 hover:bg-green-500 text-white transition-colors flex items-center gap-1">
                            <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" /><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
                            Run Query
                        </button>
                        <button type="button" onClick={cancelEditing}
                            className="px-3 py-1 rounded text-xs font-medium bg-gray-600 hover:bg-gray-500 text-gray-200 transition-colors">Cancel</button>
                        <span className="text-xs text-gray-500 ml-auto">SELECT queries only</span>
                    </div>
                </div>
            ) : (
                <pre className="bg-gray-700 dark:bg-gray-800 p-4 whitespace-pre-wrap break-words [overflow-wrap:anywhere] overflow-x-hidden">
                    <code className="text-sm text-gray-100 whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{originalSql}</code>
                </pre>
            )}

            {/* Validation error */}
            {error && (
                <div className="px-3 py-2 bg-red-900/50 border-t border-red-700 text-red-300 text-xs">
                    ⚠️ {error}
                </div>
            )}

            {addModalOpen && (
                <div
                    ref={addPopoverRef}
                    className="fixed z-50"
                    style={popoverStyle ? {
                        top: `${popoverStyle.top}px`,
                        left: `${popoverStyle.left}px`,
                        width: `${popoverStyle.width}px`,
                    } : undefined}
                >
                    <div className="w-full rounded-xl border border-app-border bg-app-surface p-4 shadow-2xl backdrop-blur-sm">
                        <div className="mb-3 flex items-start justify-between gap-3">
                            <div>
                                <h3 className="text-base font-semibold text-app-text">Add To Dashboard</h3>
                                <p className="mt-0.5 text-xs text-app-text-muted">Save this SQL result as a chart card.</p>
                            </div>
                            <button type="button" onClick={closeAddModal} className="rounded p-1 text-app-text-muted hover:bg-app-sidebar-item-hover" aria-label="Close">
                                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                                </svg>
                            </button>
                        </div>

                        {addLoading && <p className="text-sm text-app-text-muted">Loading suggestions...</p>}

                        {!addLoading && (
                            <div
                                className="space-y-3 overflow-y-auto pr-1"
                                style={popoverStyle ? { maxHeight: `${Math.max(180, popoverStyle.maxHeight - 88)}px` } : undefined}
                            >
                                <div>
                                    <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-app-text-muted">Suggested Visualization</p>
                                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                                        {suggestions.map((s, i) => (
                                            <button
                                                key={`${s.viz_type}-${i}`}
                                                type="button"
                                                onClick={() => setSelectedSuggestionIndex(i)}
                                                className={`rounded-lg border px-3 py-2 text-left transition-colors ${i === selectedSuggestionIndex ? 'border-app-accent bg-app-selected-bg' : 'border-app-border hover:bg-app-sidebar-item-hover'}`}
                                            >
                                                <div className="flex items-center justify-between gap-2">
                                                    <p className="text-sm font-medium text-app-text">{formatVizTypeLabel(s.viz_type)}</p>
                                                    {i === selectedSuggestionIndex && (
                                                        <span className="rounded-full bg-app-accent/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-app-accent">
                                                            Selected
                                                        </span>
                                                    )}
                                                </div>
                                                <p className="mt-1 text-xs text-app-text-muted truncate" title={s.title}>{s.title}</p>
                                            </button>
                                        ))}
                                    </div>
                                    {suggestions.length === 0 && (
                                        <p className="text-sm text-app-text-muted">No suggestions returned for this query.</p>
                                    )}
                                </div>

                                <div>
                                    <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-app-text-muted">Target Dashboard</p>
                                    <div className="flex flex-wrap gap-2">
                                        <button
                                            type="button"
                                            onClick={() => setTargetMode('existing')}
                                            className={`rounded-lg border px-3 py-1.5 text-sm transition-colors ${targetMode === 'existing' ? 'border-app-accent bg-app-selected-bg text-app-text' : 'border-app-border text-app-text-muted hover:bg-app-sidebar-item-hover'}`}
                                        >
                                            Existing
                                        </button>
                                        <button
                                            type="button"
                                            onClick={() => setTargetMode('new')}
                                            className={`rounded-lg border px-3 py-1.5 text-sm transition-colors ${targetMode === 'new' ? 'border-app-accent bg-app-selected-bg text-app-text' : 'border-app-border text-app-text-muted hover:bg-app-sidebar-item-hover'}`}
                                        >
                                            New
                                        </button>
                                    </div>
                                </div>

                                {targetMode === 'existing' ? (
                                    <div>
                                        <label className="mb-1 block text-sm text-app-text">Choose dashboard</label>
                                        <select
                                            value={selectedDashboardId ?? ''}
                                            onChange={(e) => setSelectedDashboardId(e.target.value ? Number(e.target.value) : null)}
                                            className="w-full rounded-lg border border-app-border bg-app-bg px-3 py-2 text-sm text-app-text"
                                        >
                                            {dashboards.length === 0 && <option value="">No dashboards yet</option>}
                                            {dashboards.map((d) => (
                                                <option key={d.id} value={d.id}>{d.name}</option>
                                            ))}
                                        </select>
                                    </div>
                                ) : (
                                    <div>
                                        <label className="mb-1 block text-sm text-app-text">New dashboard name (must be unique)</label>
                                        <input
                                            value={newDashboardName}
                                            onChange={(e) => setNewDashboardName(e.target.value)}
                                            className="w-full rounded-lg border border-app-border bg-app-bg px-3 py-2 text-sm text-app-text"
                                            placeholder="Ex: FY25 Profit Summary"
                                        />
                                    </div>
                                )}

                                {addError && (
                                    <div className="rounded-lg border border-red-400/50 bg-red-500/10 px-3 py-2 text-sm text-red-600 dark:text-red-300">
                                        {addError}
                                    </div>
                                )}
                                {addSuccess && (
                                    <div className="rounded-lg border border-green-400/50 bg-green-500/10 px-3 py-2 text-sm text-green-700 dark:text-green-300">
                                        {addSuccess}
                                    </div>
                                )}

                                <div className="flex justify-end gap-2 pt-1">
                                    <button type="button" onClick={closeAddModal} className="rounded-lg border border-app-border px-3 py-2 text-sm text-app-text hover:bg-app-sidebar-item-hover">
                                        Cancel
                                    </button>
                                    <button
                                        type="button"
                                        onClick={saveToDashboard}
                                        disabled={addSaving || addLoading || suggestions.length === 0}
                                        className="rounded-lg bg-app-accent px-3 py-2 text-sm font-medium text-white disabled:opacity-60"
                                    >
                                        {addSaving ? 'Saving...' : 'Add Visualization'}
                                    </button>
                                </div>
                            </div>
                        )}
                    </div>
                </div>
            )}
        </div>
    );
}
