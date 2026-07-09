'use client';

import { useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import Header from '../components/Header';
import { useApiConfig } from '../contexts/ApiConfigContext';

type AgentCard = {
  id: number;
  slug: string;
  name: string;
  description: string;
  icon_key: string;
  category: string;
};

export default function AgentsCenterPage() {
  const { apiBaseUrl } = useApiConfig();
  const router = useRouter();
  const [agents, setAgents] = useState<AgentCard[]>([]);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [startingId, setStartingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch(`${apiBaseUrl}/api/agents`)
      .then(async (response) => {
        if (!response.ok) throw new Error('Unable to load Agents Center');
        return response.json();
      })
      .then((rows) => setAgents(Array.isArray(rows) ? rows : []))
      .catch((e) => setError(e instanceof Error ? e.message : 'Unable to load Agents Center'))
      .finally(() => setLoading(false));
  }, [apiBaseUrl]);

  const filtered = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    if (!normalized) return agents;
    return agents.filter((agent) => `${agent.name} ${agent.description} ${agent.category}`.toLowerCase().includes(normalized));
  }, [agents, query]);

  const startConversation = async (agent: AgentCard) => {
    setStartingId(agent.id);
    setError(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/agents/${agent.id}/conversations`, { method: 'POST' });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || !payload.id) throw new Error(payload.detail || 'Unable to start conversation');
      router.push(`/?conversation=${payload.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Unable to start conversation');
      setStartingId(null);
    }
  };

  const viewConversations = (agent: AgentCard) => {
    router.push(`/?agent=${agent.id}`);
  };

  return (
    <div className="min-h-screen bg-app-bg text-app-text">
      <Header />
      <main className="mx-auto max-w-6xl px-6 py-10">
        <div className="mb-8 flex flex-col gap-5 md:flex-row md:items-end md:justify-between">
          <div>
            <p className="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-app-accent">Capability agents</p>
            <h1 className="text-3xl font-bold">Agents Center</h1>
            <p className="mt-2 max-w-2xl text-app-text-muted">Choose a purpose-built agent. Each conversation is limited to the capabilities configured for that agent.</p>
          </div>
          <label className="relative block w-full md:w-80">
            <span className="sr-only">Search agents</span>
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search agents" className="w-full rounded-xl border border-app-border bg-app-surface px-4 py-3 text-app-text outline-none focus:border-app-accent" />
          </label>
        </div>

        {error && <div className="mb-5 rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950/30 dark:text-red-200">{error}</div>}

        {loading ? (
          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">{Array.from({ length: 6 }).map((_, index) => <div key={index} className="h-52 animate-pulse rounded-2xl border border-app-border bg-app-surface" />)}</div>
        ) : filtered.length ? (
          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {filtered.map((agent) => (
              <article key={agent.id} className="group flex min-h-52 flex-col rounded-2xl border border-app-border bg-app-surface p-5 text-left shadow-sm transition hover:-translate-y-1 hover:border-app-accent/50 hover:shadow-lg">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-app-accent/10 text-xl text-app-accent" aria-hidden="true">✦</div>
                  <span className="rounded-full bg-app-bg px-2.5 py-1 text-xs text-app-text-muted">{agent.category || 'General'}</span>
                </div>
                <h2 className="mt-5 text-lg font-semibold">{agent.name}</h2>
                <p className="mt-2 line-clamp-3 flex-1 text-sm leading-6 text-app-text-muted">{agent.description || 'A configured capability agent.'}</p>
                <div className="mt-5 flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    onClick={() => startConversation(agent)}
                    disabled={startingId !== null}
                    className="rounded-lg bg-app-accent px-3 py-2 text-sm font-semibold text-white transition-opacity hover:opacity-90 disabled:cursor-wait disabled:opacity-60"
                  >
                    {startingId === agent.id ? 'Starting…' : 'Start conversation'}
                  </button>
                  <button
                    type="button"
                    onClick={() => viewConversations(agent)}
                    disabled={startingId !== null}
                    className="rounded-lg px-2 py-2 text-sm font-medium text-app-accent transition-colors hover:bg-app-accent/10 disabled:opacity-50"
                  >
                    View conversations →
                  </button>
                </div>
              </article>
            ))}
          </div>
        ) : (
          <div className="rounded-2xl border border-dashed border-app-border py-16 text-center text-app-text-muted">{agents.length ? 'No agents match your search.' : 'No agents have been published yet.'}</div>
        )}
      </main>
    </div>
  );
}
