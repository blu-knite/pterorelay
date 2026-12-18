export type Bot = {
    id: string | null; name: string | null; application_id: string | null;
    message_content: boolean | null; guild_count: number | null; latency_ms: number | null;
};
export type Problem = { kind: string; server: string | null; guild: string | null; message: string; since: string | null };
export type AgentInfo = {
    public_id: string; name: string; version: string | null; last_seen_at: string | null; server_uuid: string | null;
    bot: Bot | null; diagnostics: { problems?: Problem[]; relayed?: number; live?: number; websocket?: number } | null;
};
type GuildInfo = { id: number; name: string; integration_channel_id: string | null; notification_channel_id: string | null; channels: { discord_id: string; name: string; can_send: boolean; can_webhook: boolean }[] };
export type OverviewInfo = {
    agents: AgentInfo[]; guilds: GuildInfo[]; extension_version: string; invite_permissions: number;
    relayed_servers: number; linked_servers: number; servers?: Record<string, { name: string; identifier: string }>;
};
const card = 'prelay:grid prelay:gap-3 prelay:rounded-lg prelay:border prelay:border-border prelay:bg-card prelay:p-6 prelay:text-foreground';
const link = 'prelay:underline';

export function Diagnostics({ overview }: { overview: OverviewInfo }) {
    const problems = overview.agents.flatMap((agent) => (agent.diagnostics?.problems ?? []).map((problem) => ({ agent, problem })));
    const stats = overview.agents.map((agent) => agent.diagnostics).filter(Boolean);
    const server = (uuid: string | null) => uuid && overview.servers?.[uuid] ? overview.servers[uuid] : null;
    return <section className={card}>
        <h2 className="prelay:text-lg prelay:font-semibold">Diagnostics</h2>
        {stats.length > 0 && <p className="prelay:text-sm prelay:text-muted-foreground">
            Reading {stats.reduce((sum, item) => sum + (item?.relayed ?? 0), 0)} server console(s), {stats.reduce((sum, item) => sum + (item?.live ?? 0), 0)} working: {stats.reduce((sum, item) => sum + (item?.websocket ?? 0), 0)} via the Wings websocket, the rest by polling.
        </p>}
        {problems.length === 0 ? <p className="prelay:text-sm">✓ No problems reported by the agent.</p>
            : <ul className="prelay:grid prelay:gap-2 prelay:text-sm">{problems.map(({ agent, problem }, index) => {
                const target = server(problem.server);
                return <li key={`${agent.public_id}-${index}`} className="prelay:rounded prelay:border prelay:border-border prelay:p-3">
                    <div className="prelay:font-medium">{target ? <a className={link} href={`/server/${target.identifier}/discord`}>{target.name}</a> : problem.server ?? agent.name}</div>
                    <div>{problem.message}</div>
                    {problem.since && <div className="prelay:text-xs prelay:text-muted-foreground">Since {new Date(problem.since).toLocaleString()}</div>}
                </li>;
            })}</ul>}
    </section>;
}
