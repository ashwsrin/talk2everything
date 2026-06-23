'use client';

import React, { useCallback, useMemo, useState } from 'react';
import Link from 'next/link';

type SqlExportActionsProps = {
  apiBaseUrl: string;
  sqlQuery: string;
  userQuestion?: string | null;
  sourceType: 'nl2sql' | 'sandbox';
  conversationId: number | null;
  messageId?: string | null;
  compact?: boolean;
};

async function parseResponse(response: Response) {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

function errorMessage(payload: unknown, fallback: string) {
  if (typeof payload === 'string' && payload) return payload;
  if (payload && typeof payload === 'object') {
    const detail = (payload as any).detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) return detail.map((item) => item?.msg || String(item)).join(', ');
  }
  return fallback;
}

export default function SqlExportActions({
  apiBaseUrl,
  sqlQuery,
  userQuestion,
  sourceType,
  conversationId,
  messageId,
  compact = false,
}: SqlExportActionsProps) {
  const [submitting, setSubmitting] = useState(false);
  const [statusText, setStatusText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const canExport = useMemo(() => /^\s*(SELECT|WITH)\s/i.test(sqlQuery || ''), [sqlQuery]);

  const submitExport = useCallback(async () => {
    if (!canExport || submitting) return;
    setSubmitting(true);
    setError(null);
    setStatusText(null);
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
      const data = await parseResponse(response);
      if (!response.ok) throw new Error(errorMessage(data, 'Failed to submit export'));
      const jobId = data && typeof data === 'object' ? String((data as any).job_id || '') : '';
      setStatusText(jobId ? `Export job queued: ${jobId}` : 'Export job queued');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to submit export');
    } finally {
      setSubmitting(false);
    }
  }, [apiBaseUrl, canExport, conversationId, messageId, sourceType, sqlQuery, submitting, userQuestion]);

  const buttonClass = compact
    ? 'rounded bg-gray-600 px-2 py-0.5 text-xs font-medium text-white transition-colors hover:bg-gray-500 disabled:opacity-50'
    : 'rounded-lg bg-app-accent px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:opacity-90 disabled:opacity-50';

  return (
    <div className="inline-flex flex-wrap items-center gap-2">
      <button
        type="button"
        disabled={!canExport || submitting}
        onClick={submitExport}
        className={buttonClass}
        title="Export all rows to compressed CSV"
      >
        {submitting ? 'Exporting...' : 'Export CSV'}
      </button>
      {(statusText || error) && (
        <span className={`text-xs ${error ? 'text-red-600 dark:text-red-300' : 'text-app-text-muted'}`}>
          {error || statusText}
          {!error && (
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
