'use client';

import Header from '../components/Header';
import SqlExportJobsTable from '../components/SqlExportJobsTable';
import { useApiConfig } from '../contexts/ApiConfigContext';

const USER_NAME = 'John Doe';

export default function ExportsPage() {
  const { apiBaseUrl } = useApiConfig();

  return (
    <div className="flex min-h-screen flex-col bg-app-bg text-app-text">
      <Header />
      <main className="flex-1 overflow-auto">
        <div className="mx-auto w-full max-w-[1800px] px-6 py-6">
          <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="text-xs uppercase tracking-wide text-app-text-muted">SQL Exports</p>
              <h1 className="text-2xl font-semibold">Generated Files</h1>
            </div>
            <p className="text-sm text-app-text-muted">Showing export jobs for {USER_NAME}</p>
          </div>
          <SqlExportJobsTable apiBaseUrl={apiBaseUrl} submittedBy={USER_NAME} limit={100} />
        </div>
      </main>
    </div>
  );
}
