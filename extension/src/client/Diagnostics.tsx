import { useEffect, useMemo, useState } from 'react';
import { http, httpErrorToHuman, toast } from '@pterodactyl/sdk';

export type Bot = {
    id: string | null; name: string | null; application_id: string | null;
    message_content: boolean | null; guild_count: number | null; latency_ms: number | null;
};
export type Problem = { kind: string; severity?: 'warning' | 'error'; server: string | null; guild: string | null; message: string; since: string | null };
export type DiagnosticHistory = { id: number; kind: string; severity: 'warning' | 'error'; server: string | null; guild: string | null; message: string; first_seen_at: string; last_seen_at: string; resolved_at: string | null };
type DiagnosticHistoryRow = { agent: { public_id: string; name: string }; event: DiagnosticHistory };
type DiagnosticHistoryPage = { data: DiagnosticHistoryRow[]; kinds: string[]; current_page: number; last_page: number; per_page: number; total: number };
export type AgentInfo = {
    public_id: string; name: string; version: string | null; last_seen_at: string | null; server_uuid: string | null;
    bot: Bot | null; diagnostics: { problems?: Problem[]; relayed?: number; live?: number; websocket?: number } | null;
    diagnostic_history?: DiagnosticHistory[];
};
type GuildInfo = { id: number; name: string; integration_channel_id: string | null; notification_channel_id: string | null; channels: { discord_id: string; name: string; can_send: boolean; can_webhook: boolean }[] };
export type OverviewInfo = {
    agents: AgentInfo[]; guilds: GuildInfo[]; invite_permissions: number;
    relayed_servers: number; linked_servers: number; servers?: Record<string, { name: string; identifier: string }>;
};
const card = 'prelay:grid prelay:gap-3 prelay:rounded-lg prelay:border prelay:border-border prelay:bg-card prelay:p-6 prelay:text-foreground';
const link = 'prelay:underline';
const control = 'prelay:min-h-9 prelay:rounded prelay:border prelay:border-border prelay:bg-background prelay:px-3 prelay:text-sm prelay:text-foreground';

export function Diagnostics({ overview }: { overview: OverviewInfo }) {
    const [agentFilter, setAgentFilter] = useState('all');
    const [kindFilter, setKindFilter] = useState('all');
    const [severityFilter, setSeverityFilter] = useState('all');
    const [query, setQuery] = useState('');
    const [historyAgentFilter, setHistoryAgentFilter] = useState('all');
    const [historyStatus, setHistoryStatus] = useState('all');
    const [historySeverity, setHistorySeverity] = useState('all');
    const [historyKind, setHistoryKind] = useState('all');
    const [historyQuery, setHistoryQuery] = useState('');
    const [debouncedHistoryQuery, setDebouncedHistoryQuery] = useState('');
    const [historyPage, setHistoryPage] = useState(1);
    const [historyResult, setHistoryResult] = useState<DiagnosticHistoryPage | null>(null);
    const [historyLoading, setHistoryLoading] = useState(true);
    const [historyError, setHistoryError] = useState<string | null>(null);
    const [historyRequestVersion, setHistoryRequestVersion] = useState(0);
    useEffect(() => {
        const timeout = window.setTimeout(() => setDebouncedHistoryQuery(historyQuery), 300);
        return () => window.clearTimeout(timeout);
    }, [historyQuery]);
    useEffect(() => {
        let cancelled = false;
        const load = async () => {
            setHistoryLoading(true);
            setHistoryError(null);
            try {
                const response = await http.get('/api/admin/extensions/pterorelay-discord/diagnostic-history', { params: {
                    page: historyPage, per_page: 25,
                    ...(historyAgentFilter !== 'all' ? { agent: historyAgentFilter } : {}),
                    ...(historyStatus !== 'all' ? { status: historyStatus } : {}),
                    ...(historySeverity !== 'all' ? { severity: historySeverity } : {}),
                    ...(historyKind !== 'all' ? { kind: historyKind } : {}),
                    ...(debouncedHistoryQuery.trim() ? { search: debouncedHistoryQuery.trim() } : {}),
                }});
                if (!cancelled) setHistoryResult(response.data);
            } catch (error) {
                if (!cancelled) {
                    setHistoryResult(null);
                    setHistoryError(httpErrorToHuman(error));
                }
            } finally {
                if (!cancelled) setHistoryLoading(false);
            }
        };
        void load();
        return () => { cancelled = true; };
    }, [historyAgentFilter, historyStatus, historySeverity, historyKind, debouncedHistoryQuery, historyPage, historyRequestVersion]);
    const entries = useMemo(() => overview.agents.flatMap((agent) =>
        (agent.diagnostics?.problems ?? []).map((problem) => ({ agent, problem })),
    ), [overview.agents]);
    const kinds = [...new Set(entries.map(({ problem }) => problem.kind))].sort();
    const filtered = entries.filter(({ agent, problem }) => {
        if (agentFilter !== 'all' && agent.public_id !== agentFilter) return false;
        if (kindFilter !== 'all' && problem.kind !== kindFilter) return false;
        const severity = problem.severity ?? (problem.kind === 'setup' ? 'warning' : 'error');
        if (severityFilter !== 'all' && severity !== severityFilter) return false;
        const needle = query.trim().toLocaleLowerCase();
        if (!needle) return true;
        return [agent.name, problem.kind, problem.message, problem.server ?? '', problem.guild ?? '']
            .some((value) => value.toLocaleLowerCase().includes(needle));
    });
    const groups = overview.agents.map((agent) => ({
        agent,
        problems: filtered.filter((entry) => entry.agent.public_id === agent.public_id).map((entry) => entry.problem),
    })).filter((group) => group.problems.length > 0);
    const stats = overview.agents.map((agent) => agent.diagnostics).filter(Boolean);
    const server = (uuid: string | null) => uuid && overview.servers?.[uuid] ? overview.servers[uuid] : null;
    return <section className={card}>
        <div className="prelay:flex prelay:flex-wrap prelay:items-center prelay:justify-between prelay:gap-2">
            <h2 className="prelay:text-lg prelay:font-semibold">Diagnostics</h2>
            <span className="prelay:text-sm prelay:text-muted-foreground">{filtered.length} of {entries.length} problem(s)</span>
        </div>
        {stats.length > 0 && <p className="prelay:text-sm prelay:text-muted-foreground">
            Reading {stats.reduce((sum, item) => sum + (item?.relayed ?? 0), 0)} server console(s), {stats.reduce((sum, item) => sum + (item?.live ?? 0), 0)} working: {stats.reduce((sum, item) => sum + (item?.websocket ?? 0), 0)} via the Wings websocket, the rest by polling.
        </p>}
        {entries.length > 0 && <div className="prelay:grid prelay:gap-2 prelay:md:grid-cols-[1fr_1fr_1fr_2fr]">
            <label className="prelay:grid prelay:gap-1 prelay:text-xs prelay:text-muted-foreground">Agent
                <select className={control} value={agentFilter} onChange={(event) => { setAgentFilter(event.target.value); }}>
                    <option value="all">All agents</option>
                    {overview.agents.map((agent) => <option key={agent.public_id} value={agent.public_id}>{agent.name}</option>)}
                </select>
            </label>
            <label className="prelay:grid prelay:gap-1 prelay:text-xs prelay:text-muted-foreground">Problem type
                <select className={control} value={kindFilter} onChange={(event) => setKindFilter(event.target.value)}>
                    <option value="all">All types</option>
                    {kinds.map((kind) => <option key={kind} value={kind}>{kind.replaceAll('_', ' ')}</option>)}
                </select>
            </label>
            <label className="prelay:grid prelay:gap-1 prelay:text-xs prelay:text-muted-foreground">Severity
                <select className={control} value={severityFilter} onChange={(event) => setSeverityFilter(event.target.value)}>
                    <option value="all">All severities</option>
                    <option value="error">Errors</option>
                    <option value="warning">Warnings</option>
                </select>
            </label>
            <label className="prelay:grid prelay:gap-1 prelay:text-xs prelay:text-muted-foreground">Search
                <input className={control} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Server, guild, or message" />
            </label>
        </div>}
        {entries.length === 0 ? <p className="prelay:text-sm">No problems reported by any agent.</p>
            : filtered.length === 0 ? <p className="prelay:text-sm prelay:text-muted-foreground">No problems match these filters.</p>
            : <div className="prelay:grid prelay:gap-4">{groups.map(({ agent, problems }) => <section key={agent.public_id} className="prelay:grid prelay:gap-2">
                <h3 className="prelay:text-sm prelay:font-semibold">{agent.name} <span className="prelay:font-normal prelay:text-muted-foreground">({problems.length})</span></h3>
                <ul className="prelay:grid prelay:gap-2 prelay:text-sm">{problems.map((problem, index) => {
                    const target = server(problem.server);
                    return <li key={`${agent.public_id}-${problem.kind}-${problem.server ?? 'global'}-${problem.since ?? index}-${index}`} className="prelay:rounded prelay:border prelay:border-border prelay:p-3">
                        <div className="prelay:flex prelay:flex-wrap prelay:items-center prelay:gap-2">
                            <span className={`prelay:rounded prelay:px-2 prelay:py-0.5 prelay:text-xs ${ (problem.severity ?? (problem.kind === 'setup' ? 'warning' : 'error')) === 'error' ? 'prelay:bg-destructive/10 prelay:text-destructive' : 'prelay:bg-muted prelay:text-muted-foreground' }`}>{(problem.severity ?? (problem.kind === 'setup' ? 'warning' : 'error')).toUpperCase()}</span>
                            <span className="prelay:rounded prelay:bg-muted prelay:px-2 prelay:py-0.5 prelay:text-xs">{problem.kind.replaceAll('_', ' ')}</span>
                            <span className="prelay:font-medium">{target ? <a className={link} href={`/server/${target.identifier}/discord`}>{target.name}</a> : problem.server ?? 'Agent-wide'}</span>
                            {problem.guild && <span className="prelay:text-xs prelay:text-muted-foreground">Guild {problem.guild}</span>}
                        </div>
                        <p className="prelay:mt-1">{problem.message}</p>
                        {problem.since && <div className="prelay:mt-1 prelay:text-xs prelay:text-muted-foreground">Since {new Date(problem.since).toLocaleString()}</div>}
                    </li>;
                })}</ul>
            </section>)}</div>}
        <section className="prelay:grid prelay:gap-3">
            <div className="prelay:flex prelay:flex-wrap prelay:items-center prelay:justify-between prelay:gap-2">
                <h3 className="prelay:text-sm prelay:font-semibold">Diagnostic history</h3>
                <span className="prelay:text-xs prelay:text-muted-foreground">{historyResult?.total ?? 0} event(s)</span>
            </div>
            <div className="prelay:grid prelay:gap-2 prelay:md:grid-cols-[1fr_1fr_1fr_1fr_2fr]">
                <label className="prelay:grid prelay:gap-1 prelay:text-xs prelay:text-muted-foreground">Agent
                    <select className={control} value={historyAgentFilter} onChange={(event) => { setHistoryAgentFilter(event.target.value); setHistoryPage(1); }}>
                        <option value="all">All agents</option>
                        {overview.agents.map((agent) => <option key={agent.public_id} value={agent.public_id}>{agent.name}</option>)}
                    </select>
                </label>
                <label className="prelay:grid prelay:gap-1 prelay:text-xs prelay:text-muted-foreground">Status
                    <select className={control} value={historyStatus} onChange={(event) => { setHistoryStatus(event.target.value); setHistoryPage(1); }}>
                        <option value="all">Active and resolved</option><option value="active">Active</option><option value="resolved">Resolved</option>
                    </select>
                </label>
                <label className="prelay:grid prelay:gap-1 prelay:text-xs prelay:text-muted-foreground">Type
                    <select className={control} value={historyKind} onChange={(event) => { setHistoryKind(event.target.value); setHistoryPage(1); }}>
                        <option value="all">All types</option>{(historyResult?.kinds ?? []).map((kind) => <option key={kind} value={kind}>{kind.replaceAll('_', ' ')}</option>)}
                    </select>
                </label>
                <label className="prelay:grid prelay:gap-1 prelay:text-xs prelay:text-muted-foreground">Severity
                    <select className={control} value={historySeverity} onChange={(event) => { setHistorySeverity(event.target.value); setHistoryPage(1); }}>
                        <option value="all">All severities</option><option value="error">Errors</option><option value="warning">Warnings</option>
                    </select>
                </label>
                <label className="prelay:grid prelay:gap-1 prelay:text-xs prelay:text-muted-foreground">Search history
                    <input className={control} value={historyQuery} onChange={(event) => { setHistoryQuery(event.target.value); setHistoryPage(1); }} placeholder="Agent, server, guild, or message" />
                </label>
            </div>
            {historyLoading ? <p className="prelay:text-sm prelay:text-muted-foreground">Loading history…</p>
                : historyError ? <div className="prelay:flex prelay:flex-wrap prelay:items-center prelay:gap-2">
                    <p className="prelay:text-sm prelay:text-destructive">Could not load diagnostic history: {historyError}</p>
                    <button type="button" className={control} onClick={() => setHistoryRequestVersion((version) => version + 1)}>Retry</button>
                </div>
                : !historyResult?.data?.length ? <p className="prelay:text-sm prelay:text-muted-foreground">No history events match these filters.</p>
                : <div className="prelay:grid prelay:gap-2">{historyResult.data.map(({ agent, event }) => {
                    const target = server(event.server);
                    return <details key={event.id} className="prelay:rounded prelay:border prelay:border-border">
                        <summary className="prelay:cursor-pointer prelay:list-none prelay:p-3">
                            <div className="prelay:flex prelay:flex-wrap prelay:items-center prelay:gap-2">
                                <span className={"prelay:rounded prelay:px-2 prelay:py-0.5 prelay:text-xs " + (event.severity === 'error' ? 'prelay:bg-destructive/10 prelay:text-destructive' : 'prelay:bg-muted prelay:text-muted-foreground')}>{event.severity.toUpperCase()}</span>
                                <span className="prelay:rounded prelay:bg-muted prelay:px-2 prelay:py-0.5 prelay:text-xs">{event.kind.replaceAll('_', ' ')}</span>
                                <span className="prelay:font-medium">{target ? <a className={link} href={"/server/" + target.identifier + "/discord"} onClick={(click) => click.stopPropagation()}>{target.name}</a> : event.server ?? 'Agent-wide'}</span>
                                <span className="prelay:rounded prelay:bg-muted prelay:px-2 prelay:py-0.5 prelay:text-xs">{event.resolved_at ? 'Resolved' : 'Active'}</span>
                                <span className="prelay:text-xs prelay:text-muted-foreground">{agent.name}</span>
                            </div>
                            <p className="prelay:mt-1 prelay:text-sm">{event.message}</p>
                        </summary>
                        <div className="prelay:border-t prelay:border-border prelay:px-3 prelay:py-2 prelay:text-xs prelay:text-muted-foreground">
                            {event.guild && <p>Guild: {event.guild}</p>}
                            <p>First seen: {new Date(event.first_seen_at).toLocaleString()}</p>
                            <p>Last seen: {new Date(event.last_seen_at).toLocaleString()}</p>
                            {event.resolved_at && <p>Resolved: {new Date(event.resolved_at).toLocaleString()}</p>}
                        </div>
                    </details>;
                })}</div>}
            <div className="prelay:flex prelay:items-center prelay:justify-between prelay:gap-2">
                <span className="prelay:text-xs prelay:text-muted-foreground">Page {historyResult?.current_page ?? 1} of {historyResult?.last_page ?? 1}</span>
                <div className="prelay:flex prelay:gap-2">
                    <button type="button" className={control} disabled={historyLoading || historyPage <= 1} onClick={() => setHistoryPage((page) => Math.max(1, page - 1))}>Previous</button>
                    <button type="button" className={control} disabled={historyLoading || !historyResult || historyPage >= historyResult.last_page} onClick={() => setHistoryPage((page) => page + 1)}>Next</button>
                </div>
            </div>
        </section>
    </section>;
}
