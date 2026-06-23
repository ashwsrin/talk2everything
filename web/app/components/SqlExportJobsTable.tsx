'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';

export type SqlExportJob = {
  job_id: string;
  source_type: string;
  conversation_id?: number | null;
  message_id?: string | null;
  user_question?: string | null;
  submitted_by?: string | null;
  status: string;
  object_name: string;
  file_name: string;
  retention_days: number;
  error_message?: string | null;
  created_at?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  expires_at?: string | null;
  deleted_at?: string | null;
};

type SqlExportJobsTableProps = {
  apiBaseUrl: string;
  submittedBy?: string;
  limit?: number;
};

export const sqlExportStatusClass = (status: string) => {
  const normalized = status.toUpperCase();
  if (normalized === 'SUCCEEDED') return 'border-green-500/30 bg-green-500/10 text-green-700 dark:text-green-300';
  if (normalized === 'FAILED') return 'border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300';
  if (normalized === 'RUNNING' || normalized === 'QUEUED') return 'border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-300';
  return 'border-gray-500/30 bg-gray-500/10 text-gray-700 dark:text-gray-300';
};

export const formatSqlExportDate = (value?: string | null, includeYear = false) => {
  if (!value) return '-';
  const date = new Date(`${value}${value.includes('Z') ? '' : 'Z'}`);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString([], {
    year: includeYear ? 'numeric' : undefined,
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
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

export default function SqlExportJobsTable({ apiBaseUrl, submittedBy, limit = 100 }: SqlExportJobsTableProps) {
  const [jobs, setJobs] = useState<SqlExportJob[]>([]);
  const [loading, setLoading] = useState(false);
  const [deletingJobId, setDeletingJobId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const hasActiveJobs = useMemo(
    () => jobs.some((job) => ['QUEUED', 'RUNNING'].includes(String(job.status || '').toUpperCase())),
    [jobs],
  );

  const refreshJobs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ limit: String(limit) });
      if (submittedBy) params.set('submitted_by', submittedBy);
      const response = await fetch(`${apiBaseUrl}/api/sql/exports?${params.toString()}`);
      const data = await parseResponse(response);
      if (!response.ok) throw new Error(errorMessage(data, 'Failed to load export jobs'));
      setJobs(Array.isArray(data?.jobs) ? data.jobs : []);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load export jobs');
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl, limit, submittedBy]);

  useEffect(() => {
    refreshJobs();
  }, [refreshJobs]);

  useEffect(() => {
    if (!hasActiveJobs) return;
    const timer = window.setInterval(() => {
      refreshJobs();
    }, 3500);
    return () => window.clearInterval(timer);
  }, [hasActiveJobs, refreshJobs]);

  const downloadJob = useCallback((job: SqlExportJob) => {
    window.location.href = `${apiBaseUrl}/api/sql/exports/${encodeURIComponent(job.job_id)}/download`;
  }, [apiBaseUrl]);

  const deleteJob = useCallback(async (job: SqlExportJob) => {
    setDeletingJobId(job.job_id);
    setError(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/sql/exports/${encodeURIComponent(job.job_id)}`, {
        method: 'DELETE',
      });
      const data = await parseResponse(response);
      if (!response.ok) throw new Error(errorMessage(data, 'Failed to delete export'));
      await refreshJobs();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to delete export');
    } finally {
      setDeletingJobId(null);
    }
  }, [apiBaseUrl, refreshJobs]);

  return (
    <div className="rounded-lg border border-app-border bg-app-surface">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-app-border px-4 py-3">
        <div>
          <h2 className="text-base font-semibold text-app-text">CSV Export Jobs</h2>
          <p className="text-xs text-app-text-muted">Generated files expire after their retention window.</p>
        </div>
        <button
          type="button"
          onClick={refreshJobs}
          disabled={loading}
          className="rounded-md border border-app-border px-3 py-1.5 text-sm text-app-text transition-colors hover:bg-app-sidebar-item-hover disabled:opacity-50"
        >
          {loading ? 'Refreshing...' : 'Refresh'}
        </button>
      </div>

      {error && (
        <div className="m-4 rounded-md border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-700 dark:text-red-300">
          {error}
        </div>
      )}

      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-app-border text-sm">
          <thead className="bg-app-bg">
            <tr className="text-left text-xs uppercase tracking-wide text-app-text-muted">
              <th className="px-4 py-3 font-semibold">Date</th>
              <th className="px-4 py-3 font-semibold">Job ID</th>
              <th className="px-4 py-3 font-semibold">Question</th>
              <th className="px-4 py-3 font-semibold">Source</th>
              <th className="px-4 py-3 font-semibold">Status</th>
              <th className="px-4 py-3 font-semibold">Expires</th>
              <th className="px-4 py-3 text-right font-semibold">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-app-border">
            {jobs.length === 0 && !loading ? (
              <tr>
                <td colSpan={7} className="px-4 py-10 text-center text-app-text-muted">
                  No export jobs yet.
                </td>
              </tr>
            ) : jobs.map((job) => {
              const status = String(job.status || '').toUpperCase();
              const canDownload = status === 'SUCCEEDED';
              const canDelete = status !== 'RUNNING' && status !== 'DELETED';
              return (
                <tr key={job.job_id} className="align-top hover:bg-app-sidebar-item-hover/40">
                  <td className="whitespace-nowrap px-4 py-3 text-app-text-muted">
                    {formatSqlExportDate(job.created_at, true)}
                  </td>
                  <td className="max-w-[220px] px-4 py-3">
                    <div
                      className="truncate font-mono text-xs text-app-text"
                      title={`Job ID: ${job.job_id}\nFile: ${job.file_name || '-'}`}
                    >
                      {job.job_id}
                    </div>
                    {job.error_message && (
                      <div className="mt-1 line-clamp-2 text-xs text-red-600 dark:text-red-300">{job.error_message}</div>
                    )}
                  </td>
                  <td className="min-w-[420px] max-w-[720px] px-4 py-3">
                    <div className="line-clamp-2 text-app-text-muted" title={job.user_question || ''}>
                      {job.user_question || '-'}
                    </div>
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-app-text-muted">
                    {job.source_type === 'sandbox' ? 'SQL Sandbox' : 'NL2SQL'}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3">
                    <span className={`rounded-full border px-2 py-0.5 text-xs font-semibold ${sqlExportStatusClass(status)}`}>
                      {status}
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-app-text-muted">
                    {status === 'DELETED' ? 'Deleted' : formatSqlExportDate(job.expires_at, true)}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-right">
                    <div className="inline-flex items-center gap-2">
                      <button
                        type="button"
                        disabled={!canDownload}
                        onClick={() => downloadJob(job)}
                        className="rounded-md border border-app-border px-3 py-1.5 text-xs font-medium text-app-text transition-colors hover:bg-app-bg disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        Download
                      </button>
                      <button
                        type="button"
                        disabled={!canDelete || deletingJobId === job.job_id}
                        onClick={() => deleteJob(job)}
                        className="rounded-md border border-red-500/30 px-3 py-1.5 text-xs font-medium text-red-600 transition-colors hover:bg-red-500/10 disabled:cursor-not-allowed disabled:opacity-40 dark:text-red-300"
                      >
                        {deletingJobId === job.job_id ? 'Deleting...' : 'Delete'}
                      </button>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
