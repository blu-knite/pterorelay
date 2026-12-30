<?php

use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Route;
use Pterodactyl\Models\Server;

$decode = static fn (mixed $value): mixed => is_string($value) ? json_decode($value, true) : $value;
// Only panel administrators may link a server to any Discord server directly; everyone else
// needs a link code that a Discord member with Manage Server created with /link.
$isAdmin = static fn (Request $request): bool => (bool) ($request->user()->root_admin ?? false);
$canPower = static fn (Request $request, Server $server): bool => $request->user()->can('control.start', $server)
    && $request->user()->can('control.stop', $server) && $request->user()->can('control.restart', $server);

// Same rules as adapters/registry.py suggest(): keywords match whole words of the egg name first,
// then of the Docker image ("rust" matches "games:rust" but not "trust"), in catalogue order.
$words = static function (mixed $text): string {
    preg_match_all('/[a-z0-9]+/', strtolower(is_string($text) ? $text : ''), $matches);

    return ' '.implode(' ', $matches[0]).' ';
};
$suggestAdapter = static function (array $catalog, Server $server) use ($words): ?array {
    $sources = ['eggs' => ['egg', $server->egg?->name], 'images' => ['image', $server->image]];
    foreach ($sources as $field => [$source, $value]) {
        $text = $words($value);
        foreach ($catalog as $adapter) {
            if (!is_array($adapter) || !is_string($adapter['id'] ?? null) || !is_array($adapter['match'] ?? null)) {
                continue;
            }
            foreach ((array) ($adapter['match'][$field] ?? []) as $keyword) {
                $keyword = $words($keyword);
                if ($keyword !== '  ' && str_contains($text, $keyword)) {
                    return ['id' => $adapter['id'], 'source' => $source, 'value' => (string) $value];
                }
            }
        }
    }

    return null;
};

// Chat channels that other relaying links of a Discord server use: their own channel, else the
// Discord server's integration channel. Two game servers relaying into one channel would mix chat.
$usedChannels = static function (int $guildId, ?int $exceptBindingId = null): array {
    return DB::table('ext_pterorelay_server_guild as binding')
        ->join('ext_pterorelay_guilds as guild', 'guild.id', '=', 'binding.guild_id')
        ->where('binding.guild_id', $guildId)->where('binding.enabled', true)->where('binding.chat_enabled', true)
        ->when($exceptBindingId !== null, static fn ($query) => $query->where('binding.id', '!=', $exceptBindingId))
        ->selectRaw('COALESCE(binding.chat_channel_id, guild.integration_channel_id) as channel')->get()
        ->map(static fn (object $row): string => (string) ($row->channel ?? ''))->filter()->unique()->values()->all();
};

// Invite links for every deployed bot, so customers can add one to their own Discord before /link.
// Only the bot name and application id leave the panel, never anything else about the agent.
$invites = static function () use ($decode): array {
    $invites = [];
    foreach (DB::table('ext_pterorelay_agents')->orderBy('id')->pluck('bot') as $bot) {
        $bot = $decode($bot);
        $applicationId = is_array($bot) ? (string) ($bot['application_id'] ?? '') : '';
        if (preg_match('/^\d{1,20}$/', $applicationId) !== 1) {
            continue;
        }
        $invites[] = [
            'name' => mb_substr((string) ($bot['name'] ?? '') ?: 'PteroRelay bot', 0, 100),
            'url' => "https://discord.com/oauth2/authorize?client_id={$applicationId}&scope=bot%20applications.commands&permissions="
                .\PteroRelay\Http\Controllers\AdminController::INVITE_PERMISSIONS,
        ];
    }

    return $invites;
};

Route::get('/settings', function (Request $request, Server $server) use ($decode, $isAdmin, $suggestAdapter, $invites, $usedChannels) {
    abort_unless($request->user()->can('ext.pterorelay-discord.view', $server), 403);
    $bindings = DB::table('ext_pterorelay_server_guild as binding')
        ->join('ext_pterorelay_guilds as guild', 'guild.id', '=', 'binding.guild_id')
        ->join('ext_pterorelay_agents as agent', 'agent.id', '=', 'guild.agent_id')
        ->where('binding.server_id', $server->id)
        ->select('binding.*', 'guild.discord_id', 'guild.name as guild_name', 'guild.integration_channel_id',
            'guild.notification_channel_id as guild_notification_channel_id', 'guild.left_at as guild_left_at',
            'agent.adapters', 'agent.last_seen_at as agent_last_seen_at')->get();
    $iso = static fn (mixed $value): ?string => $value === null ? null : \Carbon\CarbonImmutable::parse($value)->toAtomString();
    foreach ($bindings as $binding) {
        // The agent heartbeats every 30 s; three missed heartbeats count as offline.
        $lastSeen = $binding->agent_last_seen_at === null ? null : \Carbon\CarbonImmutable::parse($binding->agent_last_seen_at);
        $binding->agent_online = $lastSeen !== null && $lastSeen->greaterThanOrEqualTo(now()->subSeconds(90));
        $binding->agent_last_seen_at = $iso($binding->agent_last_seen_at);
        $binding->guild_left_at = $iso($binding->guild_left_at);
        $binding->available_channels = DB::table('ext_pterorelay_discord_channels')->where('guild_id', $binding->guild_id)->orderBy('position')
            ->get(['discord_id', 'name', 'can_send', 'can_webhook']);
        // Only channel ids, never which server uses them: that may be another customer's.
        $binding->used_channels = $usedChannels((int) $binding->guild_id, (int) $binding->id);
        $binding->adapters = $decode($binding->adapters) ?? [];
        $binding->adapter_config = $decode($binding->adapter_config);
        $binding->event_colors = $decode($binding->event_colors);
        $binding->disabled_features = $decode($binding->disabled_features) ?? [];
        $binding->event_channels = $decode($binding->event_channels);
        $binding->event_senders = $decode($binding->event_senders);
        $binding->chat_in_options = $decode($binding->chat_in_options);
        $binding->chat_enabled = (bool) $binding->chat_enabled;
        // Only a hint for the Game dropdown; nothing is stored until the user saves the integration.
        $binding->suggested_adapter = $binding->game_adapter === null && is_array($binding->adapters)
            ? $suggestAdapter($binding->adapters, $server) : null;
    }
    return response()->json([
        'bindings' => $bindings,
        'guilds' => $isAdmin($request) ? DB::table('ext_pterorelay_guilds')->get(['id', 'name']) : [],
        'can_link_any' => $isAdmin($request),
        'can_console' => $request->user()->can('control.console', $server),
        'invites' => $invites(),
    ]);
});

Route::put('/settings/{bindingId}/integration', function (Request $request, Server $server, int $bindingId) use ($decode, $usedChannels) {
    abort_unless($request->user()->can('ext.pterorelay-discord.configure', $server), 403);
    $binding = DB::table('ext_pterorelay_server_guild as binding')
        ->join('ext_pterorelay_guilds as guild', 'guild.id', '=', 'binding.guild_id')
        ->join('ext_pterorelay_agents as agent', 'agent.id', '=', 'guild.agent_id')
        ->where('binding.id', $bindingId)->where('binding.server_id', $server->id)
        ->first(['binding.id', 'binding.guild_id', 'binding.adapter_config', 'binding.game_adapter', 'binding.chat_enabled', 'guild.integration_channel_id', 'guild.discord_id as guild_discord_id', 'agent.adapters']);
    abort_if($binding === null, 404);

    $pattern = ['nullable', 'string', 'max:500'];
    $data = $request->validate([
        'game_adapter' => ['present', 'nullable', 'string', 'regex:/^[a-z0-9][a-z0-9-]{0,39}$/'],
        'chat_enabled' => ['required', 'boolean'],
        'event_colors' => ['sometimes', 'nullable', 'array:join,leave,death,advancement,broadcast,server'],
        'event_colors.*' => ['nullable', 'string', 'regex:/^#[0-9A-Fa-f]{6}$/'],
        'disabled_features' => ['present', 'nullable', 'array', 'max:20'],
        'disabled_features.*' => ['string', 'distinct', 'regex:/^[a-z][a-z0-9_]{0,31}$/'],
        'event_channels' => ['sometimes', 'nullable', 'array'],
        'event_channels.*' => ['nullable', 'string', 'regex:/^\\d{1,20}$/'],
        'event_senders' => ['sometimes', 'nullable', 'array'],
        'event_senders.*' => ['nullable', 'array:mode,name,icon'],
        'event_senders.*.mode' => ['required', 'in:bot,webhook'],
        'event_senders.*.name' => ['nullable', 'string', 'max:80'],
        'event_senders.*.icon' => ['nullable', 'string', 'max:500', 'url:https'],
        'chat_in_options' => ['sometimes', 'nullable', 'array:format,template,title,color,sender,name,icon,author_name,author_icon,footer,footer_icon,thumbnail,fields'],
        'chat_in_options.author_name' => ['sometimes', 'nullable', 'string', 'max:256'],
        'chat_in_options.author_icon' => ['sometimes', 'nullable', 'string', 'max:500', 'url:https'],
        'chat_in_options.footer' => ['sometimes', 'nullable', 'string', 'max:256'],
        'chat_in_options.footer_icon' => ['sometimes', 'nullable', 'string', 'max:500', 'url:https'],
        'chat_in_options.thumbnail' => ['sometimes', 'nullable', 'string', 'max:500', 'url:https'],
        'chat_in_options.fields' => ['sometimes', 'nullable', 'array', 'max:25'],
        'chat_in_options.fields.*' => ['array:name,value,inline'],
        'chat_in_options.fields.*.name' => ['required', 'string', 'max:256'],
        'chat_in_options.fields.*.value' => ['required', 'string', 'max:1024'],
        'chat_in_options.fields.*.inline' => ['sometimes', 'boolean'],
        'chat_in_options.sender' => ['sometimes', 'nullable', 'in:webhook,bot,named'],
        'chat_in_options.name' => ['sometimes', 'nullable', 'string', 'max:80'],
        'chat_in_options.icon' => ['sometimes', 'nullable', 'string', 'max:500', 'url:https'],
        'chat_in_options.format' => ['sometimes', 'nullable', 'in:plain,embed'],
        'chat_in_options.template' => ['sometimes', 'nullable', 'string', 'max:500'],
        'chat_in_options.title' => ['sometimes', 'nullable', 'string', 'max:256'],
        'chat_in_options.color' => ['sometimes', 'nullable', 'string', 'regex:/^#[0-9A-Fa-f]{6}$/'],
        'adapter_config' => ['present', 'nullable', 'array:out,in,avatar_url,events,chat_pattern'],
        'adapter_config.chat_pattern' => ['sometimes', 'nullable', 'string', 'max:500'],
        'adapter_config.events' => ['sometimes', 'nullable', 'array'],
        'adapter_config.events.*' => ['array:pattern,title,color,footer,footer_icon,thumbnail,author_name,author_icon,fields,output'],
        'adapter_config.events.*.pattern' => ['sometimes', 'string', 'max:500'],
        'adapter_config.events.*.output' => ['sometimes', 'array:format,message,embed,sender'],
        'adapter_config.events.*.output.format' => ['required_with:adapter_config.events.*.output', 'in:plain,embed'],
        'adapter_config.events.*.output.message' => ['sometimes', 'array:content'],
        'adapter_config.events.*.output.message.content' => ['sometimes', 'nullable', 'string', 'max:2000'],
        'adapter_config.events.*.output.embed' => ['sometimes', 'array:color,author,title,url,description,fields,thumbnail,image,footer,timestamp'],
        'adapter_config.events.*.output.embed.color' => ['sometimes', 'nullable', 'string', 'regex:/^#[0-9A-Fa-f]{6}$/'],
        'adapter_config.events.*.output.embed.title' => ['sometimes', 'nullable', 'string', 'max:256'],
        'adapter_config.events.*.output.embed.url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.events.*.output.embed.description' => ['sometimes', 'nullable', 'string', 'max:4096'],
        'adapter_config.events.*.output.embed.thumbnail' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.events.*.output.embed.image' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.events.*.output.embed.author' => ['sometimes', 'array:name,url,icon_url'],
        'adapter_config.events.*.output.embed.author.name' => ['sometimes', 'nullable', 'string', 'max:256'],
        'adapter_config.events.*.output.embed.author.url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.events.*.output.embed.author.icon_url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.events.*.output.embed.fields' => ['sometimes', 'array', 'max:25'],
        'adapter_config.events.*.output.embed.fields.*' => ['array:name,value,inline'],
        'adapter_config.events.*.output.embed.fields.*.name' => ['required', 'string', 'max:256'],
        'adapter_config.events.*.output.embed.fields.*.value' => ['required', 'string', 'max:1024'],
        'adapter_config.events.*.output.embed.fields.*.inline' => ['sometimes', 'boolean'],
        'adapter_config.events.*.output.embed.footer' => ['sometimes', 'array:text,icon_url'],
        'adapter_config.events.*.output.embed.footer.text' => ['sometimes', 'nullable', 'string', 'max:2048'],
        'adapter_config.events.*.output.embed.footer.icon_url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.events.*.output.embed.timestamp' => ['sometimes', 'boolean'],
        'adapter_config.events.*.output.sender' => ['sometimes', 'array:mode,name,avatar_url'],
        'adapter_config.events.*.output.sender.mode' => ['required_with:adapter_config.events.*.output.sender', 'in:bot,webhook'],
        'adapter_config.events.*.output.sender.name' => ['sometimes', 'nullable', 'string', 'max:80'],
        'adapter_config.events.*.output.sender.avatar_url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.events.*.author_name' => ['sometimes', 'nullable', 'string', 'max:256'],
        'adapter_config.events.*.author_icon' => ['sometimes', 'nullable', 'string', 'max:500', 'url:https'],
        'adapter_config.events.*.footer_icon' => ['sometimes', 'nullable', 'string', 'max:500', 'url:https'],
        'adapter_config.events.*.title' => ['sometimes', 'nullable', 'string', 'max:256'],
        'adapter_config.events.*.color' => ['sometimes', 'nullable', 'string', 'regex:/^#[0-9A-Fa-f]{6}$/'],
        'adapter_config.events.*.footer' => ['sometimes', 'nullable', 'string', 'max:256'],
        'adapter_config.events.*.thumbnail' => ['sometimes', 'nullable', 'string', 'max:500', 'url:https'],
        'adapter_config.events.*.fields' => ['sometimes', 'nullable', 'array', 'max:25'],
        'adapter_config.events.*.fields.*' => ['array:name,value,inline'],
        'adapter_config.events.*.fields.*.name' => ['required', 'string', 'max:256'],
        'adapter_config.events.*.fields.*.value' => ['required', 'string', 'max:1024'],
        'adapter_config.events.*.fields.*.inline' => ['sometimes', 'boolean'],
        'adapter_config.out' => ['sometimes', 'array:template,style,escape,max_length,label,strip'],
        'adapter_config.out.strip' => ['sometimes', 'nullable', 'string', 'max:32'],
        'adapter_config.out.template' => ['sometimes', 'nullable', 'string', 'max:1000'],
        'adapter_config.out.style' => ['sometimes', 'string', 'in:plain,minecraft_json,minecraft_legacy,terraria,unity_rich'],
        'adapter_config.out.escape' => ['sometimes', 'string', 'in:none,json_string,double_quotes'],
        'adapter_config.out.max_length' => ['sometimes', 'integer', 'min:16', 'max:4000'],
        'adapter_config.out.label' => ['sometimes', 'nullable', 'string', 'max:32'],
        'adapter_config.in' => ['sometimes', 'array:strip_ansi,line_prefix,patterns,ignore,custom_triggers'],
        'adapter_config.in.strip_ansi' => ['sometimes', 'boolean'],
        'adapter_config.in.line_prefix' => ['sometimes', ...$pattern],
        'adapter_config.in.patterns' => ['sometimes', 'array:chat,broadcast,join,leave,advancement,death,server_ready,server_stop'],
        'adapter_config.in.patterns.chat' => ['sometimes', ...$pattern],
        'adapter_config.in.patterns.join' => ['sometimes', ...$pattern],
        'adapter_config.in.patterns.leave' => ['sometimes', ...$pattern],
        'adapter_config.in.patterns.death' => ['sometimes', ...$pattern],
        'adapter_config.in.patterns.server_ready' => ['sometimes', ...$pattern],
        'adapter_config.in.patterns.broadcast' => ['sometimes', ...$pattern],
        'adapter_config.in.patterns.advancement' => ['sometimes', ...$pattern],
        'adapter_config.in.patterns.server_stop' => ['sometimes', ...$pattern],
        'adapter_config.in.ignore' => ['sometimes', 'array', 'max:20'],
        'adapter_config.in.ignore.*' => ['string', 'max:500'],
        'adapter_config.in.custom_triggers' => ['sometimes', 'array', 'max:50'],
        'adapter_config.in.custom_triggers.*' => ['array:id,name,enabled,pattern,message,format,destination,color,cooldown,priority,remove,embed_style,webhook,output'],
        'adapter_config.in.custom_triggers.*.id' => ['required', 'string', 'distinct', 'max:64'],
        'adapter_config.in.custom_triggers.*.name' => ['sometimes', 'nullable', 'string', 'max:80'],
        'adapter_config.in.custom_triggers.*.enabled' => ['sometimes', 'boolean'],
        'adapter_config.in.custom_triggers.*.pattern' => ['sometimes', 'string', 'max:500'],
        'adapter_config.in.custom_triggers.*.message' => ['sometimes', 'nullable', 'string', 'max:1800'],
        'adapter_config.in.custom_triggers.*.format' => ['sometimes', 'in:plain,embed,webhook'],
        'adapter_config.in.custom_triggers.*.destination' => ['sometimes', 'in:chat,notification'],
        'adapter_config.in.custom_triggers.*.color' => ['sometimes', 'nullable', 'string', 'regex:/^#[0-9A-Fa-f]{6}$/'],
        'adapter_config.in.custom_triggers.*.cooldown' => ['sometimes', 'numeric', 'min:0', 'max:3600'],
        'adapter_config.in.custom_triggers.*.priority' => ['sometimes', 'integer', 'min:-100', 'max:100'],
        'adapter_config.in.custom_triggers.*.remove' => ['sometimes', 'boolean'],
        'adapter_config.in.custom_triggers.*.embed_style' => ['sometimes', 'array:title,footer,footer_icon,thumbnail,author_name,author_icon,fields,color'],
        'adapter_config.in.custom_triggers.*.embed_style.title' => ['sometimes', 'nullable', 'string', 'max:256'],
        'adapter_config.in.custom_triggers.*.embed_style.footer' => ['sometimes', 'nullable', 'string', 'max:2048'],
        'adapter_config.in.custom_triggers.*.embed_style.footer_icon' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.embed_style.thumbnail' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.embed_style.author_name' => ['sometimes', 'nullable', 'string', 'max:256'],
        'adapter_config.in.custom_triggers.*.embed_style.author_icon' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.embed_style.color' => ['sometimes', 'nullable', 'string', 'regex:/^#[0-9A-Fa-f]{6}$/'],
        'adapter_config.in.custom_triggers.*.embed_style.fields' => ['sometimes', 'array', 'max:25'],
        'adapter_config.in.custom_triggers.*.embed_style.fields.*' => ['array:name,value,inline'],
        'adapter_config.in.custom_triggers.*.embed_style.fields.*.name' => ['required', 'string', 'max:256'],
        'adapter_config.in.custom_triggers.*.embed_style.fields.*.value' => ['required', 'string', 'max:1024'],
        'adapter_config.in.custom_triggers.*.embed_style.fields.*.inline' => ['sometimes', 'boolean'],
        'adapter_config.in.custom_triggers.*.webhook' => ['sometimes', 'array:name,icon'],
        'adapter_config.in.custom_triggers.*.webhook.name' => ['sometimes', 'nullable', 'string', 'max:80'],
        'adapter_config.in.custom_triggers.*.webhook.icon' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.output' => ['sometimes', 'array:format,message,embed,sender'],
        'adapter_config.in.custom_triggers.*.output.format' => ['required_with:adapter_config.in.custom_triggers.*.output', 'in:plain,embed'],
        'adapter_config.in.custom_triggers.*.output.message' => ['sometimes', 'array:content'],
        'adapter_config.in.custom_triggers.*.output.message.content' => ['sometimes', 'nullable', 'string', 'max:2000'],
        'adapter_config.in.custom_triggers.*.output.embed' => ['sometimes', 'array:color,author,title,url,description,fields,thumbnail,image,footer,timestamp'],
        'adapter_config.in.custom_triggers.*.output.embed.color' => ['sometimes', 'nullable', 'string', 'regex:/^#[0-9A-Fa-f]{6}$/'],
        'adapter_config.in.custom_triggers.*.output.embed.title' => ['sometimes', 'nullable', 'string', 'max:256'],
        'adapter_config.in.custom_triggers.*.output.embed.url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.output.embed.description' => ['sometimes', 'nullable', 'string', 'max:4096'],
        'adapter_config.in.custom_triggers.*.output.embed.thumbnail' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.output.embed.image' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.output.embed.author' => ['sometimes', 'array:name,url,icon_url'],
        'adapter_config.in.custom_triggers.*.output.embed.author.name' => ['sometimes', 'nullable', 'string', 'max:256'],
        'adapter_config.in.custom_triggers.*.output.embed.author.url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.output.embed.author.icon_url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.output.embed.fields' => ['sometimes', 'array', 'max:25'],
        'adapter_config.in.custom_triggers.*.output.embed.fields.*' => ['array:name,value,inline'],
        'adapter_config.in.custom_triggers.*.output.embed.fields.*.name' => ['required', 'string', 'max:256'],
        'adapter_config.in.custom_triggers.*.output.embed.fields.*.value' => ['required', 'string', 'max:1024'],
        'adapter_config.in.custom_triggers.*.output.embed.fields.*.inline' => ['sometimes', 'boolean'],
        'adapter_config.in.custom_triggers.*.output.embed.footer' => ['sometimes', 'array:text,icon_url'],
        'adapter_config.in.custom_triggers.*.output.embed.footer.text' => ['sometimes', 'nullable', 'string', 'max:2048'],
        'adapter_config.in.custom_triggers.*.output.embed.footer.icon_url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.in.custom_triggers.*.output.embed.timestamp' => ['sometimes', 'boolean'],
        'adapter_config.in.custom_triggers.*.output.sender' => ['sometimes', 'array:mode,name,avatar_url'],
        'adapter_config.in.custom_triggers.*.output.sender.mode' => ['required_with:adapter_config.in.custom_triggers.*.output.sender', 'in:bot,webhook'],
        'adapter_config.in.custom_triggers.*.output.sender.name' => ['sometimes', 'nullable', 'string', 'max:80'],
        'adapter_config.in.custom_triggers.*.output.sender.avatar_url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
        'adapter_config.avatar_url' => ['sometimes', 'nullable', 'string', 'max:500', 'regex:/^https:\/\//'],
    ]);

    foreach ($data['adapter_config']['in']['custom_triggers'] ?? [] as $trigger) {
        abort_if(
            ($trigger['remove'] ?? false) !== true && trim((string) ($trigger['pattern'] ?? '')) === '',
            422,
            'Each custom trigger needs a console pattern.',
        );
    }

    // Keep the panel API aligned with the canonical JSON schema: embed output must
    // contain an embed object, while plain output must not retain stale embed data.
    $canonicalOutputs = [];
    foreach ($data['adapter_config']['events'] ?? [] as $event) {
        if (isset($event['output']) && is_array($event['output'])) {
            $canonicalOutputs[] = $event['output'];
        }
    }
    foreach ($data['adapter_config']['in']['custom_triggers'] ?? [] as $trigger) {
        if (isset($trigger['output']) && is_array($trigger['output'])) {
            $canonicalOutputs[] = $trigger['output'];
        }
    }
    foreach ($canonicalOutputs as $output) {
        abort_if(
            ($output['format'] ?? null) === 'embed' && !is_array($output['embed'] ?? null),
            422,
            'Embed output requires an embed configuration.',
        );
        abort_if(
            ($output['format'] ?? null) === 'plain' && array_key_exists('embed', $output),
            422,
            'Plain output cannot contain embed configuration.',
        );
    }

    $catalog = collect((array) ($decode($binding->adapters) ?? []));
    abort_if(
        $data['game_adapter'] !== null && $catalog->isNotEmpty() && !$catalog->contains('id', $data['game_adapter']),
        422,
        'Unknown game adapter.',
    );
    // Every game server relays into its own channel. The other server is not named: it may belong
    // to another customer in the same Discord server. Without any channel the UI warns instead.
    $resolvedChannel = $binding->integration_channel_id;
    $eventChannels = array_filter($data['event_channels'] ?? [], fn ($channel): bool => $channel !== null && $channel !== '');
    $template = trim((string) ($data['chat_in_options']['template'] ?? ''));
    abort_if($template !== '' && !str_contains($template, '{message}'), 422, 'The chat message template must include {message}.');
    $chatInOptions = null;
    $format = $data['chat_in_options']['format'] ?? 'plain';
    $title = trim((string) ($data['chat_in_options']['title'] ?? ''));
    $color = $data['chat_in_options']['color'] ?? null;
    $sender = $data['chat_in_options']['sender'] ?? 'webhook';
    if ($format === 'embed' || $sender !== 'webhook' || ($template !== '' && $template !== '{message}')) {
        $chatInOptions = json_encode(array_filter([
            'format' => $format,
            'sender' => $sender,
            'name' => trim((string) ($data['chat_in_options']['name'] ?? '')) ?: null,
            'icon' => trim((string) ($data['chat_in_options']['icon'] ?? '')) ?: null,
            'author_name' => trim((string) ($data['chat_in_options']['author_name'] ?? '')) ?: null,
            'author_icon' => trim((string) ($data['chat_in_options']['author_icon'] ?? '')) ?: null,
            'footer' => trim((string) ($data['chat_in_options']['footer'] ?? '')) ?: null,
            'footer_icon' => trim((string) ($data['chat_in_options']['footer_icon'] ?? '')) ?: null,
            'thumbnail' => trim((string) ($data['chat_in_options']['thumbnail'] ?? '')) ?: null,
            'fields' => empty($data['chat_in_options']['fields'] ?? []) ? null : array_values($data['chat_in_options']['fields']),
            'template' => $template !== '' ? $template : '{message}',
            'title' => $title !== '' ? $title : null,
            'color' => $color,
        ], fn ($value): bool => $value !== null), JSON_THROW_ON_ERROR);
    }
    foreach (array_keys($data['adapter_config']['events'] ?? []) as $event) {
        abort_unless(preg_match('/^[a-z][a-z0-9_]{0,31}$/', (string) $event) === 1, 422, 'Unknown event.');
    }
    $eventSenders = [];
    foreach ($data['event_senders'] ?? [] as $event => $sender) {
        abort_unless(preg_match('/^[a-z][a-z0-9_]{0,31}$/', (string) $event) === 1, 422, 'Unknown event.');
        $eventSenders[$event] = [
            'mode' => ($sender['mode'] ?? 'bot') === 'webhook' ? 'webhook' : 'bot',
            'name' => trim((string) ($sender['name'] ?? '')) ?: null,
            'icon' => trim((string) ($sender['icon'] ?? '')) ?: null,
        ];
    }
    foreach (array_keys($eventChannels) as $event) {
        abort_unless(preg_match('/^[a-z][a-z0-9_]{0,31}$/', (string) $event) === 1, 422, 'Unknown event.');
    }
    foreach ($eventChannels as $channel) {
        abort_unless(
            DB::table('ext_pterorelay_discord_channels')
                ->where('guild_id', $binding->guild_id)->where('discord_id', $channel)->exists(),
            422,
            'A channel does not belong to this Discord server.',
        );
    }
    if ((bool) $data['chat_enabled'] && $resolvedChannel !== null
        && in_array((string) $resolvedChannel, $usedChannels((int) $binding->guild_id, $bindingId), true)) {
        $name = DB::table('ext_pterorelay_discord_channels')->where('guild_id', $binding->guild_id)
            ->where('discord_id', $resolvedChannel)->value('name');
        abort(422, '#'.($name ?? $resolvedChannel).' is already used for chat by another server. Pick a channel for this server.');
    }

    // The broadcast command runs on the server console for every Discord message. The game decides
    // the default command (and which characters are stripped from chat), so changing either needs
    // the console permission in Pterodactyl.
    $config = $data['adapter_config'];
    $stored = $decode($binding->adapter_config) ?? [];
    abort_if(
        (($config['out'] ?? null) != ($stored['out'] ?? null) || $data['game_adapter'] !== $binding->game_adapter)
            && !$request->user()->can('control.console', $server),
        403,
        'Changing the game or the broadcast command requires the console permission on this server.',
    );
    // Relaying reads the server console, and the patterns decide which lines reach Discord: turning
    // the relay on or changing what it matches needs the permission to read the console.
    abort_if(
        ((bool) $data['chat_enabled'] && !(bool) $binding->chat_enabled || ($config['in'] ?? null) != ($stored['in'] ?? null))
            && !$request->user()->can('websocket.connect', $server),
        403,
        'Turning on the relay or changing its patterns requires the permission to read the console on this server.',
    );

    // Patterns are Python regular expressions; reject the ones PCRE cannot compile either.
    $patterns = array_filter([
        $config['in']['line_prefix'] ?? null,
        ...array_values($config['in']['patterns'] ?? []),
        ...($config['in']['ignore'] ?? []),
        ...array_column($config['in']['custom_triggers'] ?? [], 'pattern'),
        ...array_column($config['events'] ?? [], 'pattern'),
    ], static fn (mixed $value): bool => is_string($value) && (str_starts_with($value, '^') || str_starts_with($value, 're:')));
    foreach (array_map(static fn (string $value): string => str_starts_with($value, 're:') ? substr($value, 3) : $value, $patterns) as $regex) {
        // \x01 never occurs in a real pattern, so it is a safe delimiter.
        abort_if(@preg_match("\x01{$regex}\x01u", '') === false, 422, "Invalid pattern: {$regex}");
    }

    $updates = [
        'game_adapter' => $data['game_adapter'],
        'chat_enabled' => $data['chat_enabled'],
        'disabled_features' => empty($data['disabled_features']) ? null : json_encode(array_values($data['disabled_features']), JSON_THROW_ON_ERROR),
        'event_channels' => $eventChannels === [] ? null : json_encode($eventChannels, JSON_THROW_ON_ERROR),
        'adapter_config' => $config === null || $config === [] ? null : json_encode($config, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE),
        'updated_at' => now(),
    ];

    // Legacy output columns are optional during the canonical-output migration. If an older
    // panel still sends them, keep accepting them; otherwise leave existing fallback data intact.
    if (array_key_exists('event_colors', $data)) {
        $updates['event_colors'] = $data['event_colors'] === null ? null : json_encode($data['event_colors'], JSON_THROW_ON_ERROR);
    }
    if (array_key_exists('event_senders', $data)) {
        $updates['event_senders'] = $eventSenders === [] ? null : json_encode($eventSenders, JSON_THROW_ON_ERROR);
    }
    if (array_key_exists('chat_in_options', $data)) {
        $updates['chat_in_options'] = $chatInOptions;
    }

    DB::table('ext_pterorelay_server_guild')->where('id', $bindingId)->update($updates);

    return response()->noContent();
});

Route::post('/settings', function (Request $request, Server $server) use ($isAdmin, $decode, $suggestAdapter, $usedChannels) {
    abort_unless($request->user()->can('ext.pterorelay-discord.configure', $server), 403);
    $data = $request->validate([
        'code' => ['required_without:guild_id', 'nullable', 'string', 'max:32'],
        'guild_id' => ['required_without:code', 'nullable', 'integer', 'exists:ext_pterorelay_guilds,id'],
    ]);
    if (!empty($data['code'])) {
        $code = strtoupper(preg_replace('/[^A-Za-z0-9]/', '', $data['code']) ?? '');
        $link = DB::table('ext_pterorelay_link_codes')->where('code', $code)->where('expires_at', '>', now())->first();
        abort_if($link === null, 422, 'The link code is invalid or has expired. Create a new one with /link in Discord.');
        // Deleting is the claim: of two requests with the same code, only one removes the row.
        abort_unless(DB::table('ext_pterorelay_link_codes')->where('id', $link->id)->delete() === 1, 422,
            'The link code is invalid or has expired. Create a new one with /link in Discord.');
        $guildId = (int) $link->guild_id;
    } else {
        abort_unless($isAdmin($request), 403, 'Use a link code from /link in Discord to link this server.');
        $guildId = (int) $data['guild_id'];
    }
    $data['guild_id'] = $guildId;
    $existing = DB::table('ext_pterorelay_server_guild')
        ->where('server_id', $server->id)->where('guild_id', $data['guild_id'])->first();
    if ($existing === null) {
        // Start relaying right away with the game suggested by the egg, when the user may: the
        // game decides the console command (console permission) and the relay reads the console.
        $catalog = $decode(DB::table('ext_pterorelay_guilds as guild')->join('ext_pterorelay_agents as agent', 'agent.id', '=', 'guild.agent_id')
            ->where('guild.id', $data['guild_id'])->value('agent.adapters'));
        $suggested = is_array($catalog) && $request->user()->can('control.console', $server) ? $suggestAdapter($catalog, $server) : null;
        $relay = $suggested !== null && $request->user()->can('websocket.connect', $server);
        // The new link has no channel of its own yet. When another server already relays into the
        // integration channel, the relay stays off (the game is still set) until the user picks a
        // channel for this one.
        $integrationChannel = DB::table('ext_pterorelay_guilds')->where('id', $data['guild_id'])->value('integration_channel_id');
        $channelTaken = $integrationChannel !== null && in_array((string) $integrationChannel, $usedChannels($data['guild_id']), true);
        $bindingId = DB::table('ext_pterorelay_server_guild')->insertGetId([
            'server_id' => $server->id, 'guild_id' => $data['guild_id'], 'enabled' => true,
            'game_adapter' => $relay ? $suggested['id'] : null, 'chat_enabled' => $relay && !$channelTaken,
            'created_at' => now(), 'updated_at' => now(),
        ]);

        return response()->json(['id' => $bindingId, 'created' => true], 201);
    }

    DB::table('ext_pterorelay_server_guild')->where('id', $existing->id)->update(['enabled' => true, 'updated_at' => now()]);

    return response()->json(['id' => $existing->id, 'created' => false]);
});

// Unlinks a Discord server from this game server.
Route::delete('/settings/{bindingId}', function (Request $request, Server $server, int $bindingId) {
    abort_unless($request->user()->can('ext.pterorelay-discord.configure', $server), 403);
    $deleted = DB::table('ext_pterorelay_server_guild')->where('id', $bindingId)->where('server_id', $server->id)->delete();
    abort_if($deleted === 0, 404);

    return response()->noContent();
})->where('bindingId', '[0-9]+');
