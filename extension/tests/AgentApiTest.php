<?php

declare(strict_types=1);

namespace Pterodactyl\Tests\Pest\Integration\PteroRelay\AgentApiTest;

use Illuminate\Foundation\Testing\DatabaseTransactions;
use Illuminate\Support\Facades\DB;
use Pterodactyl\Contracts\Servers\SendsServerCommands;
use Pterodactyl\Models\Server;
use Pterodactyl\Tests\Integration\IntegrationTestCase;
use Pterodactyl\Tests\Integration\PteroRelay\Support;
use PteroRelay\Models\Agent;

uses(IntegrationTestCase::class, DatabaseTransactions::class);

beforeEach(function (): void {
    $this->extensionDirectory = Support::install();
    $this->agent = Support::agent();
    $this->guild = Support::guild($this->agent);
    [, $this->server] = $this->generateTestAccount();
    $this->sent = [];
    $sent = &$this->sent;
    $this->app->instance(SendsServerCommands::class, new class($sent) implements SendsServerCommands {
        public function __construct(private array &$sent) {}

        public function send(Server $server, string $command): void
        {
            $this->sent[] = $command;
        }
    });
});

afterEach(function (): void {
    Support::uninstall($this->extensionDirectory);
});

function agentCall(object $test, Agent $agent, string $method, string $path, array $body = [], array $headers = []): \Illuminate\Testing\TestResponse
{
    $content = $method === 'GET' ? '' : json_encode($body, JSON_THROW_ON_ERROR);

    $headers = [...Support::signed($agent, $method, $path, $content), ...$headers];

    // json() encodes the body exactly like $content, which the signature covers.
    return $method === 'GET' ? $test->get($path, $headers) : $test->json($method, $path, $body, $headers);
}

function chatBody(array $overrides = []): array
{
    return [
        'guild_id' => '111111111111111111', 'discord_user_id' => '222222222222222222',
        'commands' => ['tellraw @a {"text":"hi"}'], ...$overrides,
    ];
}

test('the bundle version is public and matches the manifest', function (): void {
    $manifest = json_decode((string) file_get_contents(Support::SOURCE.'/extension.json'), true);

    $this->get('/pterorelay-agent/bundle/version')->assertOk()->assertContent($manifest['version']);
});

test('a correctly signed request is accepted and records the agent version', function (): void {
    agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk()->assertJsonPath('version', 1);

    expect($this->agent->fresh()->version)->toBe('test')
        ->and($this->agent->fresh()->last_seen_at)->not->toBeNull();
});

test('requests without a valid signature are refused', function (array $headers): void {
    agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config', [], $headers)->assertUnauthorized();
})->with([
    'wrong signature' => [['X-PteroRelay-Signature' => str_repeat('a', 64)]],
    'unknown agent' => [['X-PteroRelay-Agent' => '00000000-0000-0000-0000-000000000000']],
    'malformed nonce' => [['X-PteroRelay-Nonce' => 'short']],
    'missing headers' => [['X-PteroRelay-Timestamp' => '']],
]);

test('a request signed for another path is refused', function (): void {
    $headers = Support::signed($this->agent, 'GET', '/pterorelay-agent/heartbeat');

    $this->get('/pterorelay-agent/config', $headers)->assertUnauthorized();
});

test('an old timestamp is refused', function (): void {
    $headers = Support::signed($this->agent, 'GET', '/pterorelay-agent/config', '', time() - 120);

    $this->get('/pterorelay-agent/config', $headers)->assertUnauthorized();
});

test('a replayed nonce is refused', function (): void {
    $headers = Support::signed($this->agent, 'GET', '/pterorelay-agent/config', '', null, 'replayed-nonce-0000000000');

    $this->get('/pterorelay-agent/config', $headers)->assertOk();
    $this->get('/pterorelay-agent/config', $headers)->assertStatus(409);
});

test('the heartbeat syncs guilds and channels and skips guilds of other agents', function (): void {
    $other = Support::agent();
    Support::guild($other, '999999999999999999');

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => [
        ['id' => '111111111111111111', 'name' => 'Renamed', 'channels' => [['id' => '444444444444444444', 'name' => 'chat', 'position' => 0, 'can_send' => true, 'can_webhook' => true]]],
        ['id' => '999999999999999999', 'name' => 'Stolen'],
    ]])->assertSuccessful();

    expect(DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->value('name'))->toBe('Renamed')
        ->and(DB::table('ext_pterorelay_discord_channels')->where('guild_id', $this->guild)->count())->toBe(1)
        ->and(DB::table('ext_pterorelay_guilds')->where('discord_id', '999999999999999999')->value('agent_id'))->toBe($other->id);
});

test('heartbeat diagnostics are persisted and cleared when an agent reports recovery', function (): void {
    $problem = [
        'kind' => 'event_output',
        'severity' => 'error',
        'server' => $this->server->uuid,
        'guild' => null,
        'message' => 'Event output exceeds the Discord embed description maximum 4096.',
        'since' => '2026-12-29T00:00:00+00:00',
    ];

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', [
        'diagnostics' => ['problems' => [$problem], 'relayed' => 1, 'live' => 1, 'websocket' => 1],
    ])->assertSuccessful();

    expect(json_decode($this->agent->fresh()->diagnostics, true))
        ->toMatchArray(['problems' => [$problem], 'relayed' => 1, 'live' => 1, 'websocket' => 1])
        ->and(DB::table('ext_pterorelay_diagnostic_events')->where('agent_id', $this->agent->id)->count())->toBe(1);

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', [
        'diagnostics' => ['problems' => [$problem], 'relayed' => 1, 'live' => 1, 'websocket' => 1],
    ])->assertSuccessful();

    expect(DB::table('ext_pterorelay_diagnostic_events')->where('agent_id', $this->agent->id)->count())->toBe(1)
        ->and(DB::table('ext_pterorelay_diagnostic_events')->where('agent_id', $this->agent->id)->whereNull('resolved_at')->count())->toBe(1);

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', [
        'diagnostics' => ['problems' => [], 'relayed' => 1, 'live' => 1, 'websocket' => 1],
    ])->assertSuccessful();

    expect(json_decode($this->agent->fresh()->diagnostics, true))
        ->toMatchArray(['problems' => [], 'relayed' => 1, 'live' => 1, 'websocket' => 1])
        ->and(DB::table('ext_pterorelay_diagnostic_events')->where('agent_id', $this->agent->id)->whereNotNull('resolved_at')->count())->toBe(1);

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', [
        'diagnostics' => ['problems' => [$problem], 'relayed' => 1, 'live' => 1, 'websocket' => 1],
    ])->assertSuccessful();

    expect(DB::table('ext_pterorelay_diagnostic_events')->where('agent_id', $this->agent->id)->count())->toBe(2)
        ->and(DB::table('ext_pterorelay_diagnostic_events')->where('agent_id', $this->agent->id)->whereNull('resolved_at')->count())->toBe(1);
});

test('keyed diagnostics update their message without creating duplicate history rows', function (): void {
    $problem = [
        'kind' => 'event_output', 'key' => 'event_output:player_join', 'severity' => 'error',
        'server' => $this->server->uuid, 'guild' => null, 'message' => 'Initial validation error.',
    ];

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', [
        'diagnostics' => ['problems' => [$problem]],
    ])->assertSuccessful();

    $problem['message'] = 'Updated validation error.';
    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', [
        'diagnostics' => ['problems' => [$problem]],
    ])->assertSuccessful();

    $events = DB::table('ext_pterorelay_diagnostic_events')->where('agent_id', $this->agent->id)->get();
    expect($events)->toHaveCount(1)
        ->and($events->first()->message)->toBe('Updated validation error.')
        ->and($events->first()->resolved_at)->toBeNull();
});

test('config lists linked servers but never the agent\'s own server', function (): void {
    [, $own] = $this->generateTestAccount();
    Support::bind($this->server, $this->guild);
    Support::bind($own, $this->guild);
    $this->agent->forceFill(['server_uuid' => $own->uuid])->save();

    $servers = agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk()->json('servers');

    expect(array_column($servers, 'uuid'))->toBe([$this->server->uuid]);
});


test('config syncs canonical preset overrides, custom triggers and disabled features to the agent', function (): void {
    $output = [
        'format' => 'embed',
        'message' => ['content' => '{player} joined'],
        'embed' => ['title' => 'Welcome', 'description' => '{player} joined'],
        'sender' => ['mode' => 'webhook', 'name' => '{player}', 'avatar_url' => 'https://example.com/player.png'],
    ];
    $overrides = [
        'events' => ['join' => ['output' => $output]],
        'in' => ['custom_triggers' => [[
            'id' => 'moderation-kick', 'name' => 'kick', 'enabled' => true,
            'pattern' => '^KICK (?P<player>.+)
    [, $other] = $this->generateTestAccount();
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['notification_channel_id' => '444444444444444444']);
    Support::bind($this->server, $this->guild, ['notification_channel_id' => '555555555555555555']);
    Support::bind($other, $this->guild);

    $servers = collect(agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk()->json('servers'))->keyBy('uuid');

    expect($servers[$this->server->uuid]['notification_channel_id'])->toBe('555555555555555555')
        ->and($servers[$other->uuid]['notification_channel_id'])->toBe('444444444444444444');
});

test('config includes the address players connect to', function (): void {
    [, $other] = $this->generateTestAccount();
    Support::bind($this->server, $this->guild, ['address' => 'play.example.com:25565']);
    Support::bind($other, $this->guild);

    $servers = collect(agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk()->json('servers'))->keyBy('uuid');

    expect($servers[$this->server->uuid]['legacy_address'])->toBe('play.example.com:25565')
        ->and($servers[$other->uuid]['legacy_address'])->toBeNull();
});

test('chat sends the broadcast command and audits it', function (): void {
    Support::bind($this->server, $this->guild);

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody())->assertNoContent();

    expect($this->sent)->toBe(['tellraw @a {"text":"hi"}'])
        ->and(DB::table('ext_pterorelay_audit_logs')->where('action', 'chat.message')->where('successful', true)->count())->toBe(1);
});

test('chat refuses commands that are not the broadcast command', function (string $command, int $status): void {
    Support::bind($this->server, $this->guild);

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody(['commands' => [$command]]))->assertStatus($status);

    expect($this->sent)->toBe([]);
})->with([
    'other command' => ['op Attacker', 422],
    'prefix in the middle' => ['stop; tellraw @a {}', 422],
    'newline injection' => ["tellraw @a {}\nop Attacker", 422],
]);

test('chat uses the binding\'s own broadcast command', function (): void {
    Support::bind($this->server, $this->guild, ['adapter_config' => json_encode(['out' => ['template' => 'say {line}']])]);

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody(['commands' => ['say hi']]))->assertNoContent();
    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody(['commands' => ['tellraw @a {}']]))->assertStatus(422);
});

test('chat is refused when chat is off, the server is unlinked or belongs to another agent', function (string $case): void {
    $agent = $this->agent;
    match ($case) {
        'chat off' => Support::bind($this->server, $this->guild, ['chat_enabled' => false]),
        'unlinked' => null,
        'other agent' => [Support::bind($this->server, $this->guild), $agent = Support::agent()],
    };

    agentCall($this, $agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody())->assertForbidden();
    expect($this->sent)->toBe([]);
})->with(['chat off', 'unlinked', 'other agent']);

test('chat relay does not depend on Discord role data', function (): void {
    Support::bind($this->server, $this->guild);

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody())->assertNoContent();
});

test('console commands work from any channel of a linked Discord server', function (): void {
    Support::bind($this->server, $this->guild);
    $body = ['guild_id' => '111111111111111111', 'discord_user_id' => '222222222222222222',
        'channel_id' => '999999999999999999', 'command' => 'list'];

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/commands", $body)->assertSuccessful();
    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/commands",
        [...$body, 'command' => "list\nop x"])->assertUnprocessable();

    expect($this->sent)->toBe(['list']);
});

test('console commands from a Discord server the game server is not linked to are refused', function (): void {
    $otherGuild = Support::guild(Support::agent(), '999999999999999999');
    Support::bind($this->server, $otherGuild);
    $body = ['guild_id' => '111111111111111111', 'discord_user_id' => '222222222222222222',
        'channel_id' => '999999999999999999', 'command' => 'list'];

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/commands", $body)->assertForbidden();

    expect($this->sent)->toBe([]);
});

test('the agent can never command its own server', function (): void {
    Support::bind($this->server, $this->guild);
    $this->agent->forceFill(['server_uuid' => $this->server->uuid])->save();
    $body = ['guild_id' => '111111111111111111', 'discord_user_id' => '222222222222222222', 'channel_id' => '444444444444444444', 'command' => 'list'];

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/commands", $body)->assertForbidden();
    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody())->assertForbidden();

    expect($this->sent)->toBe([]);
});

test('link codes are only issued for the agent\'s own guilds', function (): void {
    $code = agentCall($this, $this->agent, 'POST', '/pterorelay-agent/guilds/111111111111111111/link-codes', ['discord_user_id' => '222222222222222222'])
        ->assertOk()->json('code');

    expect($code)->toMatch('/^[A-Z2-9]{5}-[A-Z2-9]{5}$/');

    Support::guild(Support::agent(), '999999999999999999');
    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/guilds/999999999999999999/link-codes', ['discord_user_id' => '222222222222222222'])
        ->assertNotFound();
});

function leftAt(int $guildId): mixed
{
    return DB::table('ext_pterorelay_guilds')->where('id', $guildId)->value('left_at');
}

test('the heartbeat marks guilds the bot no longer reports as left and clears it when they are back', function (): void {
    $kept = Support::guild($this->agent, '222222222222222222');

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => [
        ['id' => '222222222222222222', 'name' => 'Kept'],
    ]])->assertSuccessful();
    expect(leftAt($this->guild))->not->toBeNull()
        ->and(leftAt($kept))->toBeNull();

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => [
        ['id' => '111111111111111111', 'name' => 'Back'], ['id' => '222222222222222222', 'name' => 'Kept'],
    ]])->assertSuccessful();
    expect(leftAt($this->guild))->toBeNull();
});

test('a guild the bot left over 30 days ago is deleted with its links', function (): void {
    $binding = Support::bind($this->server, $this->guild);
    $recent = Support::guild($this->agent, '222222222222222222');
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['left_at' => now()->subDays(31)]);
    DB::table('ext_pterorelay_guilds')->where('id', $recent)->update(['left_at' => now()->subDays(29)]);

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => []])->assertSuccessful();

    expect(DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $recent)->exists())->toBeTrue();
});

test('the heartbeat never marks or deletes guilds of other agents', function (): void {
    $other = Support::agent();
    $present = Support::guild($other, '999999999999999999');
    $old = Support::guild($other, '888888888888888888');
    DB::table('ext_pterorelay_guilds')->where('id', $old)->update(['left_at' => now()->subDays(60)]);

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => [
        ['id' => '111111111111111111', 'name' => 'Test guild'],
    ]])->assertSuccessful();

    expect(leftAt($present))->toBeNull()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $old)->exists())->toBeTrue();
});

test('a heartbeat without the guilds key leaves guilds alone', function (): void {
    $old = Support::guild($this->agent, '222222222222222222');
    DB::table('ext_pterorelay_guilds')->where('id', $old)->update(['left_at' => now()->subDays(60)]);

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['bot' => null])->assertSuccessful();

    expect(leftAt($this->guild))->toBeNull()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $old)->exists())->toBeTrue();
});

test('config skips guilds the bot has left and their servers', function (): void {
    [, $other] = $this->generateTestAccount();
    $left = Support::guild($this->agent, '222222222222222222');
    DB::table('ext_pterorelay_guilds')->where('id', $left)->update(['left_at' => now()->subDay()]);
    Support::bind($this->server, $this->guild);
    Support::bind($other, $left);

    $config = agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk();

    expect(array_column($config->json('guilds'), 'discord_id'))->toBe(['111111111111111111'])
        ->and(array_column($config->json('servers'), 'uuid'))->toBe([$this->server->uuid]);
});

test('the heartbeat prunes audit entries older than 90 days', function (): void {
    $row = fn (\DateTimeInterface $at): int => (int) DB::table('ext_pterorelay_audit_logs')->insertGetId([
        'server_id' => $this->server->id, 'guild_id' => '111111111111111111', 'discord_user_id' => '222222222222222222',
        'action' => 'chat.message', 'successful' => true, 'created_at' => $at, 'updated_at' => $at,
    ]);
    $old = $row(now()->subDays(91));
    $recent = $row(now()->subDays(89));
    \Illuminate\Support\Facades\Cache::forget('pterorelay:audit-prune');

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => [['id' => '111111111111111111', 'name' => 'Test guild']]])->assertSuccessful();

    expect(DB::table('ext_pterorelay_audit_logs')->where('id', $old)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_audit_logs')->where('id', $recent)->exists())->toBeTrue();
});

test('the heartbeat prunes only resolved diagnostic history older than 90 days', function (): void {
    $insert = function (string $kind, ?\DateTimeInterface $resolvedAt): int {
        $seen = now()->subDays(100);
        return (int) DB::table('ext_pterorelay_diagnostic_events')->insertGetId([
            'agent_id' => $this->agent->id,
            'fingerprint' => hash('sha256', $kind),
            'kind' => $kind,
            'severity' => 'error',
            'server_uuid' => $this->server->uuid,
            'guild_id' => null,
            'message' => $kind,
            'first_seen_at' => $seen,
            'last_seen_at' => $seen,
            'resolved_at' => $resolvedAt,
        ]);
    };
    $oldResolved = $insert('old-resolved', now()->subDays(91));
    $recentResolved = $insert('recent-resolved', now()->subDays(89));
    $oldActive = $insert('old-active', null);
    \Illuminate\Support\Facades\Cache::forget('pterorelay:diagnostic-prune');

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', [
        'diagnostics' => ['problems' => []],
    ])->assertSuccessful();

    expect(DB::table('ext_pterorelay_diagnostic_events')->where('id', $oldResolved)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_diagnostic_events')->where('id', $recentResolved)->exists())->toBeTrue()
        ->and(DB::table('ext_pterorelay_diagnostic_events')->where('id', $oldActive)->exists())->toBeTrue();
});

test('the agent gets a websocket token that can only read the console', function (): void {
    Support::bind($this->server, $this->guild);

    $data = agentCall($this, $this->agent, 'GET', "/pterorelay-agent/servers/{$this->server->uuid}/websocket")->assertOk()->json();

    expect($data['socket'])->toEndWith("/api/servers/{$this->server->uuid}/ws");
    $claims = json_decode(base64_decode(strtr(explode('.', $data['token'])[1], '-_', '+/')), true);
    expect($claims['permissions'])->toBe(['websocket.connect'])->and($claims['server_uuid'])->toBe($this->server->uuid);
});

test('no websocket token for servers without chat relay', function (): void {
    Support::bind($this->server, $this->guild, ['chat_enabled' => false]);

    agentCall($this, $this->agent, 'GET', "/pterorelay-agent/servers/{$this->server->uuid}/websocket")->assertNotFound();
});

test('config hands the mod download link to the agent', function (): void {
    Support::bind($this->server, $this->guild, ['mods_url' => 'https://modrinth.com/modpack/example']);

    $servers = agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk()->json('servers');

    expect($servers[0]['legacy_mods_url'])->toBe('https://modrinth.com/modpack/example');
});
,
            'output' => ['format' => 'plain', 'message' => ['content' => '{player} was kicked'], 'sender' => ['mode' => 'bot']],
        ]]],
    ];
    Support::bind($this->server, $this->guild, [
        'game_adapter' => 'counter-strike-1-6',
        'adapter_config' => json_encode($overrides, JSON_THROW_ON_ERROR),
        'disabled_features' => json_encode(['death', 'advancements'], JSON_THROW_ON_ERROR),
    ]);

    $binding = collect(agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk()->json('servers'))
        ->firstWhere('uuid', $this->server->uuid);

    expect($binding['game_adapter'])->toBe('counter-strike-1-6')
        ->and($binding['adapter_config']['events']['join']['output'])->toBe($output)
        ->and($binding['adapter_config']['in']['custom_triggers'][0]['id'])->toBe('moderation-kick')
        ->and($binding['disabled_features'])->toBe(['death', 'advancements']);
});

test('config resolves each server\'s notification channel over the Discord server\'s', function (): void {
    [, $other] = $this->generateTestAccount();
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['notification_channel_id' => '444444444444444444']);
    Support::bind($this->server, $this->guild, ['notification_channel_id' => '555555555555555555']);
    Support::bind($other, $this->guild);

    $servers = collect(agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk()->json('servers'))->keyBy('uuid');

    expect($servers[$this->server->uuid]['notification_channel_id'])->toBe('555555555555555555')
        ->and($servers[$other->uuid]['notification_channel_id'])->toBe('444444444444444444');
});

test('config includes the address players connect to', function (): void {
    [, $other] = $this->generateTestAccount();
    Support::bind($this->server, $this->guild, ['address' => 'play.example.com:25565']);
    Support::bind($other, $this->guild);

    $servers = collect(agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk()->json('servers'))->keyBy('uuid');

    expect($servers[$this->server->uuid]['legacy_address'])->toBe('play.example.com:25565')
        ->and($servers[$other->uuid]['legacy_address'])->toBeNull();
});

test('chat sends the broadcast command and audits it', function (): void {
    Support::bind($this->server, $this->guild);

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody())->assertNoContent();

    expect($this->sent)->toBe(['tellraw @a {"text":"hi"}'])
        ->and(DB::table('ext_pterorelay_audit_logs')->where('action', 'chat.message')->where('successful', true)->count())->toBe(1);
});

test('chat refuses commands that are not the broadcast command', function (string $command, int $status): void {
    Support::bind($this->server, $this->guild);

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody(['commands' => [$command]]))->assertStatus($status);

    expect($this->sent)->toBe([]);
})->with([
    'other command' => ['op Attacker', 422],
    'prefix in the middle' => ['stop; tellraw @a {}', 422],
    'newline injection' => ["tellraw @a {}\nop Attacker", 422],
]);

test('chat uses the binding\'s own broadcast command', function (): void {
    Support::bind($this->server, $this->guild, ['adapter_config' => json_encode(['out' => ['template' => 'say {line}']])]);

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody(['commands' => ['say hi']]))->assertNoContent();
    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody(['commands' => ['tellraw @a {}']]))->assertStatus(422);
});

test('chat is refused when chat is off, the server is unlinked or belongs to another agent', function (string $case): void {
    $agent = $this->agent;
    match ($case) {
        'chat off' => Support::bind($this->server, $this->guild, ['chat_enabled' => false]),
        'unlinked' => null,
        'other agent' => [Support::bind($this->server, $this->guild), $agent = Support::agent()],
    };

    agentCall($this, $agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody())->assertForbidden();
    expect($this->sent)->toBe([]);
})->with(['chat off', 'unlinked', 'other agent']);

test('chat relay does not depend on Discord role data', function (): void {
    Support::bind($this->server, $this->guild);

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody())->assertNoContent();
});

test('console commands work from any channel of a linked Discord server', function (): void {
    Support::bind($this->server, $this->guild);
    $body = ['guild_id' => '111111111111111111', 'discord_user_id' => '222222222222222222',
        'channel_id' => '999999999999999999', 'command' => 'list'];

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/commands", $body)->assertSuccessful();
    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/commands",
        [...$body, 'command' => "list\nop x"])->assertUnprocessable();

    expect($this->sent)->toBe(['list']);
});

test('console commands from a Discord server the game server is not linked to are refused', function (): void {
    $otherGuild = Support::guild(Support::agent(), '999999999999999999');
    Support::bind($this->server, $otherGuild);
    $body = ['guild_id' => '111111111111111111', 'discord_user_id' => '222222222222222222',
        'channel_id' => '999999999999999999', 'command' => 'list'];

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/commands", $body)->assertForbidden();

    expect($this->sent)->toBe([]);
});

test('the agent can never command its own server', function (): void {
    Support::bind($this->server, $this->guild);
    $this->agent->forceFill(['server_uuid' => $this->server->uuid])->save();
    $body = ['guild_id' => '111111111111111111', 'discord_user_id' => '222222222222222222', 'channel_id' => '444444444444444444', 'command' => 'list'];

    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/commands", $body)->assertForbidden();
    agentCall($this, $this->agent, 'POST', "/pterorelay-agent/servers/{$this->server->uuid}/chat", chatBody())->assertForbidden();

    expect($this->sent)->toBe([]);
});

test('link codes are only issued for the agent\'s own guilds', function (): void {
    $code = agentCall($this, $this->agent, 'POST', '/pterorelay-agent/guilds/111111111111111111/link-codes', ['discord_user_id' => '222222222222222222'])
        ->assertOk()->json('code');

    expect($code)->toMatch('/^[A-Z2-9]{5}-[A-Z2-9]{5}$/');

    Support::guild(Support::agent(), '999999999999999999');
    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/guilds/999999999999999999/link-codes', ['discord_user_id' => '222222222222222222'])
        ->assertNotFound();
});

function leftAt(int $guildId): mixed
{
    return DB::table('ext_pterorelay_guilds')->where('id', $guildId)->value('left_at');
}

test('the heartbeat marks guilds the bot no longer reports as left and clears it when they are back', function (): void {
    $kept = Support::guild($this->agent, '222222222222222222');

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => [
        ['id' => '222222222222222222', 'name' => 'Kept'],
    ]])->assertSuccessful();
    expect(leftAt($this->guild))->not->toBeNull()
        ->and(leftAt($kept))->toBeNull();

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => [
        ['id' => '111111111111111111', 'name' => 'Back'], ['id' => '222222222222222222', 'name' => 'Kept'],
    ]])->assertSuccessful();
    expect(leftAt($this->guild))->toBeNull();
});

test('a guild the bot left over 30 days ago is deleted with its links', function (): void {
    $binding = Support::bind($this->server, $this->guild);
    $recent = Support::guild($this->agent, '222222222222222222');
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['left_at' => now()->subDays(31)]);
    DB::table('ext_pterorelay_guilds')->where('id', $recent)->update(['left_at' => now()->subDays(29)]);

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => []])->assertSuccessful();

    expect(DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $recent)->exists())->toBeTrue();
});

test('the heartbeat never marks or deletes guilds of other agents', function (): void {
    $other = Support::agent();
    $present = Support::guild($other, '999999999999999999');
    $old = Support::guild($other, '888888888888888888');
    DB::table('ext_pterorelay_guilds')->where('id', $old)->update(['left_at' => now()->subDays(60)]);

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => [
        ['id' => '111111111111111111', 'name' => 'Test guild'],
    ]])->assertSuccessful();

    expect(leftAt($present))->toBeNull()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $old)->exists())->toBeTrue();
});

test('a heartbeat without the guilds key leaves guilds alone', function (): void {
    $old = Support::guild($this->agent, '222222222222222222');
    DB::table('ext_pterorelay_guilds')->where('id', $old)->update(['left_at' => now()->subDays(60)]);

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['bot' => null])->assertSuccessful();

    expect(leftAt($this->guild))->toBeNull()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $old)->exists())->toBeTrue();
});

test('config skips guilds the bot has left and their servers', function (): void {
    [, $other] = $this->generateTestAccount();
    $left = Support::guild($this->agent, '222222222222222222');
    DB::table('ext_pterorelay_guilds')->where('id', $left)->update(['left_at' => now()->subDay()]);
    Support::bind($this->server, $this->guild);
    Support::bind($other, $left);

    $config = agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk();

    expect(array_column($config->json('guilds'), 'discord_id'))->toBe(['111111111111111111'])
        ->and(array_column($config->json('servers'), 'uuid'))->toBe([$this->server->uuid]);
});

test('the heartbeat prunes audit entries older than 90 days', function (): void {
    $row = fn (\DateTimeInterface $at): int => (int) DB::table('ext_pterorelay_audit_logs')->insertGetId([
        'server_id' => $this->server->id, 'guild_id' => '111111111111111111', 'discord_user_id' => '222222222222222222',
        'action' => 'chat.message', 'successful' => true, 'created_at' => $at, 'updated_at' => $at,
    ]);
    $old = $row(now()->subDays(91));
    $recent = $row(now()->subDays(89));
    \Illuminate\Support\Facades\Cache::forget('pterorelay:audit-prune');

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', ['guilds' => [['id' => '111111111111111111', 'name' => 'Test guild']]])->assertSuccessful();

    expect(DB::table('ext_pterorelay_audit_logs')->where('id', $old)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_audit_logs')->where('id', $recent)->exists())->toBeTrue();
});

test('the heartbeat prunes only resolved diagnostic history older than 90 days', function (): void {
    $insert = function (string $kind, ?\DateTimeInterface $resolvedAt): int {
        $seen = now()->subDays(100);
        return (int) DB::table('ext_pterorelay_diagnostic_events')->insertGetId([
            'agent_id' => $this->agent->id,
            'fingerprint' => hash('sha256', $kind),
            'kind' => $kind,
            'severity' => 'error',
            'server_uuid' => $this->server->uuid,
            'guild_id' => null,
            'message' => $kind,
            'first_seen_at' => $seen,
            'last_seen_at' => $seen,
            'resolved_at' => $resolvedAt,
        ]);
    };
    $oldResolved = $insert('old-resolved', now()->subDays(91));
    $recentResolved = $insert('recent-resolved', now()->subDays(89));
    $oldActive = $insert('old-active', null);
    \Illuminate\Support\Facades\Cache::forget('pterorelay:diagnostic-prune');

    agentCall($this, $this->agent, 'POST', '/pterorelay-agent/heartbeat', [
        'diagnostics' => ['problems' => []],
    ])->assertSuccessful();

    expect(DB::table('ext_pterorelay_diagnostic_events')->where('id', $oldResolved)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_diagnostic_events')->where('id', $recentResolved)->exists())->toBeTrue()
        ->and(DB::table('ext_pterorelay_diagnostic_events')->where('id', $oldActive)->exists())->toBeTrue();
});

test('the agent gets a websocket token that can only read the console', function (): void {
    Support::bind($this->server, $this->guild);

    $data = agentCall($this, $this->agent, 'GET', "/pterorelay-agent/servers/{$this->server->uuid}/websocket")->assertOk()->json();

    expect($data['socket'])->toEndWith("/api/servers/{$this->server->uuid}/ws");
    $claims = json_decode(base64_decode(strtr(explode('.', $data['token'])[1], '-_', '+/')), true);
    expect($claims['permissions'])->toBe(['websocket.connect'])->and($claims['server_uuid'])->toBe($this->server->uuid);
});

test('no websocket token for servers without chat relay', function (): void {
    Support::bind($this->server, $this->guild, ['chat_enabled' => false]);

    agentCall($this, $this->agent, 'GET', "/pterorelay-agent/servers/{$this->server->uuid}/websocket")->assertNotFound();
});

test('config hands the mod download link to the agent', function (): void {
    Support::bind($this->server, $this->guild, ['mods_url' => 'https://modrinth.com/modpack/example']);

    $servers = agentCall($this, $this->agent, 'GET', '/pterorelay-agent/config')->assertOk()->json('servers');

    expect($servers[0]['legacy_mods_url'])->toBe('https://modrinth.com/modpack/example');
});
