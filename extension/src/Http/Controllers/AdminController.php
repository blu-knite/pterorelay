<?php

declare(strict_types=1);

namespace PteroRelay\Http\Controllers;

use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use PteroRelay\Models\Agent;
use Throwable;

final class AdminController
{
    /** Permissions the invite link asks for: View Channels, Send Messages, Embed Links, Read Message History, Add Reactions, Manage Webhooks. */
    public const INVITE_PERMISSIONS = 1024 + 2048 + 16384 + 65536 + 64 + 536870912;

    public function overview(): JsonResponse
    {
        $decode = static fn (mixed $value): mixed => is_string($value) ? json_decode($value, true) : $value;
        // Names for the servers diagnostics refer to, so the admin page can link to them.
        $uuids = Agent::query()->pluck('diagnostics')->flatMap(fn (mixed $value) => collect((array) data_get($decode($value), 'problems', []))->pluck('server'))
            ->filter()->unique()->values();
        $uuids = $uuids->merge(DB::table('ext_pterorelay_diagnostic_events')->whereNotNull('server_uuid')->pluck('server_uuid'))
            ->filter()->unique()->values();
        $servers = DB::table('servers')->whereIn('uuid', $uuids)->get(['uuid', 'name'])
            ->mapWithKeys(fn (object $server): array => [$server->uuid => ['name' => $server->name, 'identifier' => substr($server->uuid, 0, 8)]]);

        return new JsonResponse([
            'servers' => $servers,
            'invite_permissions' => self::INVITE_PERMISSIONS,
            'relayed_servers' => DB::table('ext_pterorelay_server_guild')->where('enabled', true)->where('chat_enabled', true)->count(),
            'linked_servers' => DB::table('ext_pterorelay_server_guild')->where('enabled', true)->count(),
            'agents' => Agent::query()->get(['id', 'public_id', 'name', 'version', 'last_seen_at', 'server_uuid', 'bot', 'diagnostics'])
                ->map(fn (Agent $agent): array => [
                    'public_id' => $agent->public_id, 'name' => $agent->name, 'version' => $agent->version,
                    'last_seen_at' => $agent->last_seen_at?->toAtomString(), 'server_uuid' => $agent->server_uuid,
                    'bot' => $decode($agent->bot), 'diagnostics' => $decode($agent->diagnostics),
                ]),
            'guilds' => DB::table('ext_pterorelay_guilds')->get()->map(function (object $guild): object {
                $guild->channels = DB::table('ext_pterorelay_discord_channels')->where('guild_id', $guild->id)->orderBy('position')
                    ->get(['discord_id', 'name', 'can_send', 'can_webhook']);
                return $guild;
            }),
        ]);
    }

    public function diagnosticHistory(Request $request): JsonResponse
    {
        $filters = $request->validate([
            'page' => ['sometimes', 'integer', 'min:1'],
            'per_page' => ['sometimes', 'integer', 'min:10', 'max:100'],
            'agent' => ['sometimes', 'string', 'uuid'],
            'status' => ['sometimes', 'in:all,active,resolved'],
            'severity' => ['sometimes', 'in:all,error,warning'],
            'kind' => ['sometimes', 'string', 'max:40'],
            'search' => ['sometimes', 'string', 'max:100'],
        ]);

        $query = DB::table('ext_pterorelay_diagnostic_events as events')
            ->join('ext_pterorelay_agents as agents', 'agents.id', '=', 'events.agent_id')
            ->select([
                'events.id', 'events.kind', 'events.severity', 'events.server_uuid as server',
                'events.guild_id as guild', 'events.message', 'events.first_seen_at',
                'events.last_seen_at', 'events.resolved_at',
                'agents.public_id as agent_public_id', 'agents.name as agent_name',
            ]);

        if (!empty($filters['agent'])) {
            $query->where('agents.public_id', $filters['agent']);
        }
        if (($filters['status'] ?? 'all') === 'active') {
            $query->whereNull('events.resolved_at');
        } elseif (($filters['status'] ?? 'all') === 'resolved') {
            $query->whereNotNull('events.resolved_at');
        }
        if (($filters['severity'] ?? 'all') !== 'all') {
            $query->where('events.severity', $filters['severity']);
        }
        if (!empty($filters['kind'])) {
            $query->where('events.kind', $filters['kind']);
        }
        if (!empty($filters['search'])) {
            $search = '%'.addcslashes($filters['search'], '%_\\\\').'%';
            $query->where(function ($where) use ($search): void {
                $where->where('agents.name', 'like', $search)
                    ->orWhere('events.kind', 'like', $search)
                    ->orWhere('events.message', 'like', $search)
                    ->orWhere('events.server_uuid', 'like', $search)
                    ->orWhere('events.guild_id', 'like', $search);
            });
        }

        $page = $query->orderByDesc('events.first_seen_at')->orderByDesc('events.id')
            ->paginate((int) ($filters['per_page'] ?? 25));

        /** @var list<object> $pageItems */
        $pageItems = $page->items();
        $items = array_map(static fn (object $event): array => [
            'agent' => ['public_id' => $event->agent_public_id, 'name' => $event->agent_name],
            'event' => [
                'id' => $event->id, 'kind' => $event->kind, 'severity' => $event->severity,
                'server' => $event->server, 'guild' => $event->guild, 'message' => $event->message,
                'first_seen_at' => $event->first_seen_at, 'last_seen_at' => $event->last_seen_at,
                'resolved_at' => $event->resolved_at,
            ],
        ], $pageItems);

        $kinds = DB::table('ext_pterorelay_diagnostic_events')
            ->select('kind')->distinct()->orderBy('kind')->pluck('kind')->all();

        return new JsonResponse([
            'kinds' => $kinds,
            'data' => $items,
            'current_page' => $page->currentPage(),
            'last_page' => $page->lastPage(),
            'per_page' => $page->perPage(),
            'total' => $page->total(),
        ]);
    }

    /** Checks a bot token with Discord before deploying; the token is not stored. */
    public function validateToken(Request $request): JsonResponse
    {
        $data = $request->validate(['token' => ['required', 'string', 'max:200', 'regex:/^[A-Za-z0-9_.-]+$/']]);
        try {
            $response = Http::timeout(8)->acceptJson()->withHeaders(['Authorization' => 'Bot '.$data['token']])
                ->get('https://discord.com/api/v10/applications/@me');
        } catch (Throwable) {
            abort(502, 'Discord could not be reached.');
        }
        abort_if($response->status() === 401, 422, 'Discord rejected this token. Copy it again from the Developer Portal (Bot → Reset Token).');
        abort_unless($response->successful(), 502, 'Discord returned an unexpected error.');
        $application = $response->json();
        $applicationId = is_array($application) ? ($application['id'] ?? null) : null;
        $applicationName = is_array($application) ? ($application['name'] ?? null) : null;
        abort_unless(
            is_string($applicationId)
            && preg_match('/^\\d{17,20}$/D', $applicationId) === 1
            && is_string($applicationName)
            && trim($applicationName) !== '',
            502,
            'Discord returned invalid application metadata.',
        );
        $flags = (int) ($application['flags'] ?? 0);
        $botName = data_get($application, 'bot.username');

        return new JsonResponse([
            'application_id' => $applicationId,
            'name' => $applicationName,
            'bot_name' => is_string($botName) ? $botName : '',
            // GATEWAY_MESSAGE_CONTENT (1 << 19) or GATEWAY_MESSAGE_CONTENT_LIMITED (1 << 18).
            'message_content' => ($flags & (1 << 19)) !== 0 || ($flags & (1 << 18)) !== 0,
            'invite_url' => self::inviteUrl($applicationId),
        ]);
    }

    public static function inviteUrl(string $applicationId): string
    {
        return 'https://discord.com/oauth2/authorize?'.http_build_query([
            'client_id' => $applicationId, 'scope' => 'bot applications.commands', 'permissions' => self::INVITE_PERMISSIONS,
        ]);
    }

    public function updateGuild(Request $request, int $guildId): Response
    {
        $data = $request->validate([
            'integration_channel_id' => ['present', 'nullable', 'string', 'regex:/^\d{1,20}$/'],
            'notification_channel_id' => ['present', 'nullable', 'string', 'regex:/^\d{1,20}$/'],
        ]);
        abort_unless(DB::table('ext_pterorelay_guilds')->where('id', $guildId)->exists(), 404);
        foreach ($data as $channelId) {
            abort_if(
                $channelId !== null && !DB::table('ext_pterorelay_discord_channels')->where('guild_id', $guildId)->where('discord_id', $channelId)->exists(),
                422,
                'The channel does not belong to this Discord server.',
            );
        }
        DB::table('ext_pterorelay_guilds')->where('id', $guildId)->update($data + ['updated_at' => now()]);

        return new Response(status: 204);
    }

    public function createAgent(Request $request): JsonResponse
    {
        $data = $request->validate(['name' => ['required', 'string', 'max:80', 'regex:/.*\\S.*/']]);
        $data['name'] = trim($data['name']);
        $secret = bin2hex(random_bytes(32));
        $agent = Agent::query()->create([
            'public_id' => (string) Str::uuid(),
            'name' => $data['name'],
            'secret' => $secret,
        ]);

        return new JsonResponse(['agent_id' => $agent->public_id, 'secret' => $secret], 201);
    }

    public function rotateAgentSecret(string $publicId): JsonResponse
    {
        /** @var Agent|null $agent */
        $agent = Agent::query()->where('public_id', $publicId)->first();
        abort_if($agent === null, 404);

        $secret = bin2hex(random_bytes(32));
        $agent->forceFill(['secret' => $secret])->save();

        return new JsonResponse(['agent_id' => $agent->public_id, 'secret' => $secret]);
    }

    public function deleteAgent(string $publicId): Response
    {
        $deleted = Agent::query()->where('public_id', $publicId)->delete();
        abort_if($deleted === 0, 404);

        return new Response(status: 204);
    }
}
