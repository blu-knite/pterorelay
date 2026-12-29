export type OutputField = { name: string; value: string; inline?: boolean };
export type EventOutput = {
    format: 'plain' | 'embed';
    message?: { content?: string };
    embed?: {
        color?: string; title?: string; url?: string; description?: string;
        author?: { name?: string; url?: string; icon_url?: string };
        fields?: OutputField[]; thumbnail?: string; image?: string;
        footer?: { text?: string; icon_url?: string }; timestamp?: boolean;
    };
    sender?: { mode?: 'bot' | 'webhook'; name?: string; avatar_url?: string };
};

const inputClass = 'prelay:w-full prelay:rounded-md prelay:border prelay:border-border prelay:bg-background prelay:px-3 prelay:py-2 prelay:text-sm prelay:text-foreground placeholder:prelay:text-muted-foreground';
const labelClass = 'prelay:grid prelay:gap-1 prelay:text-sm';
const labelText = 'prelay:text-xs prelay:text-muted-foreground';

function Field({ label, value, onChange, maxLength, placeholder, multiline = false, disabled = false }: {
    label: string; value?: string; onChange: (value: string) => void; maxLength: number;
    placeholder?: string; multiline?: boolean; disabled?: boolean;
}) {
    return <label className={labelClass}>
        <span className={labelText}>{label}</span>
        {multiline
            ? <textarea className={inputClass} rows={3} maxLength={maxLength} disabled={disabled} value={value ?? ''} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} />
            : <input className={inputClass} maxLength={maxLength} disabled={disabled} value={value ?? ''} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} />}
    </label>;
}

export function EventOutputEditor({ value, onChange, disabled = false }: {
    value: EventOutput; onChange: (value: EventOutput) => void; disabled?: boolean;
}) {
    const embed = value.embed ?? {};
    const sender = value.sender ?? { mode: 'bot' as const };
    const author = embed.author ?? {};
    const footer = embed.footer ?? {};
    const fields = embed.fields ?? [];
    const patchEmbed = (patch: Partial<NonNullable<EventOutput['embed']>>) => onChange({ ...value, embed: { ...embed, ...patch } });
    const patchSender = (patch: Partial<NonNullable<EventOutput['sender']>>) => onChange({ ...value, sender: { ...sender, ...patch } });
    const patchAuthor = (patch: Partial<NonNullable<EventOutput['embed']>['author']>) => patchEmbed({ author: { ...author, ...patch } });
    const patchFooter = (patch: Partial<NonNullable<EventOutput['embed']>['footer']>) => patchEmbed({ footer: { ...footer, ...patch } });
    const setField = (index: number, patch: Partial<OutputField>) => patchEmbed({ fields: fields.map((field, i) => i === index ? { ...field, ...patch } : field) });
    const previewTitle = embed.title || 'Embed title';
    const previewDescription = embed.description || value.message?.content || 'Embed description preview';
    return <div className="prelay:grid prelay:gap-3 prelay:rounded-md prelay:border prelay:border-border prelay:p-3">
        <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
            <label className={labelClass}>
                <span className={labelText}>Message format</span>
                <select className={inputClass} disabled={disabled} value={value.format}
                    onChange={(event) => onChange(event.target.value === 'embed'
                        ? { ...value, format: 'embed', embed: value.embed ?? { color: '#5865F2', description: value.message?.content } }
                        : { ...value, format: 'plain', message: { ...(value.message ?? {}), content: value.message?.content ?? value.embed?.description }, embed: undefined })}>
                    <option value="plain">Plain message</option><option value="embed">Embed</option>
                </select>
            </label>
            <label className={labelClass}>
                <span className={labelText}>Sent as</span>
                <select className={inputClass} disabled={disabled} value={sender.mode ?? 'bot'}
                    onChange={(event) => onChange({ ...value, sender: event.target.value === 'webhook' ? { mode: 'webhook' } : { mode: 'bot' } })}>
                    <option value="bot">Bot</option><option value="webhook">Webhook</option>
                </select>
            </label>
        </div>
        {sender.mode === 'webhook' && <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
            <Field label="Webhook name" value={sender.name} maxLength={80} disabled={disabled} placeholder="PteroRelay" onChange={(name) => patchSender({ name })} />
            <Field label="Webhook avatar URL" value={sender.avatar_url} maxLength={500} disabled={disabled} placeholder="https://..." onChange={(avatar_url) => patchSender({ avatar_url })} />
        </div>}
        {value.format === 'plain' ? <Field label="Message content" value={value.message?.content} maxLength={2000} multiline disabled={disabled}
            placeholder="Welcome {player} to {server}" onChange={(content) => onChange({ ...value, message: { ...(value.message ?? {}), content } })} />
            : <>
                <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
                    <Field label="Embed title" value={embed.title} maxLength={256} disabled={disabled} onChange={(title) => patchEmbed({ title })} />
                    <Field label="Embed URL" value={embed.url} maxLength={500} disabled={disabled} placeholder="https://..." onChange={(url) => patchEmbed({ url })} />
                </div>
                <Field label="Description" value={embed.description} maxLength={4096} multiline disabled={disabled}
                    placeholder="Welcome {player} to {server}" onChange={(description) => patchEmbed({ description })} />
                <Field label="Message alongside embed (optional)" value={value.message?.content} maxLength={2000} multiline disabled={disabled}
                    placeholder="Additional text sent outside the embed" onChange={(content) => onChange({ ...value, message: { ...(value.message ?? {}), content } })} />
                <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
                    <label className={labelClass}><span className={labelText}>Embed colour</span>
                        <input type="color" disabled={disabled} value={embed.color ?? '#5865F2'} onChange={(event) => patchEmbed({ color: event.target.value.toUpperCase() })} />
                    </label>
                    <label className="prelay:flex prelay:items-center prelay:gap-2 prelay:self-end prelay:text-sm">
                        <input type="checkbox" disabled={disabled} checked={Boolean(embed.timestamp)} onChange={(event) => patchEmbed({ timestamp: event.target.checked })} />
                        Include current timestamp
                    </label>
                </div>
                <div className="prelay:grid prelay:gap-2 prelay:rounded-md prelay:border prelay:border-border prelay:p-2">
                    <span className="prelay:text-xs prelay:font-semibold prelay:uppercase prelay:text-muted-foreground">Author</span>
                    <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
                        <Field label="Author name" value={author.name} maxLength={256} disabled={disabled} onChange={(name) => patchAuthor({ name })} />
                        <Field label="Author URL" value={author.url} maxLength={500} disabled={disabled} placeholder="https://..." onChange={(url) => patchAuthor({ url })} />
                        <Field label="Author icon URL" value={author.icon_url} maxLength={500} disabled={disabled} placeholder="https://..." onChange={(icon_url) => patchAuthor({ icon_url })} />
                    </div>
                </div>
                <div className="prelay:grid prelay:gap-2 prelay:rounded-md prelay:border prelay:border-border prelay:p-2">
                    <span className="prelay:text-xs prelay:font-semibold prelay:uppercase prelay:text-muted-foreground">Images</span>
                    <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
                        <Field label="Thumbnail URL" value={embed.thumbnail} maxLength={500} disabled={disabled} placeholder="https://..." onChange={(thumbnail) => patchEmbed({ thumbnail })} />
                        <Field label="Image URL" value={embed.image} maxLength={500} disabled={disabled} placeholder="https://..." onChange={(image) => patchEmbed({ image })} />
                    </div>
                </div>
                <div className="prelay:grid prelay:gap-2 prelay:rounded-md prelay:border prelay:border-border prelay:p-2">
                    <span className="prelay:text-xs prelay:font-semibold prelay:uppercase prelay:text-muted-foreground">Footer</span>
                    <div className="prelay:grid prelay:gap-2 prelay:sm:grid-cols-2">
                        <Field label="Footer text" value={footer.text} maxLength={2048} disabled={disabled} onChange={(text) => patchFooter({ text })} />
                        <Field label="Footer icon URL" value={footer.icon_url} maxLength={500} disabled={disabled} placeholder="https://..." onChange={(icon_url) => patchFooter({ icon_url })} />
                    </div>
                </div>
                <div className="prelay:grid prelay:gap-2">
                    <div className="prelay:flex prelay:items-center prelay:justify-between">
                        <span className="prelay:text-xs prelay:font-semibold prelay:uppercase prelay:text-muted-foreground">Fields ({fields.length}/25)</span>
                        <button type="button" disabled={disabled || fields.length >= 25} className="prelay:text-sm prelay:underline" onClick={() => patchEmbed({ fields: [...fields, { name: 'Field', value: '{message}', inline: false }] })}>Add field</button>
                    </div>
                    {fields.map((field, index) => <div key={index} className="prelay:grid prelay:gap-2 prelay:rounded-md prelay:border prelay:border-border prelay:p-2">
                        <Field label="Field name" value={field.name} maxLength={256} disabled={disabled} onChange={(name) => setField(index, { name })} />
                        <Field label="Field value" value={field.value} maxLength={1024} disabled={disabled} multiline onChange={(fieldValue) => setField(index, { value: fieldValue })} />
                        <div className="prelay:flex prelay:items-center prelay:justify-between">
                            <label className="prelay:flex prelay:items-center prelay:gap-2 prelay:text-sm"><input type="checkbox" disabled={disabled} checked={Boolean(field.inline)} onChange={(event) => setField(index, { inline: event.target.checked })} /> Inline</label>
                            <button type="button" disabled={disabled} className="prelay:text-sm prelay:underline" onClick={() => patchEmbed({ fields: fields.filter((_, i) => i !== index) })}>Remove</button>
                        </div>
                    </div>)}
                </div>
            </>}
        <div className="prelay:grid prelay:gap-2">
            <span className="prelay:text-xs prelay:font-semibold prelay:uppercase prelay:text-muted-foreground">Preview</span>
            <div className="prelay:flex prelay:gap-2 prelay:rounded-md prelay:bg-muted/40 prelay:p-3">
                <div className="prelay:min-w-0 prelay:flex-1">
                    <div className="prelay:text-xs prelay:text-muted-foreground">{sender.mode === 'webhook' ? (sender.name || 'Webhook') : 'PteroRelay bot'}</div>
                    {value.format === 'plain' ? <p className="prelay:whitespace-pre-wrap prelay:text-sm">{value.message?.content || 'Message preview'}</p> : <>{value.message?.content && <p className="prelay:whitespace-pre-wrap prelay:text-sm">{value.message.content}</p>}<div className="prelay:mt-1 prelay:grid prelay:gap-1 prelay:rounded-r-md prelay:border-l-4 prelay:bg-background prelay:p-3" style={{ borderLeftColor: embed.color ?? '#5865F2' }}>
                        {author.name && <div className="prelay:text-xs prelay:font-semibold">{author.name}</div>}
                        {embed.title && <div className="prelay:font-semibold">{previewTitle}</div>}
                        <div className="prelay:whitespace-pre-wrap prelay:text-sm">{previewDescription}</div>
                        {fields.length > 0 && <div className="prelay:grid prelay:grid-cols-2 prelay:gap-2">{fields.map((field, index) => <div key={index} className={field.inline ? '' : 'prelay:col-span-2'}><div className="prelay:text-xs prelay:font-semibold">{field.name || 'Field'}</div><div className="prelay:whitespace-pre-wrap prelay:text-xs">{field.value || 'Value'}</div></div>)}</div>}
                        {footer.text && <div className="prelay:mt-1 prelay:border-t prelay:border-border prelay:pt-1 prelay:text-xs prelay:text-muted-foreground">{footer.text}</div>}
                    </div></>}
                </div>
            </div>
        </div>
    </div>;
}
