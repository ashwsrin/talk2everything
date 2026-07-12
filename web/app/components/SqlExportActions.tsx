'use client';

import React, { useCallback, useMemo, useState } from 'react';
import Link from 'next/link';

const DEFAULT_DIRECT_DOWNLOAD_ROW_LIMIT = 100;

type SqlExportActionsProps = {
  apiBaseUrl: string;
  sqlQuery: string;
  userQuestion?: string | null;
  sourceType: 'nl2sql' | 'sandbox';
  conversationId: number | null;
  messageId?: string | null;
  columns: string[];
  data: Record<string, unknown>[];
  rowLimit?: number | null;
  truncated?: boolean;
};

type ExportStatus = {
  text: string;
  jobQueued: boolean;
};

async function parseResponse(response: Response) {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

function errorMessage(payload: unknown, fallback: string) {
  if (typeof payload === 'string' && payload) return payload;
  if (payload && typeof payload === 'object') {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      return detail.map((item) => {
        if (item && typeof item === 'object' && 'msg' in item) {
          return String((item as { msg?: unknown }).msg || '');
        }
        return String(item);
      }).filter(Boolean).join(', ');
    }
  }
  return fallback;
}

function csvCell(value: unknown): string {
  if (value === null || value === undefined) return '""';
  let text: string;
  if (typeof value === 'object') {
    try {
      text = JSON.stringify(value);
    } catch {
      text = String(value);
    }
  } else {
    text = String(value);
  }
  if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) {
    text = `'${text}`;
  }
  return `"${text.replace(/"/g, '""')}"`;
}

export function buildCsvContent(columns: string[], data: Record<string, unknown>[]): string {
  const header = columns.map(csvCell).join(',');
  const rows = data.map((row) => columns.map((column) => csvCell(row[column])).join(','));
  return `\uFEFF${[header, ...rows].join('\r\n')}`;
}

export function shouldQueueCsvExport(
  rowCount: number,
  rowLimit: number | null | undefined,
  truncated: boolean,
): boolean {
  const threshold = typeof rowLimit === 'number' && rowLimit > 0
    ? Math.floor(rowLimit)
    : DEFAULT_DIRECT_DOWNLOAD_ROW_LIMIT;
  return truncated || rowCount > threshold;
}

function downloadCsv(columns: string[], data: Record<string, unknown>[], sourceType: 'nl2sql' | 'sandbox') {
  const blob = new Blob([buildCsvContent(columns, data)], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
  anchor.href = url;
  anchor.download = `${sourceType}-results-${timestamp}.csv`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

export default function SqlExportActions({
  apiBaseUrl,
  sqlQuery,
  userQuestion,
  sourceType,
  conversationId,
  messageId,
  columns,
  data,
  rowLimit,
  truncated = false,
}: SqlExportActionsProps) {
  const [submitting, setSubmitting] = useState(false);
  const [status, setStatus] = useState<ExportStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  const resolvedColumns = useMemo(
    () => columns.length > 0 ? columns : Object.keys(data[0] || {}),
    [columns, data],
  );
  const canExport = useMemo(
    () => /^\s*(SELECT|WITH)\s/i.test(sqlQuery || '') && resolvedColumns.length > 0 && data.length > 0,
    [data.length, resolvedColumns.length, sqlQuery],
  );
  const queuesJob = shouldQueueCsvExport(data.length, rowLimit, truncated);

  const handleExport = useCallback(async () => {
    if (!canExport || submitting) return;
    setError(null);
    setStatus(null);

    if (!queuesJob) {
      downloadCsv(resolvedColumns, data, sourceType);
      setStatus({
        text: `Downloaded ${data.length} row${data.length === 1 ? '' : 's'}`,
        jobQueued: false,
      });
      return;
    }

    setSubmitting(true);
    try {
      const response = await fetch(`${apiBaseUrl}/api/sql/exports`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sql_query: sqlQuery,
          user_question: (userQuestion || '').trim() || null,
          source_type: sourceType,
          conversation_id: conversationId,
          message_id: messageId ? String(messageId) : null,
          submitted_by: 'John Doe',
        }),
      });
      const payload = await parseResponse(response);
      if (!response.ok) throw new Error(errorMessage(payload, 'Failed to submit export'));
      const jobId = payload && typeof payload === 'object' && 'job_id' in payload
        ? String((payload as { job_id?: unknown }).job_id || '')
        : '';
      setStatus({
        text: jobId ? 'Full export queued' : 'Export job queued',
        jobQueued: true,
      });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Failed to submit export');
    } finally {
      setSubmitting(false);
    }
  }, [
    apiBaseUrl,
    canExport,
    conversationId,
    data,
    messageId,
    queuesJob,
    resolvedColumns,
    sourceType,
    sqlQuery,
    submitting,
    userQuestion,
  ]);

  return (
    <div className="inline-flex flex-wrap items-center justify-end gap-2">
      <button
        type="button"
        disabled={!canExport || submitting}
        onClick={handleExport}
        className="inline-flex items-center gap-1.5 rounded-lg border border-app-border bg-app-surface px-3 py-1.5 text-xs font-medium text-app-text-muted shadow-sm transition-colors hover:bg-app-sidebar-item-hover hover:text-app-text disabled:cursor-not-allowed disabled:opacity-50"
        title={queuesJob ? 'Export the full result to object storage' : 'Download the displayed result as CSV'}
      >
        <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M12 3v12m0 0 4-4m-4 4-4-4M5 19h14" />
        </svg>
        {submitting ? 'Queuing export…' : queuesJob ? 'Export CSV' : 'Download CSV'}
      </button>
      {(status || error) && (
        <span aria-live="polite" className={`text-xs ${error ? 'text-red-600 dark:text-red-300' : 'text-app-text-muted'}`}>
          {error || status?.text}
          {!error && status?.jobQueued && (
            <>
              {' '}
              <Link href="/exports" className="font-medium text-app-accent hover:underline">
                View jobs
              </Link>
            </>
          )}
        </span>
      )}
    </div>
  );
}
