import { useEffect, useState, type ChangeEvent } from 'react';
import { Button, Input, PageContentBlock, Spinner, http, httpErrorToHuman, toast, useExtensionTranslation } from '@pterodactyl/sdk';
import AgentDeploy from '../AgentDeploy';
import { Diagnostics, type AgentInfo, type OverviewInfo } from '../Diagnostics';

type Agent = AgentInfo;
type Overview = OverviewInfo & { agents: Agent[]; guilds: Guild[] };

export default function AdminSettings() {
    const { t } = useExtensionTranslation('messages');
    const [name, setName] = useState('PteroRelay agent');
    const [credentials, setCredentials] = useState<{agent_id: string; secret: string} | null>(null);
    const [overview, setOverview] = useState<Overview | null>(null);
    const [busy, setBusy] = useState(false);
    const load = async () => {
        try {
            const { data } = await http.get<Overview>('/api/admin/extensions/pterorelay-discord/overview');
            setOverview(data);
        } catch (error) {
            toast.error(httpErrorToHuman(error));
        }
    };
    useEffect(() => {
        void load();
        const interval = window.setInterval(() => { void load(); }, 30_000);
        return () => window.clearInterval(interval);
    }, []);
    const create = async () => {
        if (!name.trim() || busy) return;
        setBusy(true);
        try {
            const { data } = await http.post<{agent_id: string; secret: string}>('/api/admin/extensions/pterorelay-discord/agents', { name: name.trim() });
            setCredentials(data);
            toast.success('Agent credentials created. Save the secret now.');
            await load();
        } catch (error) {
            toast.error(httpErrorToHuman(error));
        } finally {
            setBusy(false);
        }
    };
    const remove = async (agent: Agent) => {
        if (!window.confirm(`Delete agent “${agent.name}”?`) || busy) return;
        setBusy(true);
        try {
            await http.delete(`/api/admin/extensions/pterorelay-discord/agents/${agent.public_id}`);
            setCredentials((current) => current?.agent_id === agent.public_id ? null : current);
            await load();
        } catch (error) {
            toast.error(httpErrorToHuman(error));
        } finally {
            setBusy(false);
        }
    };
    return <PageContentBlock title="PteroRelay Discord">
        <div className="prelay:grid prelay:gap-6">
            {overview && overview.agents.length > 0 && <Diagnostics overview={overview} />}
            <AgentDeploy agents={overview?.agents ?? []} invitePermissions={overview?.invite_permissions ?? 0} onDeployed={load} />
            <section className="prelay:grid prelay:gap-4 prelay:rounded-lg prelay:border prelay:border-border prelay:bg-card prelay:p-6 prelay:text-foreground">
                <h2 className="prelay:text-lg prelay:font-semibold">{t('agent')}</h2>
                <p className="prelay:text-sm prelay:text-muted-foreground">{t('agent_help')}</p>
                <div className="prelay:flex prelay:flex-col prelay:gap-3 prelay:sm:flex-row">
                    <Input value={name} maxLength={80} onChange={(event: ChangeEvent<HTMLInputElement>) => setName(event.target.value)} />
                    <Button disabled={busy || !name.trim()} onClick={create}>{t('create_agent')}</Button>
                </div>
                {credentials && <div className="prelay:grid prelay:gap-2">
                    <p className="prelay:text-sm prelay:font-semibold">Copy these values now. The secret cannot be shown again.</p>
                    <pre className="prelay:overflow-auto prelay:rounded prelay:bg-muted prelay:p-4 prelay:text-sm">{`PTERORELAY_AGENT_ID=${credentials.agent_id}\nPTERORELAY_AGENT_SECRET=${credentials.secret}`}</pre>
                    <Button onClick={() => setCredentials(null)}>I saved the secret</Button>
                </div>}
            </section>
            <section className="prelay:rounded-lg prelay:border prelay:border-border prelay:bg-card prelay:p-6 prelay:text-foreground">
                <h2 className="prelay:mb-4 prelay:text-lg prelay:font-semibold">Agents</h2>
                {!overview ? <Spinner centered /> : overview.agents.length === 0 ? <p className="prelay:text-sm prelay:text-muted-foreground">No agents have been created.</p> :
                    <div className="prelay:grid prelay:gap-3">{overview.agents.map((agent) => <div key={agent.public_id} className="prelay:flex prelay:items-center prelay:justify-between prelay:gap-4 prelay:rounded prelay:border prelay:border-border prelay:p-3">
                        <div><div className="prelay:font-medium">{agent.name}</div><div className="prelay:text-xs prelay:text-muted-foreground">{agent.version ?? 'Not connected'} · {agent.last_seen_at ? new Date(agent.last_seen_at).toLocaleString() : 'Never seen'}{agent.bot?.name ? ` · ${agent.bot.name}` : ''}{agent.server_uuid ? ' · runs as a panel server' : ''}</div></div>
                        <Button disabled={busy} onClick={() => void remove(agent)}>Delete</Button>
                    </div>)}</div>}
            </section>

        </div>
    </PageContentBlock>;
}

