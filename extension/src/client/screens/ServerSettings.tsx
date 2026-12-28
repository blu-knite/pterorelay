import { useEffect, useMemo, useState, type ChangeEvent } from 'react';
import { EventOutputEditor, type EventOutput } from '../components/EventOutputEditor';
import { Button, ServerContentBlock, Spinner, http, httpErrorToHuman, toast, useCurrentServerRequired, useExtensionTranslation } from '@pterodactyl/sdk';

type Channel = { discord_id: string; name: string; can_send: boolean; can_webhook: boolean };
type PatternKey = 'chat' | 'broadcast' | 'join' | 'leave' | 'advancement' | 'death' | 'server_ready' | 'server_stop';
type OutConfig = { template?: string | null; style?: string; escape?: string; max_length?: number; label?: string; strip?: string | null };
type InConfig = { strip_ansi?: boolean; line_prefix?: string | null; patterns?: Partial<Record<PatternKey, string | null>>; ignore?: string[]; custom_triggers?: Array<{ id: string; name: string; enabled: boolean; pattern: string; message: string; format?: 'plain' | 'embed' | 'webhook'; destination?: 'chat' | 'notification'; color?: string; cooldown?: number; priority?: number }> };
type EmbedField = { name: string; value: string; inline?: boolean };
type EventStyle = { title?: string; color?: string; footer?: string; footer_icon?: string; thumbnail?: string; author_name?: string; author_icon?: string; fields?: EmbedField[]; output?: EventOutput };
type AdapterConfig = { out?: OutConfig; in?: InConfig; avatar_url?: string | null; events?: Record<string, EventStyle>; chat_pattern?: string };
type PresetStatus = 'verified' | 'likely' | 'unverified';
type AdapterEvent = {
    id: string; enabled?: boolean; embed: boolean; message?: string | null;
    embed_style?: EventStyle | null;
    webhook?: { name?: string; icon?: string } | null;
};
type Adapter = { id: string; name: string; notes?: string; status?: PresetStatus | null; capabilities: string[]; defaults: AdapterConfig; events?: AdapterEvent[] };
const STATUS_TEXT: Record<PresetStatus, string> = {
    verified: 'Verified against real server output.',
    likely: 'Based on documentation and other tools, not yet confirmed on a real server. Check your console with the line tester.',
    unverified: 'Best-effort patterns. Check your console with the line tester and adjust them under advanced settings.',
};
type EventKey = 'join' | 'leave' | 'death' | 'advancement' | 'broadcast' | 'server';
type Binding = {
    id: number; guild_name: string;
    available_channels: Channel[]; adapters: Adapter[]; game_adapter: string | null;
    adapter_config: AdapterConfig | null; event_colors: Partial<Record<EventKey, string>> | null;
    chat_enabled: boolean; integration_channel_id: string | null;
    /** Chat channels other relaying servers of this Discord server use; ids only. */
    used_channels?: string[];
    disabled_features: string[];
    /** Discord channel per module event; a missing event uses the chat channel. */
    event_channels?: Record<string, string> | null;
    /** Per event: sent by a webhook with this name and icon. Missing means the bot. */
    event_senders?: Record<string, EventSender> | null;
    /** Game to Discord: plain or embed, and the message template. */
    chat_in_options?: Partial<ChatInOptions> | null;
    /** Preset matching the server's egg or Docker image, only set while no game is chosen. */
    suggested_adapter?: { id: string; source: 'egg' | 'image'; value: string } | null;
    /** The bot's last heartbeat was within 90 seconds when the page loaded. */
    agent_online?: boolean;
    agent_last_seen_at?: string | null;
    /** Set while the bot is no longer in this Discord server. */
    guild_left_at?: string | null;
};
type Guild = { id: number; name: string };
/** Invite link of a deployed bot, for adding it to the customer's own Discord before /link. */
type Invite = { name: string; url: string };

const PATTERN_KEYS: PatternKey[] = ['chat', 'broadcast', 'join', 'leave', 'advancement', 'death', 'server_ready', 'server_stop'];
const STYLES = ['plain', 'minecraft_json', 'minecraft_legacy', 'terraria', 'unity_rich'];
const ESCAPES = ['none', 'json_string', 'double_quotes'];
const EVENT_DEFAULTS: Record<EventKey, string> = {
    join: '#57F287', leave: '#ED4245', death: '#4F545C', advancement: '#FEE75C', broadcast: '#EB459E', server: '#5865F2',
};
/** The modules shown as cards. Only modules the game supports are shown; a module's toggle is its feature. */
type ModuleDef = {
    feature: string; title: string; description: string;
    colors: EventKey[]; channels: { key: string; label: string }[]; note?: string; senders?: boolean; chatIn?: boolean;
};
type EventSender = { mode?: 'bot' | 'webhook'; name?: string; icon?: string };
type ChatInOptions = { format: 'plain' | 'embed'; sender: 'webhook' | 'bot' | 'named'; template: string; title: string; color: string; name: string; icon: string;
    author_name?: string; author_icon?: string; footer?: string; footer_icon?: string; thumbnail?: string; fields?: EmbedField[] };
const MODULES: ModuleDef[] = [
    { feature: 'chat_out', title: 'Discord → game', description: 'Send messages from the Discord chat channel into the game.',
        colors: [], channels: [{ key: 'chat', label: 'Chat channel (both directions)' }] },
    { feature: 'chat_in', title: 'Game → Discord', description: "Post in-game chat to the Discord chat channel, under the player's name.",
        colors: [], channels: [], note: 'Uses the chat channel set under Discord → game.', chatIn: true },
    { feature: 'join_leave', title: 'Join / leave', description: 'Post when players join or leave the server.',
        colors: ['join', 'leave'], senders: true, channels: [{ key: 'join', label: 'Join channel' }, { key: 'leave', label: 'Leave channel' }] },
    { feature: 'death', title: 'Deaths', description: 'Post when a player dies.',
        colors: ['death'], senders: true, channels: [{ key: 'death', label: 'Death channel' }] },
    { feature: 'advancements', title: 'Advancements', description: 'Post achievements and advancements.',
        colors: ['advancement'], senders: true, channels: [{ key: 'advancement', label: 'Advancement channel' }] },
    { feature: 'server_messages', title: 'Server messages', description: 'Post broadcasts and messages from the server.',
        colors: ['broadcast'], senders: true, channels: [{ key: 'broadcast', label: 'Broadcast channel' }] },
    { feature: 'server_status', title: 'Server start / stop', description: 'Post when the server starts, stops or crashes.',
        colors: ['server'], senders: true, channels: [{ key: 'server_status', label: 'Start / stop channel' }] },
];
function ModuleCard({ module, enabled, disabled, onToggle, colors, onColor, channels, channelValues, onChannel, senders, onSender, chatOutput, onChatOutput, outTemplate, onOutTemplate }: {
    module: ModuleDef; enabled: boolean; disabled?: boolean; onToggle: () => void;
    colors: Record<EventKey, string>; onColor: (key: EventKey, value: string) => void;
    senders: Record<string, EventSender>; onSender: (key: string, patch: Partial<EventSender>) => void;
    channels: { discord_id: string; name: string; can_send: boolean }[];
    channelValues: Record<string, string>; onChannel: (key: string, value: string) => void;
    chatOutput: EventOutput; onChatOutput: (value: EventOutput) => void;
    outTemplate?: string; onOutTemplate?: (value: string) => void;
}) {
    const hasOptions = module.colors.length > 0 || module.channels.length > 0 || Boolean(module.chatIn);
    return (
        <div className="prelay:grid prelay:content-start prelay:gap-3 prelay:rounded-lg prelay:border prelay:border-border prelay:bg-background prelay:p-4">
            <div className="prelay:flex prelay:items-center prelay:justify-between prelay:gap-3">
                <h4 className="prelay:font-semibold prelay:text-foreground">{module.title}</h4>
                <button type="button" role="switch" aria-checked={enabled} aria-label={`${module.title}: ${enabled ? 'on' : 'off'}`}
                    onClick={onToggle} disabled={disabled}
                    className={`prelay:relative prelay:h-6 prelay:w-11 prelay:shrink-0 prelay:rounded-full prelay:transition ${enabled ? 'prelay:bg-emerald-500' : 'prelay:bg-muted-foreground/40'}`}>
                    <span className={`prelay:absolute prelay:left-0.5 prelay:top-0.5 prelay:h-5 prelay:w-5 prelay:rounded-full prelay:bg-white prelay:transition ${enabled ? 'prelay:translate-x-5' : ''}`} />
                </button>
            </div>
            <p className="prelay:text-sm prelay:text-muted-foreground">{module.description}</p>
            {module.feature === 'chat_out' && onOutTemplate && (
                <label className="prelay:grid prelay:gap-1 prelay:text-sm">
                    <span className="prelay:text-muted-foreground">Pattern sent to the game</span>
                    <input className={fieldClass} disabled={disabled} maxLength={1000} value={outTemplate ?? ''} onChange={(change) => onOutTemplate(change.target.value)} />
                    <span className="prelay:text-xs prelay:text-muted-foreground">{'Fields: {username}, {content}, {author}, {message}, {label}, {role}, {line}. Empty uses the preset\'s.'}</span>
                </label>
            )}
            <details className="prelay:text-sm">
                <summary className="prelay:w-fit prelay:cursor-pointer prelay:select-none prelay:font-medium prelay:text-foreground">Other settings</summary>
                <div className="prelay:mt-3 prelay:grid prelay:gap-3">
                    {module.channels.map(({ key, label }) => {
                        const value = channelValues[key] ?? '';
                        const sender = senders[key] ?? {};
                        return (
                            <div key={key} className="prelay:grid prelay:gap-2">
                                <label className="prelay:grid prelay:gap-1">
                                    <span className="prelay:text-muted-foreground">{label}</span>
                                    <select className={fieldClass} value={value} disabled={disabled} onChange={(event) => onChannel(key, event.target.value)}>
                                        <option value="">Default (chat channel)</option>
                                        {channels.filter((channel) => channel.can_send).map((channel) => <option key={channel.discord_id} value={channel.discord_id}>{channel.name}</option>)}
                                    </select>
                                </label>
                                {module.senders && (
                                    <div className="prelay:grid prelay:gap-2 prelay:rounded-md prelay:border prelay:border-border prelay:p-2">
                                        <label className="prelay:grid prelay:gap-1">
                                            <span className="prelay:text-muted-foreground">Sent as</span>
                                            <select className={fieldClass} value={sender.mode ?? 'bot'} disabled={disabled}
                                                onChange={(event) => onSender(key, { mode: event.target.value as 'bot' | 'webhook' })}>
                                                <option value="bot">Bot</option>
                                                <option value="webhook">Webhook (name and icon)</option>
                                            </select>
                                        </label>
                                        {sender.mode === 'webhook' && (
                                            <>
                                                <input className={fieldClass} disabled={disabled} maxLength={80} placeholder="Name (blank uses the server name)"
                                                    value={sender.name ?? ''} onChange={(event) => onSender(key, { name: event.target.value })} />
                                                <input className={fieldClass} disabled={disabled} maxLength={500} placeholder="Icon URL (https, optional)"
                                                    value={sender.icon ?? ''} onChange={(event) => onSender(key, { icon: event.target.value })} />
                                            </>
                                        )}
                                    </div>
                                )}
                            </div>
                        );
                    })}
                    {module.chatIn && <EventOutputEditor value={chatOutput} onChange={onChatOutput} disabled={disabled} />}
                    {module.colors.map((key) => (
                        <label key={key} className="prelay:flex prelay:items-center prelay:gap-2 prelay:capitalize">
                            <input type="color" disabled={disabled} value={colors[key]} onChange={(event) => onColor(key, event.target.value.toUpperCase())} />
                            {key} colour
                        </label>
                    ))}
                    {!hasOptions && <span className="prelay:text-muted-foreground">{module.note ?? 'No other settings for this module.'}</span>}
                </div>
            </details>
        </div>
    );
}

/** Every embed option: author, title, colour, footer, thumbnail and fields. Used by events and game chat. */
function EmbedEditor({ value, onChange, disabled, showReset, onReset }: {
    value: EventStyle; onChange: (patch: Partial<EventStyle>) => void; disabled?: boolean;
    showReset?: boolean; onReset?: () => void;
}) {
    const fields = value.fields ?? [];
    const setField = (index: number, patch: Partial<EmbedField>) =>
        onChange({ fields: fields.map((field, position) => (position === index ? { ...field, ...patch } : field)) });
    const text = (label: string, key: keyof EventStyle, max: number) => (
        <label className="prelay:grid prelay:gap-1">
            <span className="prelay:text-muted-foreground">{label}</span>
            <input className={fieldClass} disabled={disabled} maxLength={max} value={(value[key] as string | undefined) ?? ''}
                onChange={(change) => onChange({ [key]: change.target.value } as Partial<EventStyle>)} />
        </label>
    );
    return (
        <div className="prelay:grid prelay:gap-3 prelay:rounded-md prelay:border prelay:border-border prelay:p-3">
            <span className="prelay:text-xs prelay:font-medium prelay:uppercase prelay:text-muted-foreground">Author</span>
            <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
                {text('Author name', 'author_name', 256)}
                {text('Author icon URL (https)', 'author_icon', 500)}
            </div>
            <span className="prelay:text-xs prelay:font-medium prelay:uppercase prelay:text-muted-foreground">Embed</span>
            <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
                {text('Title', 'title', 256)}
                <label className="prelay:flex prelay:items-center prelay:gap-2 prelay:self-end">
                    <input type="color" disabled={disabled} value={value.color ?? '#5865F2'} onChange={(change) => onChange({ color: change.target.value.toUpperCase() })} />
                    Colour
                </label>
                {text('Thumbnail URL (https)', 'thumbnail', 500)}
            </div>
            <span className="prelay:text-xs prelay:font-medium prelay:uppercase prelay:text-muted-foreground">Footer</span>
            <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
                {text('Footer text', 'footer', 256)}
                {text('Footer icon URL (https)', 'footer_icon', 500)}
            </div>
            <span className="prelay:text-xs prelay:font-medium prelay:uppercase prelay:text-muted-foreground">Fields</span>
            {fields.map((field, index) => (
                <div key={index} className="prelay:grid prelay:gap-1 prelay:rounded-md prelay:border prelay:border-border prelay:p-2">
                    <input className={fieldClass} disabled={disabled} maxLength={256} placeholder="Label" value={field.name}
                        onChange={(change) => setField(index, { name: change.target.value })} />
                    <input className={fieldClass} disabled={disabled} maxLength={1024} placeholder="Value, for example {map}" value={field.value}
                        onChange={(change) => setField(index, { value: change.target.value })} />
                    <label className="prelay:flex prelay:items-center prelay:gap-2">
                        <input type="checkbox" disabled={disabled} checked={Boolean(field.inline)} onChange={(change) => setField(index, { inline: change.target.checked })} />
                        Inline
                    </label>
                    <button type="button" disabled={disabled} className="prelay:w-fit prelay:underline"
                        onClick={() => onChange({ fields: fields.filter((_, position) => position !== index) })}>Remove field</button>
                </div>
            ))}
            <button type="button" disabled={disabled || fields.length >= 25} className="prelay:w-fit prelay:underline"
                onClick={() => onChange({ fields: [...fields, { name: 'Field', value: '{message}', inline: false }] })}>Add field</button>
            <span className="prelay:text-xs prelay:text-muted-foreground">{'Placeholders come from the message: {player}, {message}, {server}, and any named capture in the pattern.'}</span>
            {showReset && onReset && (
                <button type="button" disabled={disabled} className="prelay:w-fit prelay:underline" onClick={onReset}>Reset to the preset's embed</button>
            )}
        </div>
    );
}

/** Built-in events share the colour settings of the event colours. */
const BUILTIN_COLOR: Record<string, EventKey> = {
    join: 'join', leave: 'leave', death: 'death', advancement: 'advancement', broadcast: 'broadcast',
    server_ready: 'server', server_stop: 'server',
};

function humanEventName(id: string): string {
    return id.split('_').map((word) => word.charAt(0).toUpperCase() + word.slice(1)).join(' ');
}

type CustomTrigger = {
    id: string; name: string; enabled: boolean; pattern: string; message?: string;
    format?: 'plain' | 'embed' | 'webhook'; destination?: 'chat' | 'notification';
    color?: string; cooldown?: number; priority?: number;
    embed_style?: EventStyle; webhook?: { name?: string; icon?: string }; output?: EventOutput;
};

function customTriggerOutput(trigger: CustomTrigger): EventOutput {
    if (trigger.output) return trigger.output;
    const style = trigger.embed_style ?? {};
    const webhook = trigger.webhook ?? {};
    const format = trigger.format === 'embed' ? 'embed' : 'plain';
    const sender = trigger.format === 'webhook' || Object.keys(webhook).length > 0
        ? { mode: 'webhook' as const, ...(webhook.name ? { name: webhook.name } : {}), ...(webhook.icon ? { avatar_url: webhook.icon } : {}) }
        : { mode: 'bot' as const };
    if (format === 'plain') return { format, message: { content: trigger.message ?? '{line}' }, sender };
    return {
        format,
        message: { content: trigger.message ?? '{line}' },
        embed: {
            color: trigger.color ?? style.color ?? '#5865F2',
            title: style.title,
            description: trigger.message ?? '{line}',
            ...(style.author_name || style.author_icon ? { author: { name: style.author_name, icon_url: style.author_icon } } : {}),
            ...(style.fields?.length ? { fields: style.fields } : {}),
            ...(style.thumbnail ? { thumbnail: style.thumbnail } : {}),
            ...(style.footer || style.footer_icon ? { footer: { text: style.footer, icon_url: style.footer_icon } } : {}),
        },
        sender,
    };
}

function CustomTriggersEditor({ value, onChange, disabled }: {
    value: string; onChange: (value: string) => void; disabled?: boolean;
}) {
    let triggers: CustomTrigger[] = [];
    let parseError = '';
    try {
        const parsed: unknown = JSON.parse(value || '[]');
        if (!Array.isArray(parsed)) throw new Error('Custom triggers must be a JSON array.');
        triggers = parsed as CustomTrigger[];
    } catch (error) {
        parseError = (error as Error).message;
    }
    const update = (next: CustomTrigger[]) => onChange(JSON.stringify(next, null, 2));
    const patch = (index: number, values: Partial<CustomTrigger>) =>
        update(triggers.map((trigger, position) => position === index ? { ...trigger, ...values } : trigger));
    return <div className="prelay:grid prelay:gap-3">
        {parseError ? <div className="prelay:grid prelay:gap-2">
            <p className="prelay:text-sm prelay:text-destructive">Invalid trigger JSON: {parseError}. Fix it below before editing triggers.</p>
            <textarea className={monoClass + ' prelay:min-h-48 prelay:py-2'} value={value} disabled={disabled}
                onChange={(event) => onChange(event.target.value)} spellCheck={false} />
        </div> : <>
            {triggers.map((trigger, index) => <details key={trigger.id || index} className="prelay:grid prelay:gap-2 prelay:rounded-md prelay:border prelay:border-border prelay:p-3">
                <summary className="prelay:cursor-pointer prelay:font-medium">{trigger.name || trigger.id || `Trigger ${index + 1}`}{trigger.enabled === false ? ' · disabled' : ''}</summary>
                <div className="prelay:grid prelay:gap-2">
                    <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
                        <label className="prelay:grid prelay:gap-1">ID
                            <input className={fieldClass} maxLength={64} disabled={disabled} value={trigger.id ?? ''} onChange={(event) => patch(index, { id: event.target.value })} />
                        </label>
                        <label className="prelay:grid prelay:gap-1">Event name
                            <input className={fieldClass} maxLength={80} disabled={disabled} value={trigger.name ?? ''} onChange={(event) => patch(index, { name: event.target.value })} />
                        </label>
                    </div>
                    <label className="prelay:grid prelay:gap-1">Console pattern
                        <input className={monoClass} maxLength={500} disabled={disabled} value={trigger.pattern ?? ''} onChange={(event) => patch(index, { pattern: event.target.value })} />
                    </label>
                    <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-3">
                        <label className="prelay:flex prelay:items-center prelay:gap-2">
                            <input type="checkbox" disabled={disabled} checked={trigger.enabled !== false} onChange={(event) => patch(index, { enabled: event.target.checked })} /> Enabled
                        </label>
                        <label className="prelay:grid prelay:gap-1">Destination
                            <select className={fieldClass} disabled={disabled} value={trigger.destination ?? 'chat'} onChange={(event) => patch(index, { destination: event.target.value as 'chat' | 'notification' })}>
                                <option value="chat">Chat channel</option><option value="notification">Notification channel</option>
                            </select>
                        </label>
                        <label className="prelay:grid prelay:gap-1">Cooldown (seconds)
                            <input className={fieldClass} type="number" min={0} max={3600} disabled={disabled} value={trigger.cooldown ?? 0} onChange={(event) => patch(index, { cooldown: Number(event.target.value) })} />
                        </label>
                    </div>
                    <label className="prelay:grid prelay:gap-1">Priority (-100 to 100)
                        <input className={fieldClass} type="number" min={-100} max={100} disabled={disabled} value={trigger.priority ?? 0} onChange={(event) => patch(index, { priority: Number(event.target.value) })} />
                    </label>
                    <EventOutputEditor value={customTriggerOutput(trigger)} disabled={disabled}
                        onChange={(output) => patch(index, { output })} />
                    <button type="button" disabled={disabled} className="prelay:w-fit prelay:text-sm prelay:text-destructive prelay:underline"
                        onClick={() => update(triggers.filter((_, position) => position !== index))}>Remove trigger</button>
                </div>
            </details>)}
            <button type="button" disabled={disabled || triggers.length >= 50} className="prelay:w-fit prelay:text-sm prelay:underline"
                onClick={() => update([...triggers, {
                    id: `custom-${Date.now()}`, name: 'Custom event', enabled: true, pattern: '<{player}> {message}',
                    message: '{line}', format: 'plain', destination: 'chat', cooldown: 0, priority: 0,
                    output: { format: 'plain', message: { content: '{line}' }, sender: { mode: 'bot' } },
                }])}>Add custom trigger</button>
            <details className="prelay:text-sm">
                <summary className="prelay:w-fit prelay:cursor-pointer prelay:underline">Advanced: edit raw trigger JSON</summary>
                <textarea className={monoClass + ' prelay:min-h-48 prelay:py-2'} value={value} disabled={disabled}
                    onChange={(event) => onChange(event.target.value)} spellCheck={false} />
            </details>
        </>}
        <span className="prelay:text-xs prelay:text-muted-foreground">Patterns support templates, alternatives with ||, and regular expressions prefixed by ^ or re:. Output placeholders include {'{player}'}, {'{message}'}, {'{line}'}, {'{server}'}, numbered captures, and named captures.</span>
    </div>;
}

function ChatInOptionsBlock({ chatIn, onChatIn, disabled }: {
    chatIn: ChatInOptions; onChatIn: (patch: Partial<ChatInOptions>) => void; disabled?: boolean;
}) {
    return (
        <div className="prelay:grid prelay:gap-2 prelay:rounded-md prelay:border prelay:border-border prelay:p-2">
            <label className="prelay:grid prelay:gap-1">
                <span className="prelay:text-muted-foreground">Sent as</span>
                <select className={fieldClass} value={chatIn.sender} disabled={disabled} onChange={(change) => onChatIn({ sender: change.target.value as 'webhook' | 'bot' | 'named' })}>
                    <option value="webhook">Webhook (player's name and avatar)</option>
                    <option value="bot">Bot</option>
                    <option value="named">Webhook with name and icon</option>
                </select>
            </label>
            {chatIn.sender === 'named' && (
                <>
                    <label className="prelay:grid prelay:gap-1">
                        <span className="prelay:text-muted-foreground">Name</span>
                        <input className={fieldClass} disabled={disabled} maxLength={80} value={chatIn.name} onChange={(change) => onChatIn({ name: change.target.value })} />
                    </label>
                    <label className="prelay:grid prelay:gap-1">
                        <span className="prelay:text-muted-foreground">Icon URL (https)</span>
                        <input className={fieldClass} disabled={disabled} maxLength={500} value={chatIn.icon} onChange={(change) => onChatIn({ icon: change.target.value })} />
                    </label>
                </>
            )}
            <label className="prelay:grid prelay:gap-1">
                <span className="prelay:text-muted-foreground">Format</span>
                <select className={fieldClass} value={chatIn.format} disabled={disabled} onChange={(event) => onChatIn({ format: event.target.value as 'plain' | 'embed' })}>
                    <option value="plain">Plain message</option>
                    <option value="embed">Embed</option>
                </select>
            </label>
            {chatIn.format === 'embed' && <EmbedEditor value={chatIn} onChange={onChatIn} disabled={disabled} />}
            <label className="prelay:grid prelay:gap-1">
                <span className="prelay:text-muted-foreground">Message template</span>
                <input className={fieldClass} disabled={disabled} maxLength={500} value={chatIn.template} onChange={(event) => onChatIn({ template: event.target.value })} />
                <span className="prelay:text-xs prelay:text-muted-foreground">Fields: {'{player}'}, {'{message}'} (required), {'{server}'}, {'{rank}'}. Player names and messages are escaped.</span>
            </label>
        </div>
    );
}

/** One card per event of the game's preset: its switch, its format (from the preset), and its options. */
function EventCard({ event, enabled, disabled, onToggle, channels, channelValues, onChannel, chatIn, onChatIn, style, output, onOutput, overridden, chatPattern, onChatPattern }: {
    event: AdapterEvent; enabled: boolean; disabled?: boolean; onToggle: () => void;
    channels: { discord_id: string; name: string; can_send: boolean }[];
    channelValues: Record<string, string>; onChannel: (key: string, value: string) => void;
    chatIn: ChatInOptions; onChatIn: (patch: Partial<ChatInOptions>) => void;
    style: EventStyle; output: EventOutput; onOutput: (value: EventOutput) => void; overridden: boolean;
    chatPattern: string; onChatPattern: (value: string) => void;
}) {
    const isChat = event.id === 'chat';
    const value = channelValues[event.id] ?? '';
    const title = output.embed?.title || style.title || humanEventName(event.id);
    const channelName = value && channels.some((channel) => channel.discord_id === value)
        ? channels.find((channel) => channel.discord_id === value)?.name : 'chat channel';
    const summary = [isChat ? 'Game chat' : output.format === 'embed' ? 'Embed' : 'Plain message', channelName ?? 'chat channel', isChat ? (chatIn.sender === 'bot' ? 'Bot' : chatIn.sender === 'named' ? (chatIn.name || 'Named webhook') : 'Player identity') : output.sender?.mode === 'webhook' ? 'Webhook' : 'Bot'].join(' · ');
    return (
        <div className="prelay:grid prelay:content-start prelay:gap-3 prelay:rounded-lg prelay:border prelay:border-border prelay:bg-background prelay:p-4">
            <div className="prelay:flex prelay:items-center prelay:justify-between prelay:gap-3">
                <div className="prelay:grid">
                    <h4 className="prelay:font-semibold prelay:text-foreground">{title}</h4>
                    <span className="prelay:text-xs prelay:text-muted-foreground">{summary}{overridden ? ' · edited for this server' : ''}</span>
                </div>
                <button type="button" role="switch" aria-checked={enabled} aria-label={`${title}: ${enabled ? 'on' : 'off'}`}
                    onClick={onToggle} disabled={disabled}
                    className={`prelay:relative prelay:h-6 prelay:w-11 prelay:shrink-0 prelay:rounded-full prelay:transition ${enabled ? 'prelay:bg-emerald-500' : 'prelay:bg-muted-foreground/40'}`}>
                    <span className={`prelay:absolute prelay:left-0.5 prelay:top-0.5 prelay:h-5 prelay:w-5 prelay:rounded-full prelay:bg-white prelay:transition ${enabled ? 'prelay:translate-x-5' : ''}`} />
                </button>
            </div>
            {event.message && <p className="prelay:text-sm prelay:text-muted-foreground">{event.message}</p>}
            <details className="prelay:text-sm">
                <summary className="prelay:w-fit prelay:cursor-pointer prelay:select-none prelay:font-medium prelay:text-foreground">Other settings</summary>
                <div className="prelay:mt-3 prelay:grid prelay:gap-3">
                    {!isChat && <EventOutputEditor value={output} onChange={onOutput} disabled={disabled} />}
                    {event.embed && isChat && (
                        <span className="prelay:text-muted-foreground">Game chat uses the Game to Discord options below.</span>
                    )}
                    {!isChat && (
                        <label className="prelay:grid prelay:gap-1">
                            <span className="prelay:text-muted-foreground">Channel</span>
                            <select className={fieldClass} value={value} disabled={disabled} onChange={(change) => onChannel(event.id, change.target.value)}>
                                <option value="">Default (chat channel)</option>
                                {channels.filter((channel) => channel.can_send).map((channel) => <option key={channel.discord_id} value={channel.discord_id}>{channel.name}</option>)}
                            </select>
                        </label>
                    )}
                    {isChat && (
                        <label className="prelay:grid prelay:gap-1">
                            <span className="prelay:text-muted-foreground">Chat pattern (empty uses the preset's)</span>
                            <input className={fieldClass} disabled={disabled} maxLength={500} value={chatPattern} onChange={(change) => onChatPattern(change.target.value)} />
                            <span className="prelay:text-xs prelay:text-muted-foreground">{'Must capture (?P<player>…) and (?P<message>…). Colour codes are removed before matching; lines with (Terrorist), (Counter-Terrorist) or (Spectator) are skipped in the preset.'}</span>
                        </label>
                    )}
                    {isChat && <ChatInOptionsBlock chatIn={chatIn} onChatIn={onChatIn} disabled={disabled} />}
                </div>
            </details>
        </div>
    );
}

const fieldClass = 'prelay:min-h-10 prelay:w-full prelay:rounded prelay:border prelay:border-border prelay:bg-background prelay:px-3 prelay:text-foreground';
const monoClass = `${fieldClass} prelay:font-mono prelay:text-xs`;

export default function ServerSettings() {
    const { t } = useExtensionTranslation('messages');
    const server = useCurrentServerRequired();
    const [bindings, setBindings] = useState<Binding[] | null>(null);
    const [guilds, setGuilds] = useState<Guild[]>([]);
    const [selectedGuild, setSelectedGuild] = useState('');
    const [linkCode, setLinkCode] = useState('');
    const [canLinkAny, setCanLinkAny] = useState(false);
    const [canConsole, setCanConsole] = useState(false);
    const [busy, setBusy] = useState(false);
    const [invites, setInvites] = useState<Invite[]>([]);
    const [showLink, setShowLink] = useState(false);
    // Bumped after a successful save so the editor remounts and re-reads the stored binding.
    const [editorStamp, setEditorStamp] = useState(0);
    const base = `/api/client/servers/${server.attributes.identifier}/extensions/pterorelay-discord/settings`;
    const load = async () => {
        try {
            const { data } = await http.get<{ bindings: Binding[]; guilds: Guild[]; can_link_any?: boolean; can_console?: boolean; invites?: Invite[] }>(base);
            setBindings(data.bindings); setGuilds(data.guilds); setInvites(data.invites ?? []);
            setCanLinkAny(Boolean(data.can_link_any)); setCanConsole(Boolean(data.can_console));
        } catch (error) {
            toast.error(httpErrorToHuman(error));
            setBindings([]);
        }
    };
    useEffect(() => { void load(); }, [server.attributes.identifier]);
    if (!bindings) return <Spinner centered />;
    const link = async () => {
        if ((!selectedGuild && !linkCode.trim()) || busy) return;
        setBusy(true);
        try {
            await http.post(base, linkCode.trim() ? { code: linkCode.trim() } : { guild_id: Number(selectedGuild) });
            setSelectedGuild('');
            setLinkCode('');
            await load();
        } catch (error) {
            toast.error(httpErrorToHuman(error));
        } finally {
            setBusy(false);
        }
    };
    // The setup guide is open while nothing is linked; afterwards it folds into "Link another Discord server".
    const linked = bindings.length > 0;
    const step = 'prelay:flex prelay:size-6 prelay:shrink-0 prelay:items-center prelay:justify-center prelay:rounded-full prelay:border prelay:border-border prelay:text-xs';
    return <ServerContentBlock title={t('permissions')}>
        <div className="prelay:grid prelay:gap-6"><div className="prelay:grid prelay:gap-3 prelay:rounded-lg prelay:border prelay:border-border prelay:bg-card prelay:p-4 prelay:text-sm prelay:text-foreground">
            {linked
                ? <button type="button" className="prelay:w-fit prelay:text-sm prelay:underline" onClick={() => setShowLink(!showLink)}>{showLink ? 'Hide' : 'Link another Discord server'}</button>
                : <p>{t('no_guild')} Link your Discord server in three steps:</p>}
            {(!linked || showLink) && <ol className="prelay:grid prelay:gap-3">
                <li className="prelay:flex prelay:gap-3"><span className={step}>1</span><div className="prelay:grid prelay:gap-2">
                    <span>Add the bot to your Discord server.</span>
                    {invites.length > 0
                        ? <div className="prelay:flex prelay:flex-wrap prelay:gap-2">{invites.map((invite) => <a key={invite.url} href={invite.url} target="_blank" rel="noreferrer"
                            className="prelay:inline-flex prelay:min-h-10 prelay:items-center prelay:rounded prelay:border prelay:border-primary prelay:bg-primary/15 prelay:px-4 prelay:text-foreground">
                            {invites.length > 1 ? `Add ${invite.name}` : 'Add the bot to your Discord'}</a>)}</div>
                        : <span className="prelay:text-muted-foreground">The administrator has not deployed a Discord bot yet.</span>}
                </div></li>
                <li className="prelay:flex prelay:gap-3"><span className={step}>2</span>
                    <span>In your Discord, run <code>/link</code>. It needs the Manage Server permission and replies with a code.</span></li>
                <li className="prelay:flex prelay:gap-3"><span className={step}>3</span><div className="prelay:grid prelay:flex-1 prelay:gap-2">
                    <span>Enter the code here.</span>
                    <div className="prelay:flex prelay:flex-col prelay:gap-3 prelay:sm:flex-row">
                        <input className="prelay:min-h-10 prelay:flex-1 prelay:rounded prelay:border prelay:border-border prelay:bg-background prelay:px-3 prelay:font-mono prelay:text-foreground"
                            placeholder="Code from /link (e.g. ABCDE-23456)" value={linkCode} onChange={(event) => setLinkCode(event.target.value)} />
                        {canLinkAny && <select className="prelay:min-h-10 prelay:flex-1 prelay:rounded prelay:border prelay:border-border prelay:bg-background prelay:px-3 prelay:text-foreground" value={selectedGuild} disabled={Boolean(linkCode.trim())} onChange={(event) => setSelectedGuild(event.target.value)}><option value="">{t('select_guild')} (admin)</option>{guilds.map((guild) => <option key={guild.id} value={guild.id}>{guild.name}</option>)}</select>}
                        <Button disabled={busy || (!selectedGuild && !linkCode.trim())} onClick={() => void link()}>{t('link_server')}</Button>
                    </div>
                </div></li>
            </ol>}
        </div>{bindings.map((binding) => <div key={binding.id} className="prelay:grid prelay:gap-4">
            <BotStatusBanner binding={binding} onShowInvite={() => setShowLink(true)} />
            <IntegrationEditor key={`${binding.id}:${editorStamp}`} base={base} binding={binding} canConsole={canConsole}
                onSaved={async () => { await load(); setEditorStamp((count) => count + 1); }} />
        </div>)}</div>
    </ServerContentBlock>;
}

/** "5 minutes ago" style text for an ISO timestamp; "never" when there is none. */
function timeAgo(iso: string | null | undefined): string {
    const time = iso ? new Date(iso).getTime() : NaN;
    if (Number.isNaN(time)) return 'never';
    const seconds = Math.max(0, Math.round((Date.now() - time) / 1000));
    const units: [string, number][] = [['day', 86_400], ['hour', 3_600], ['minute', 60]];
    for (const [unit, size] of units) {
        const count = Math.floor(seconds / size);
        if (count >= 1) return `${count} ${unit}${count === 1 ? '' : 's'} ago`;
    }
    return 'just now';
}

/** Warning above a linked Discord server's settings while its bot is offline or no longer in that Discord server. */
function BotStatusBanner({ binding, onShowInvite }: { binding: Binding; onShowInvite: () => void }) {
    const box = 'prelay:rounded-lg prelay:border prelay:border-warning prelay:bg-warning/10 prelay:p-4 prelay:text-sm prelay:text-warning';
    if (binding.agent_online === false) {
        return <p className={box} role="alert">⚠ {binding.guild_name}: The Discord bot is offline (last seen {timeAgo(binding.agent_last_seen_at)}). Chat relay and Discord commands are paused until it is back. If this lasts, contact your host.</p>;
    }
    if (binding.guild_left_at) {
        return <p className={box} role="alert">⚠ {binding.guild_name}: The bot is no longer in this Discord server. Invite it again with the button above, or unlink this Discord server.{' '}
            <button type="button" className="prelay:underline" onClick={onShowInvite}>Show the invite button</button></p>;
    }
    return null;
}

type Advanced = {
    template: string; style: string; escape: string; max_length: string; label: string; strip: string;
    line_prefix: string; patterns: Record<PatternKey, string>; ignore: string; custom_triggers: string; avatar_url: string;
};

function advancedFrom(defaults: AdapterConfig, overrides: AdapterConfig | null): Advanced {
    const out = { ...(defaults.out ?? {}), ...(overrides?.out ?? {}) };
    const input = { ...(defaults.in ?? {}), ...(overrides?.in ?? {}) };
    const patterns = { ...(defaults.in?.patterns ?? {}), ...(overrides?.in?.patterns ?? {}) };
    return {
        template: out.template ?? '', style: out.style ?? 'plain', escape: out.escape ?? 'none',
        max_length: String(out.max_length ?? 256), label: out.label ?? '[Discord]', strip: out.strip ?? '',
        line_prefix: input.line_prefix ?? '',
        patterns: Object.fromEntries(PATTERN_KEYS.map((key) => [key, patterns[key] ?? ''])) as Record<PatternKey, string>,
        ignore: (input.ignore ?? []).join('\n'),
        custom_triggers: JSON.stringify(input.custom_triggers ?? [], null, 2),
        avatar_url: (overrides?.avatar_url ?? defaults.avatar_url) ?? '',
    };
}

/** Only the fields that differ from the preset are stored as overrides. */
function effectiveOutput(event: AdapterEvent, style: EventStyle, legacySender?: EventSender): EventOutput {
    if (style.output) return style.output;
    const mode = legacySender?.mode ?? (event.webhook ? 'webhook' : 'bot');
    const output: EventOutput = {
        format: event.embed ? 'embed' : 'plain',
        message: { content: event.message ?? '' },
        sender: mode === 'webhook'
            ? { mode, ...(legacySender?.name || event.webhook?.name ? { name: legacySender?.name ?? event.webhook?.name } : {}),
                ...(legacySender?.icon || event.webhook?.icon ? { avatar_url: legacySender?.icon ?? event.webhook?.icon } : {}) }
            : { mode: 'bot' },
    };
    if (event.embed) {
        output.embed = {
            color: style.color ?? '#5865F2',
            title: style.title,
            description: event.message ?? '',
            ...(style.author_name || style.author_icon ? { author: { name: style.author_name, icon_url: style.author_icon } } : {}),
            ...(style.fields ? { fields: style.fields } : {}),
            ...(style.thumbnail ? { thumbnail: style.thumbnail } : {}),
            ...(style.footer || style.footer_icon ? { footer: { text: style.footer, icon_url: style.footer_icon } } : {}),
        };
    }
    return output;
}

/** The embed style an event posts with: the panel's override if set, else the preset's. */
function effectiveStyle(event: AdapterEvent, overrides: Record<string, EventStyle>): EventStyle {
    return overrides[event.id] ?? event.embed_style ?? {};
}

/** Convert the pre-canonical Game → Discord settings into the shared event output contract. */
function effectiveChatOutput(chatIn: ChatInOptions, config: AdapterConfig | null, style: EventStyle): EventOutput {
    if (style.output) return style.output;
    const template = chatIn.template || '{message}';
    const sender: NonNullable<EventOutput['sender']> = chatIn.sender === 'bot'
        ? { mode: 'bot' }
        : chatIn.sender === 'named'
            ? { mode: 'webhook', ...(chatIn.name ? { name: chatIn.name } : {}), ...(chatIn.icon ? { avatar_url: chatIn.icon } : {}) }
            : { mode: 'webhook', name: '{player}', ...(config?.avatar_url ? { avatar_url: config.avatar_url } : {}) };
    const output: EventOutput = { format: chatIn.format, message: { content: template }, sender };
    if (chatIn.format === 'embed') {
        output.embed = {
            color: chatIn.color || '#5865F2',
            title: chatIn.title || undefined,
            description: template,
            ...(chatIn.author_name || chatIn.author_icon ? { author: { name: chatIn.author_name, icon_url: chatIn.author_icon } } : {}),
            ...(chatIn.fields?.length ? { fields: chatIn.fields } : {}),
            ...(chatIn.thumbnail ? { thumbnail: chatIn.thumbnail } : {}),
            ...(chatIn.footer || chatIn.footer_icon ? { footer: { text: chatIn.footer, icon_url: chatIn.footer_icon } } : {}),
        };
    }
    return output;
}

function withEventStyles(config: AdapterConfig | null, styles: Record<string, EventStyle>, chatPattern: string): AdapterConfig | null {
    const pattern = chatPattern.trim();
    if (Object.keys(styles).length === 0 && !pattern) return config;
    return {
        ...(config ?? {}),
        ...(Object.keys(styles).length ? { events: styles } : {}),
        ...(pattern ? { chat_pattern: pattern } : {}),
    };
}

function overridesFrom(defaults: AdapterConfig, form: Advanced): AdapterConfig | null {
    const base = advancedFrom(defaults, null);
    const out: OutConfig = {};
    if (form.template !== base.template) out.template = form.template;
    if (form.style !== base.style) out.style = form.style;
    if (form.escape !== base.escape) out.escape = form.escape;
    if (form.max_length !== base.max_length) out.max_length = Number(form.max_length);
    if (form.label !== base.label) out.label = form.label;
    if (form.strip !== base.strip) out.strip = form.strip;
    const input: InConfig = {};
    if (form.line_prefix !== base.line_prefix) input.line_prefix = form.line_prefix;
    const patterns: Partial<Record<PatternKey, string>> = {};
    PATTERN_KEYS.forEach((key) => { if (form.patterns[key] !== base.patterns[key]) patterns[key] = form.patterns[key]; });
    if (Object.keys(patterns).length) input.patterns = patterns;
    if (form.ignore !== base.ignore) input.ignore = form.ignore.split('\n').map((line) => line.trim()).filter(Boolean);
    const customTriggers = JSON.parse(form.custom_triggers || '[]');
    if (!Array.isArray(customTriggers)) throw new Error('Custom triggers must be a JSON array.');
    if (JSON.stringify(customTriggers) !== JSON.stringify((defaults.in?.custom_triggers ?? []))) input.custom_triggers = customTriggers;
    const config: AdapterConfig = {};
    if (Object.keys(out).length) config.out = out;
    if (Object.keys(input).length) config.in = input;
    if (form.avatar_url !== base.avatar_url) config.avatar_url = form.avatar_url || null;
    return Object.keys(config).length ? config : null;
}

/** Same rules as the agent (adapters/engine.py): templates, "||" alternatives, "re:"/"^" regexes. */
const AUTO_PREFIXES = [
    /^\[[^\]]*\d{1,2}:\d{2}[^\]]*\](?:\s*\[[^\]]*\])*\s*:?\s*/,
    /^L \d{2}\/\d{2}\/\d{4} - \d{2}:\d{2}:\d{2}:\s*/,
    /^\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}[ T]\d{1,2}:\d{2}(?::\d{2})?(?:[.,:]\d+)?(?:Z|[+-]\d{2}:?\d{2})?:?\s*(?:\[?(?:INFO|WARN(?:ING)?|ERROR|DEBUG)\]?:?\s*)?/,
    /^\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?:?\s*/,
];
const TEMPLATE_TOKENS: Record<string, string> = { player: '(?<player>.+?)', message: '(?<message>.+)', rank: '(?<rank>.+?)', '*': '.*?' };

function templateToRegex(template: string): string {
    const literal = (text: string) => text.split(/\s+/).map((chunk) => chunk.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')).join('\\s+');
    const used = new Set<string>();
    let position = 0;
    let source = '';
    for (const match of template.matchAll(/\{(player|message|rank|\*)\}/g)) {
        const name = match[1];
        source += literal(template.slice(position, match.index)) + (used.has(name) ? '.+?' : TEMPLATE_TOKENS[name]);
        if (name !== '*') used.add(name);
        position = (match.index ?? 0) + match[0].length;
    }
    return `^${source}${literal(template.slice(position))}$`;
}

/** Python named groups use (?P<name>…); JavaScript uses (?<name>…). */
function compilePattern(pattern: string): RegExp[] {
    const value = pattern.trim();
    const regex = (source: string) => new RegExp(source.replace(/\(\?P</g, '(?<').replace(/\(\?P=(\w+)\)/g, '\\k<$1>'));
    if (value.startsWith('re:')) return [regex(value.slice(3))];
    if (value.startsWith('^')) return [regex(value)];
    return value.split('||').map((item) => item.trim()).filter(Boolean).map((item) => new RegExp(templateToRegex(item)));
}

/** The console line as the patterns see it: last carriage-return segment, no colours, no prefix. */
function cleanLine(form: Advanced, line: string): string {
    const parts = line.replace(/[\r\n]+$/, '').split('\r');
    // eslint-disable-next-line no-control-regex
    let cleaned = (parts[parts.length - 1] ?? '').replace(/\x1b\[[0-9;?]*[ -/]*[@-~]/g, '');
    const prefixes = form.line_prefix.trim() === 'auto' ? AUTO_PREFIXES : form.line_prefix.trim() ? compilePattern(form.line_prefix) : [];
    for (const prefix of prefixes) {
        const stripped = cleaned.replace(prefix, '');
        if (stripped !== cleaned) { cleaned = stripped; break; }
    }
    return cleaned.trim();
}

/** Common chat shapes, used when the player name and message are not given. */
const CHAT_SHAPES: [RegExp, string][] = [
    [/^<[^>]+> .+$/, '<{player}> {message}'],
    [/^\[[^\]]+\] .+$/, '[{player}] {message}'],
    [/^[^:\s][^:]{0,40}: .+$/, '{player}: {message}'],
    [/^\S+ > .+$/, '{player} > {message}'],
];

/** Turn a sample console line into a template by replacing the player name and message. */
function suggestPattern(form: Advanced, line: string, kind: PatternKey, player: string, message: string): string | null {
    let template = cleanLine(form, line);
    if (!template) return null;
    if (!player.trim() && !message.trim()) {
        if (kind !== 'chat' && kind !== 'broadcast') return template;
        return CHAT_SHAPES.find(([shape]) => shape.test(template))?.[1] ?? null;
    }
    if (message.trim()) {
        const at = template.lastIndexOf(message.trim());
        if (at < 0) return null;
        template = `${template.slice(0, at)}{message}${template.slice(at + message.trim().length)}`;
    }
    if (player.trim()) {
        const at = template.indexOf(player.trim());
        if (at < 0) return null;
        template = `${template.slice(0, at)}{player}${template.slice(at + player.trim().length)}`;
    }
    return template;
}

type ExportedSetup = {
    format: 'pterorelay-game'; version: 1; game: string; overrides: AdapterConfig | null;
    event_colors: Partial<Record<EventKey, string>> | null;
    event_channels?: Record<string, string> | null;
    event_senders?: Record<string, EventSender> | null;
    chat_in_options?: Partial<ChatInOptions> | null;
    disabled_features: string[];
};

function testLine(form: Advanced, line: string): string {
    try {
        const cleaned = cleanLine(form, line);
        for (const ignore of form.ignore.split('\n').map((item) => item.trim()).filter(Boolean)) {
            if (compilePattern(ignore).some((pattern) => pattern.test(cleaned))) return `Ignored line: “${cleaned}”`;
        }
        for (const key of PATTERN_KEYS) {
            if (!form.patterns[key].trim()) continue;
            for (const pattern of compilePattern(form.patterns[key])) {
                const match = pattern.exec(cleaned);
                if (match) {
                    const groups = Object.entries(match.groups ?? {}).map(([name, value]) => `${name}=“${value ?? ''}”`).join(', ');
                    return `${key}${groups ? `: ${groups}` : ''}`;
                }
            }
        }
        return `No match for “${cleaned}”`;
    } catch (error) {
        return `Invalid pattern: ${(error as Error).message}`;
    }
}

function IntegrationEditor({ base, binding, canConsole, onSaved }: { base: string; binding: Binding; canConsole: boolean; onSaved: () => Promise<void> }) {
    const adapters = binding.adapters;
    const suggested = binding.game_adapter ? null : adapters.find((item) => item.id === binding.suggested_adapter?.id) ?? null;
    const [adapterId, setAdapterId] = useState(binding.game_adapter ?? suggested?.id ?? '');
    const adapter = useMemo(() => adapters.find((item) => item.id === adapterId) ?? null, [adapters, adapterId]);
    const [chatEnabled, setChatEnabled] = useState(binding.chat_enabled || (!binding.game_adapter && Boolean(suggested)));
    const [disabled, setDisabled] = useState<string[]>(binding.disabled_features ?? []);
    const toggleFeature = (feature: string) => setDisabled((current) => current.includes(feature) ? current.filter((item) => item !== feature) : [...current, feature]);
    const [colors, setColors] = useState<Record<EventKey, string>>({ ...EVENT_DEFAULTS, ...(binding.event_colors ?? {}) } as Record<EventKey, string>);
    const [eventChannels, setEventChannels] = useState<Record<string, string>>(binding.event_channels ?? {});
    const [eventStyles, setEventStyles] = useState<Record<string, EventStyle>>(binding.adapter_config?.events ?? {});
    const [chatPattern, setChatPattern] = useState<string>(binding.adapter_config?.chat_pattern ?? '');
    const [eventSenders, setEventSenders] = useState<Record<string, EventSender>>(binding.event_senders ?? {});
    const eventSendersToSave = Object.fromEntries(Object.entries(eventSenders).filter(([, sender]) => sender.mode !== undefined));
    const eventSendersPayload = Object.keys(eventSendersToSave).length ? eventSendersToSave : null;
    const [chatIn, setChatIn] = useState<ChatInOptions>({ format: 'plain', sender: 'webhook', template: '{message}', title: '', color: '#57F287', name: '', icon: '', ...(binding.chat_in_options ?? {}) } as ChatInOptions);
    const eventChannelsToSave = Object.keys(eventChannels).some((key) => eventChannels[key])
        ? Object.fromEntries(Object.entries(eventChannels).filter(([, value]) => value)) : null;
    const [form, setForm] = useState<Advanced>(() => advancedFrom(adapter?.defaults ?? {}, binding.adapter_config));
    const [showAdvanced, setShowAdvanced] = useState(false);
    const [sample, setSample] = useState('');
    const [suggestKind, setSuggestKind] = useState<PatternKey>('chat');
    const [suggestPlayer, setSuggestPlayer] = useState('');
    const [suggestMessage, setSuggestMessage] = useState('');
    const [saving, setSaving] = useState(false);
    const channels = binding.available_channels;
    const chosenChannel = channels.find((channel) => channel.discord_id === binding.integration_channel_id);
    // Every game server needs its own chat channel; the panel refuses one another server relays into.
    const usedChannels = binding.used_channels ?? [];
    const channelTaken = Boolean(binding.integration_channel_id) && usedChannels.includes(binding.integration_channel_id ?? '');
    const takenText = 'This channel is also used by another server; pick one for this server.';

    const toggleRelay = () => {
        const next = !chatEnabled;
        // Turning the relay on without a game picks the suggested one, so one click is enough.
        if (next && !adapterId && suggested) selectAdapter(suggested.id);
        setChatEnabled(next);
    };
    const relay: { tone: 'on' | 'off' | 'warn'; text: string } = !chatEnabled
        ? { tone: 'off', text: 'Off. Turn it on to relay chat, joins, deaths and server events between Discord and the game.' }
        : !adapter
            ? { tone: 'warn', text: 'Select the game below to start relaying.' }
            : !chosenChannel
                ? { tone: 'warn', text: 'This Discord server has no integration channel yet. Ask an administrator to set one.' }
                : channelTaken ? { tone: 'warn', text: takenText }
                : { tone: 'on', text: `Relaying ${adapter.name} chat and events with #${chosenChannel.name}.` };
    // True once any editor state differs from what the server stored; gates the Save button.
    const dirty = chatEnabled !== binding.chat_enabled
        || (adapterId || null) !== binding.game_adapter
        || JSON.stringify(eventChannelsToSave) !== JSON.stringify(binding.event_channels ?? null)
        || JSON.stringify(eventSenders) !== JSON.stringify(binding.event_senders ?? {})
        || JSON.stringify(colors) !== JSON.stringify({ ...EVENT_DEFAULTS, ...(binding.event_colors ?? {}) })
        || JSON.stringify(form) !== JSON.stringify(advancedFrom(adapter?.defaults ?? {}, binding.adapter_config))
        || JSON.stringify(eventStyles) !== JSON.stringify(binding.adapter_config?.events ?? {})
        || chatPattern.trim() !== (binding.adapter_config?.chat_pattern ?? '').trim()
        || JSON.stringify(chatIn) !== JSON.stringify({ format: 'plain', sender: 'webhook', template: '{message}', title: '', color: '#57F287', name: '', icon: '', ...(binding.chat_in_options ?? {}) })
        || JSON.stringify([...disabled].sort()) !== JSON.stringify([...(binding.disabled_features ?? [])].sort());
    const selectAdapter = (id: string) => {
        setAdapterId(id);
        if (!id) setChatEnabled(false);
        const next = adapters.find((item) => item.id === id);
        setForm(advancedFrom(next?.defaults ?? {}, null));
    };
    const setPattern = (key: PatternKey, value: string) => setForm((current) => ({ ...current, patterns: { ...current.patterns, [key]: value } }));
    const suggestion = sample ? suggestPattern(form, sample, suggestKind, suggestPlayer, suggestMessage) : null;
    const addSuggestion = () => {
        if (!suggestion) return;
        const existing = form.patterns[suggestKind].trim();
        if (existing.split('||').map((item) => item.trim()).includes(suggestion)) return;
        setPattern(suggestKind, existing && !existing.startsWith('^') && !existing.startsWith('re:') ? `${existing} || ${suggestion}` : suggestion);
        toast.success(`Added to the ${suggestKind} pattern. Save the integration to apply it.`);
    };
    const exportSetup = async () => {
        if (!adapter) return;
        const changedColors = Object.fromEntries(Object.entries(colors).filter(([key, value]) => value.toUpperCase() !== EVENT_DEFAULTS[key as EventKey]));
        const setup: ExportedSetup = {
            format: 'pterorelay-game', version: 1, game: adapter.id,
            overrides: withEventStyles(overridesFrom(adapter.defaults, form), eventStyles, chatPattern),
            event_colors: Object.keys(changedColors).length ? changedColors : null, event_channels: eventChannelsToSave, event_senders: eventSendersPayload, chat_in_options: chatIn, disabled_features: disabled,
        };
        const json = JSON.stringify(setup, null, 2);
        const link = document.createElement('a');
        link.href = URL.createObjectURL(new Blob([json], { type: 'application/json' }));
        link.download = `pterorelay-${adapter.id}.json`;
        link.click();
        URL.revokeObjectURL(link.href);
        try { await navigator.clipboard.writeText(json); } catch { /* the download is enough */ }
        toast.success('Game setup exported (also copied to the clipboard).');
    };
    /** Load an exported setup file into the form; nothing is saved yet. */
    const applySetup = (setup: Partial<ExportedSetup>) => {
        if (setup.format !== 'pterorelay-game' || setup.version !== 1 || typeof setup.game !== 'string') throw new Error('This is not a PteroRelay game setup file.');
        const next = adapters.find((item) => item.id === setup.game);
        if (!next) throw new Error(`The agent does not provide the game “${setup.game}”.`);
        setAdapterId(next.id);
        setForm(advancedFrom(next.defaults, setup.overrides ?? null));
        setEventStyles(setup.overrides?.events ?? {});
        setChatPattern(setup.overrides?.chat_pattern ?? '');
        setColors({ ...EVENT_DEFAULTS, ...(setup.event_colors ?? {}) } as Record<EventKey, string>);
        setEventChannels(setup.event_channels && typeof setup.event_channels === 'object' ? setup.event_channels : {});
        setEventSenders(setup.event_senders && typeof setup.event_senders === 'object' ? setup.event_senders : {});
        setChatIn({ format: 'plain', sender: 'webhook', template: '{message}', title: '', color: '#57F287', name: '', icon: '', ...(setup.chat_in_options ?? {}) } as ChatInOptions);
        setDisabled(Array.isArray(setup.disabled_features) ? setup.disabled_features.filter((item): item is string => typeof item === 'string') : []);
        setShowAdvanced(true);
    };
    const importSetup = async (event: ChangeEvent<HTMLInputElement>) => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (!file) return;
        try {
            applySetup(JSON.parse(await file.text()) as Partial<ExportedSetup>);
            toast.success('Game setup imported. Review it and click Save integration.');
        } catch (error) {
            toast.error((error as Error).message);
        }
    };
    const save = async () => {
        if (saving) return;
        const maxLength = Number(form.max_length);
        if (adapter && (!Number.isInteger(maxLength) || maxLength < 16 || maxLength > 4000)) {
            toast.error('Max length must be a whole number between 16 and 4000.');
            return;
        }
        try { JSON.parse(form.custom_triggers || '[]'); } catch { toast.error('Custom triggers must be valid JSON.'); return; }
        setSaving(true);
        try {
            const changedColors = Object.fromEntries(Object.entries(colors).filter(([key, value]) => value.toUpperCase() !== EVENT_DEFAULTS[key as EventKey]));
            await http.put(`${base}/${binding.id}/integration`, {
                game_adapter: adapterId || null,
                chat_enabled: chatEnabled && Boolean(adapterId),
                event_colors: Object.keys(changedColors).length ? changedColors : null,
                event_channels: eventChannelsToSave,
                event_senders: eventSendersPayload,
                chat_in_options: chatIn,
                disabled_features: disabled,
                // Without the agent's catalogue the preset defaults are unknown; keep stored overrides untouched.
                adapter_config: adapter ? withEventStyles(overridesFrom(adapter.defaults, form), eventStyles, chatPattern) : adapterId === binding.game_adapter ? binding.adapter_config : null,
            });
            toast.success('Game integration saved.');
            await onSaved();
        } catch (error) {
            toast.error(httpErrorToHuman(error));
        } finally {
            setSaving(false);
        }
    };
    const unlink = async () => {
        if (saving || !window.confirm(`Unlink ${binding.guild_name} from this server?`)) return;
        setSaving(true);
        try {
            await http.delete(`${base}/${binding.id}`);
            toast.success(`${binding.guild_name} unlinked.`);
            await onSaved();
        } catch (error) {
            toast.error(httpErrorToHuman(error));
            setSaving(false);
        }
    };

    return <div className="prelay:grid prelay:gap-4 prelay:rounded-lg prelay:border prelay:border-border prelay:bg-card prelay:p-6 prelay:text-foreground">
        <div className="prelay:flex prelay:flex-wrap prelay:items-center prelay:justify-between prelay:gap-2">
            <h2 className="prelay:text-lg prelay:font-semibold">{binding.guild_name} · Game integration</h2>
            <button type="button" className="prelay:text-sm prelay:text-destructive prelay:underline prelay:disabled:opacity-50" disabled={saving} onClick={() => void unlink()}>Unlink</button>
        </div>
        <div className={`prelay:flex prelay:flex-wrap prelay:items-center prelay:gap-3 prelay:rounded-lg prelay:border prelay:p-4 ${relay.tone === 'on'
            ? 'prelay:border-success/60 prelay:bg-success/10'
            : relay.tone === 'warn' ? 'prelay:border-warning/60 prelay:bg-warning/10' : 'prelay:border-border prelay:bg-background'}`}>
            <button type="button" role="switch" aria-checked={chatEnabled} aria-label="Chat relay" onClick={toggleRelay} disabled={saving}
                className={`prelay:relative prelay:h-7 prelay:w-12 prelay:shrink-0 prelay:rounded-full prelay:transition ${chatEnabled ? 'prelay:bg-success' : 'prelay:bg-muted-foreground/50'}`}>
                <span className={`prelay:absolute prelay:top-1 prelay:h-5 prelay:w-5 prelay:rounded-full prelay:transition-all ${chatEnabled ? 'prelay:left-6 prelay:bg-success-foreground' : 'prelay:left-1 prelay:bg-background'}`} />
            </button>
            <div className="prelay:grid prelay:gap-0.5">
                <span className="prelay:font-semibold">Chat relay {chatEnabled ? 'on' : 'off'}</span>
                <span className="prelay:text-sm prelay:text-muted-foreground">{relay.text}{dirty ? ' Click Save integration to apply.' : ''}</span>
            </div>
        </div>
        {adapters.length === 0 && <p className="prelay:text-sm prelay:text-muted-foreground">The Discord agent has not reported its game adapters yet. Update the agent and wait for its next heartbeat.</p>}
        <div className="prelay:grid prelay:gap-4 prelay:md:grid-cols-2">
            <label className="prelay:grid prelay:gap-1 prelay:text-sm">Game
                <select className={fieldClass} value={adapterId} onChange={(event) => selectAdapter(event.target.value)}>
                    <option value="">Disabled</option>
                    {adapters.map((item) => <option key={item.id} value={item.id}>{item.name}{item.status && item.status !== 'verified' ? ` (${item.status})` : ''}</option>)}
                </select>
                {suggested && adapterId === suggested.id && binding.suggested_adapter && <span className="prelay:text-xs prelay:text-muted-foreground">
                    Suggested from the server's {binding.suggested_adapter.source === 'egg' ? 'egg' : 'Docker image'}: {binding.suggested_adapter.value}. Click Save integration to use it.
                </span>}
            </label>
        </div>
        {adapter && <>
            {adapter.notes && <p className="prelay:text-sm prelay:text-muted-foreground">{adapter.notes}</p>}
            {adapter.status && <p className={`prelay:text-sm ${adapter.status === 'verified' ? 'prelay:text-muted-foreground' : 'prelay:text-warning'}`}>{adapter.status === 'verified' ? '✓ ' : '⚠ '}{STATUS_TEXT[adapter.status]}</p>}
            <div className="prelay:grid prelay:grid-cols-1 prelay:items-stretch prelay:gap-3 prelay:sm:grid-cols-2 prelay:xl:grid-cols-3">
                {MODULES.filter((module) => module.feature === 'chat_out' && adapter.capabilities.includes(module.feature)).map((module) => (
                    <ModuleCard key={module.feature} module={module} enabled={!disabled.includes(module.feature)} disabled={saving}
                        onToggle={() => toggleFeature(module.feature)} colors={colors}
                        onColor={(key, value) => setColors((current) => ({ ...current, [key]: value }))}
                        channels={channels} channelValues={eventChannels}
                        onChannel={(key, value) => setEventChannels((current) => ({ ...current, [key]: value }))}
                        senders={eventSenders}
                        onSender={(key, patch) => setEventSenders((current) => ({ ...current, [key]: { ...current[key], ...patch } }))}
                        chatOutput={effectiveChatOutput(chatIn, binding.adapter_config, eventStyles.chat ?? {})}
                        onChatOutput={(output) => setEventStyles((current) => ({ ...current, chat: { ...(current.chat ?? {}), output } }))}
                        outTemplate={form.template} onOutTemplate={(value) => setForm((current) => ({ ...current, template: value }))} />
                ))}
                {(adapter.events ?? []).map((event) => (
                    <EventCard key={event.id} event={event} enabled={!disabled.includes(event.id)} disabled={saving}
                        onToggle={() => toggleFeature(event.id)}
                        channels={channels} channelValues={eventChannels}
                        onChannel={(key, value) => setEventChannels((current) => ({ ...current, [key]: value }))}
                        chatIn={chatIn} onChatIn={(patch) => setChatIn((current) => ({ ...current, ...patch }))}
                        style={effectiveStyle(event, eventStyles)}
                        output={effectiveOutput(event, effectiveStyle(event, eventStyles), eventSenders[event.id])}
                        onOutput={(output) => setEventStyles((current) => ({ ...current, [event.id]: { ...effectiveStyle(event, current), output } }))}
                        overridden={event.id in eventStyles}
                        chatPattern={chatPattern} onChatPattern={setChatPattern} />
                ))}
            </div>
            <div><button type="button" className="prelay:w-fit prelay:text-sm prelay:underline prelay:disabled:opacity-50" disabled={saving}
                onClick={() => setColors({ ...EVENT_DEFAULTS })}>Reset colours to defaults</button></div>
        </>}
        {chatEnabled && chosenChannel && !chosenChannel.can_webhook && <p className="prelay:text-sm prelay:text-muted-foreground">Without the Manage Webhooks permission, game messages are posted by the bot instead of under the player's name.</p>}
        {adapter && <div className="prelay:grid prelay:gap-3">
            <button type="button" className="prelay:w-fit prelay:text-sm prelay:underline" onClick={() => setShowAdvanced(!showAdvanced)}>{showAdvanced ? 'Hide' : 'Show'} advanced console settings</button>
            {showAdvanced && <div className="prelay:grid prelay:gap-3">
                {!canConsole && <p className="prelay:text-sm prelay:text-warning">⚠ The broadcast command settings run on the server console, so changing them requires the console permission on this server.</p>}
                <fieldset disabled={!canConsole} className="prelay:grid prelay:gap-3 prelay:disabled:opacity-60">
                <label className="prelay:grid prelay:gap-1 prelay:text-sm">Broadcast command (variables: {'{line} {json} {author} {message} {label}'}; empty disables Discord → game)
                    <input className={monoClass} value={form.template} onChange={(event) => setForm({ ...form, template: event.target.value })} />
                </label>
                <div className="prelay:grid prelay:gap-3 prelay:md:grid-cols-5">
                    <label className="prelay:grid prelay:gap-1 prelay:text-sm">Style
                        <select className={fieldClass} value={form.style} onChange={(event) => setForm({ ...form, style: event.target.value })}>{STYLES.map((style) => <option key={style}>{style}</option>)}</select>
                    </label>
                    <label className="prelay:grid prelay:gap-1 prelay:text-sm">Escaping
                        <select className={fieldClass} value={form.escape} onChange={(event) => setForm({ ...form, escape: event.target.value })}>{ESCAPES.map((escape) => <option key={escape}>{escape}</option>)}</select>
                    </label>
                    <label className="prelay:grid prelay:gap-1 prelay:text-sm">Max length
                        <input className={fieldClass} type="number" min={16} max={4000} value={form.max_length} onChange={(event) => setForm({ ...form, max_length: event.target.value })} />
                    </label>
                    <label className="prelay:grid prelay:gap-1 prelay:text-sm">Label
                        <input className={fieldClass} maxLength={32} value={form.label} onChange={(event) => setForm({ ...form, label: event.target.value })} />
                    </label>
                    <label className="prelay:grid prelay:gap-1 prelay:text-sm" title="Removed from Discord names and messages, e.g. ; which separates console commands in some games">Characters to remove
                        <input className={monoClass} maxLength={32} value={form.strip} onChange={(event) => setForm({ ...form, strip: event.target.value })} />
                    </label>
                </div>
                </fieldset>
                <div className="prelay:grid prelay:gap-2 prelay:text-sm">
                    <span className="prelay:font-medium">Custom console triggers</span>
                    <CustomTriggersEditor value={form.custom_triggers} disabled={saving} onChange={(value) => setForm((current) => ({ ...current, custom_triggers: value }))} />
                </div>
                <p className="prelay:text-xs prelay:text-muted-foreground">Patterns are written like the console line: <code>{'<{player}> {message}'}</code> or <code>{'{player} joined the game'}</code>. Placeholders: <code>{'{player}'}</code>, <code>{'{message}'}</code>, <code>{'{rank}'}</code>, <code>{'{*}'}</code> (anything). Separate alternatives with <code>||</code>. Start with <code>^</code> or <code>re:</code> to use a regular expression.</p>
                <label className="prelay:grid prelay:gap-1 prelay:text-sm"><span>Line prefix to strip (<code>auto</code> removes common timestamps)</span>
                    <input className={monoClass} value={form.line_prefix} onChange={(event) => setForm({ ...form, line_prefix: event.target.value })} />
                </label>
                {PATTERN_KEYS.map((key) => <label key={key} className="prelay:grid prelay:gap-1 prelay:text-sm">{key} pattern
                    <input className={monoClass} value={form.patterns[key]} onChange={(event) => setPattern(key, event.target.value)} />
                </label>)}
                <label className="prelay:grid prelay:gap-1 prelay:text-sm">Ignore lines matching (one pattern per line)
                    <textarea className={`${monoClass} prelay:min-h-20 prelay:py-2`} value={form.ignore} onChange={(event) => setForm({ ...form, ignore: event.target.value })} />
                </label>
                <label className="prelay:grid prelay:gap-1 prelay:text-sm">Player avatar URL ({'{player}'} is replaced)
                    <input className={monoClass} value={form.avatar_url} onChange={(event) => setForm({ ...form, avatar_url: event.target.value })} />
                </label>
                <label className="prelay:grid prelay:gap-1 prelay:text-sm">Test a console line
                    <input className={monoClass} value={sample} placeholder="[12:00:00] [Server thread/INFO]: <Steve> hello" onChange={(event) => setSample(event.target.value)} />
                </label>
                {sample && <>
                    <p className="prelay:font-mono prelay:text-xs">{testLine(form, sample)}</p>
                    <div className="prelay:grid prelay:gap-2 prelay:rounded prelay:border prelay:border-border prelay:p-3">
                        <p className="prelay:text-sm prelay:font-medium">Create a pattern from this line</p>
                        <p className="prelay:text-xs prelay:text-muted-foreground">Type the player name and message exactly as they appear in the line. For chat lines you can leave both empty to detect them.</p>
                        <div className="prelay:grid prelay:gap-2 prelay:md:grid-cols-3">
                            <select className={fieldClass} value={suggestKind} onChange={(event) => setSuggestKind(event.target.value as PatternKey)}>{PATTERN_KEYS.map((key) => <option key={key} value={key}>{key}</option>)}</select>
                            <input className={fieldClass} placeholder="Player name in this line" value={suggestPlayer} onChange={(event) => setSuggestPlayer(event.target.value)} />
                            <input className={fieldClass} placeholder="Message in this line" value={suggestMessage} onChange={(event) => setSuggestMessage(event.target.value)} />
                        </div>
                        <p className="prelay:font-mono prelay:text-xs">{suggestion ?? 'The player name or message was not found in the line.'}</p>
                        <div><Button disabled={!suggestion} onClick={addSuggestion}>Add as {suggestKind} pattern</Button></div>
                    </div>
                </>}
            </div>}
        </div>}
        <div className="prelay:flex prelay:flex-wrap prelay:items-center prelay:gap-3">
            <Button disabled={saving || !dirty} onClick={() => void save()}>Save integration</Button>
            <button type="button" className="prelay:text-sm prelay:underline prelay:disabled:opacity-50" disabled={!adapter} onClick={() => void exportSetup()}>Export setup</button>
            <label className="prelay:cursor-pointer prelay:text-sm prelay:underline">Import setup
                <input type="file" accept="application/json,.json" className="prelay:hidden" onChange={(event) => void importSetup(event)} />
            </label>
        </div>
    </div>;
}
