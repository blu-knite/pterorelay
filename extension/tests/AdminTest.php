<?php

declare(strict_types=1);

namespace Pterodactyl\Tests\Pest\Integration\PteroRelay\AdminTest;

use Illuminate\Foundation\Testing\DatabaseTransactions;
use Illuminate\Http\Client\Request as ClientRequest;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Pterodactyl\Models\User;
use Pterodactyl\Tests\Integration\IntegrationTestCase;
use Pterodactyl\Tests\Integration\PteroRelay\Support;

uses(IntegrationTestCase::class, DatabaseTransactions::class);

beforeEach(function (): void {
    $this->extensionDirectory = Support::install();
});

afterEach(function (): void {
    Support::uninstall($this->extensionDirectory);
});

test('the admin overview reports current PteroRelay dashboard data', function (): void {
    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->getJson('/api/admin/extensions/pterorelay-discord/overview')
        ->assertOk();

    $response->assertJsonStructure([
        'servers',
        'invite_permissions',
        'relayed_servers',
        'linked_servers',
        'agents',
        'guilds',
    ]);

    expect($response->json())->not->toHaveKey('php');
});

test('diagnostic history is filterable and paginated across agents', function (): void {
    $agent = Support::agent();
    $now = now();
    DB::table('ext_pterorelay_diagnostic_events')->insert([
        'agent_id' => $agent->id,
        'fingerprint' => hash('sha256', 'event-output'),
        'kind' => 'event_output',
        'severity' => 'error',
        'server_uuid' => null,
        'guild_id' => null,
        'message' => 'Invalid event output.',
        'first_seen_at' => $now->copy()->subMinutes(5),
        'last_seen_at' => $now->copy()->subMinute(),
        'resolved_at' => $now,
    ]);

    DB::table('ext_pterorelay_diagnostic_events')->insert([
        'agent_id' => $agent->id,
        'fingerprint' => hash('sha256', 'chat-input'),
        'kind' => 'chat_input',
        'severity' => 'warning',
        'server_uuid' => null,
        'guild_id' => null,
        'message' => 'Chat input is unavailable.',
        'first_seen_at' => $now->copy()->subMinutes(3),
        'last_seen_at' => $now->copy()->subMinutes(2),
        'resolved_at' => null,
    ]);

    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history?per_page=10&status=resolved&severity=error&kind=event_output')
        ->assertOk()
        ->assertJsonPath('total', 1)
        ->assertJsonPath('kinds', ['chat_input', 'event_output'])
        ->assertJsonPath('current_page', 1)
        ->assertJsonPath('data.0.agent.public_id', $agent->public_id)
        ->assertJsonPath('data.0.event.kind', 'event_output')
        ->assertJsonPath('data.0.event.severity', 'error');
});

test('diagnostic history pagination returns stable page metadata and rows', function (): void {
    $agent = Support::agent();
    $now = now();
    $events = [];

    for ($index = 1; $index <= 11; $index++) {
        $seenAt = $now->copy()->subMinutes($index);
        $events[] = [
            'agent_id' => $agent->id,
            'fingerprint' => hash('sha256', 'pagination-'.$index),
            'kind' => 'event_output',
            'severity' => 'error',
            'server_uuid' => null,
            'guild_id' => null,
            'message' => 'Diagnostic event '.$index,
            'first_seen_at' => $seenAt,
            'last_seen_at' => $seenAt,
            'resolved_at' => null,
        ];
    }

    DB::table('ext_pterorelay_diagnostic_events')->insert($events);

    $user = User::factory()->create(['root_admin' => true]);
    $firstPage = $this->actingAs($user)
        ->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history?per_page=10')
        ->assertOk()
        ->assertJsonPath('total', 11)
        ->assertJsonPath('current_page', 1)
        ->assertJsonPath('last_page', 2)
        ->assertJsonPath('per_page', 10);

    expect($firstPage->json('data'))->toHaveCount(10);

    $secondPage = $this->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history?per_page=10&page=2')
        ->assertOk()
        ->assertJsonPath('total', 11)
        ->assertJsonPath('current_page', 2)
        ->assertJsonPath('last_page', 2);

    expect($secondPage->json('data'))->toHaveCount(1)
        ->and($secondPage->json('data.0.event.message'))->toBe('Diagnostic event 11');
});

test('diagnostic history rejects invalid pagination and filter values', function (): void {
    $user = User::factory()->create(['root_admin' => true]);
    $this->actingAs($user);

    foreach ([
        'page=0',
        'per_page=9',
        'per_page=101',
        'status=unknown',
        'severity=critical',
        'kind='.str_repeat('x', 41),
        'search='.str_repeat('x', 101),
    ] as $query) {
        $this->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history?'.$query)
            ->assertUnprocessable();
    }
});

test('diagnostic history can filter an agent without live diagnostics', function (): void {
    $quietAgent = Support::agent();
    $activeAgent = Support::agent();
    $now = now();

    foreach ([$quietAgent, $activeAgent] as $index => $agent) {
        DB::table('ext_pterorelay_diagnostic_events')->insert([
            'agent_id' => $agent->id,
            'fingerprint' => hash('sha256', 'agent-filter-'.$index),
            'kind' => 'event_output',
            'severity' => 'error',
            'server_uuid' => null,
            'guild_id' => null,
            'message' => 'Historical event '.$index,
            'first_seen_at' => $now->copy()->subMinutes($index),
            'last_seen_at' => $now->copy()->subMinutes($index),
            'resolved_at' => null,
        ]);
    }

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history?agent='.$quietAgent->public_id)
        ->assertOk()
        ->assertJsonPath('total', 1)
        ->assertJsonPath('data.0.agent.public_id', $quietAgent->public_id)
        ->assertJsonPath('data.0.event.message', 'Historical event 0');
});

test('diagnostic history uses event id as a deterministic timestamp tie breaker', function (): void {
    $agent = Support::agent();
    $seenAt = now();
    $base = [
        'agent_id' => $agent->id,
        'kind' => 'event_output',
        'severity' => 'error',
        'server_uuid' => null,
        'guild_id' => null,
        'first_seen_at' => $seenAt,
        'last_seen_at' => $seenAt,
        'resolved_at' => null,
    ];

    DB::table('ext_pterorelay_diagnostic_events')->insert([
        $base + ['fingerprint' => hash('sha256', 'tie-first'), 'message' => 'First inserted'],
        $base + ['fingerprint' => hash('sha256', 'tie-second'), 'message' => 'Second inserted'],
    ]);

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history')
        ->assertOk()
        ->assertJsonPath('data.0.event.message', 'Second inserted')
        ->assertJsonPath('data.1.event.message', 'First inserted');
});

test('diagnostic history requires an authenticated root administrator', function (): void {
    $this->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history')
        ->assertUnauthorized();

    $this->actingAs(User::factory()->create(['root_admin' => false]))
        ->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history')
        ->assertForbidden();
});

test('diagnostic history rejects malformed agent identifiers', function (): void {
    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history?agent=not-a-uuid')
        ->assertUnprocessable();
});

test('diagnostic history returns no records for an unknown agent identifier', function (): void {
    $agent = Support::agent();
    $now = now();

    DB::table('ext_pterorelay_diagnostic_events')->insert([
        'agent_id' => $agent->id,
        'fingerprint' => hash('sha256', 'unknown-agent-filter'),
        'kind' => 'event_output',
        'severity' => 'error',
        'server_uuid' => null,
        'guild_id' => null,
        'message' => 'Must not leak into an unrelated agent query.',
        'first_seen_at' => $now,
        'last_seen_at' => $now,
        'resolved_at' => null,
    ]);

    $unknownAgentId = (string) \Illuminate\Support\Str::uuid();

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history?agent='.$unknownAgentId)
        ->assertOk()
        ->assertJsonPath('total', 0)
        ->assertJsonCount(0, 'data');
});

test('diagnostic history agent filter never returns another agents events', function (): void {
    $firstAgent = Support::agent();
    $secondAgent = Support::agent();
    $now = now();

    foreach ([[$firstAgent, 'first-agent-private-event'], [$secondAgent, 'second-agent-private-event']] as [$agent, $message]) {
        DB::table('ext_pterorelay_diagnostic_events')->insert([
            'agent_id' => $agent->id,
            'fingerprint' => hash('sha256', $message),
            'kind' => 'event_output',
            'severity' => 'error',
            'server_uuid' => null,
            'guild_id' => null,
            'message' => $message,
            'first_seen_at' => $now,
            'last_seen_at' => $now,
            'resolved_at' => null,
        ]);
    }

    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->getJson('/api/admin/extensions/pterorelay-discord/diagnostic-history?agent='.$firstAgent->public_id)
        ->assertOk()
        ->assertJsonPath('total', 1)
        ->assertJsonPath('data.0.agent.public_id', $firstAgent->public_id)
        ->assertJsonPath('data.0.event.message', 'first-agent-private-event');

    expect(json_encode($response->json(), JSON_THROW_ON_ERROR))
        ->not->toContain('second-agent-private-event')
        ->not->toContain($secondAgent->public_id);
});

test('every admin API endpoint requires an authenticated root administrator', function (): void {
    $endpoints = [
        ['GET', '/api/admin/extensions/pterorelay-discord/overview'],
        ['GET', '/api/admin/extensions/pterorelay-discord/diagnostic-history'],
        ['POST', '/api/admin/extensions/pterorelay-discord/discord/validate-token'],
        ['PUT', '/api/admin/extensions/pterorelay-discord/guilds/1'],
        ['POST', '/api/admin/extensions/pterorelay-discord/agents'],
        ['POST', '/api/admin/extensions/pterorelay-discord/agents/'.Support::agent()->public_id.'/rotate-secret'],
        ['DELETE', '/api/admin/extensions/pterorelay-discord/agents/'.Support::agent()->public_id],
    ];

    foreach ($endpoints as [$method, $uri]) {
        $this->json($method, $uri)->assertUnauthorized();
    }

    $this->actingAs(User::factory()->create(['root_admin' => false]));
    foreach ($endpoints as [$method, $uri]) {
        $this->json($method, $uri)->assertForbidden();
    }
});


test('Discord token validation rejects malformed tokens without contacting Discord', function (): void {
    Http::fake();

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/discord/validate-token', [
            'token' => 'invalid token with spaces',
        ])
        ->assertUnprocessable();

    Http::assertNothingSent();
});

test('Discord token validation returns application metadata without exposing or storing the token', function (): void {
    $token = 'test.discord.bot-token_123';
    Http::fake([
        'discord.com/api/v10/applications/@me' => Http::response([
            'id' => '123456789012345678',
            'name' => 'PteroRelay Test',
            'flags' => 1 << 19,
            'bot' => ['username' => 'PteroRelayBot'],
        ], 200),
    ]);

    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/discord/validate-token', ['token' => $token])
        ->assertOk()
        ->assertJsonPath('application_id', '123456789012345678')
        ->assertJsonPath('name', 'PteroRelay Test')
        ->assertJsonPath('bot_name', 'PteroRelayBot')
        ->assertJsonPath('message_content', true);

    expect($response->getContent())->not->toContain($token);

    Http::assertSent(fn (ClientRequest $request): bool =>
        $request->url() === 'https://discord.com/api/v10/applications/@me'
        && $request->hasHeader('Authorization', 'Bot '.$token)
    );
});


test('Discord token validation converts rejected credentials into a safe validation error', function (): void {
    Http::fake([
        'discord.com/api/v10/applications/@me' => Http::response(['message' => '401: Unauthorized'], 401),
    ]);

    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/discord/validate-token', ['token' => 'syntactically-valid-token'])
        ->assertUnprocessable();

    expect($response->getContent())
        ->not->toContain('syntactically-valid-token')
        ->not->toContain('401: Unauthorized');
});

test('Discord token validation rejects malformed successful application metadata', function (): void {
    Http::fake([
        'discord.com/api/v10/applications/@me' => Http::response([
            'id' => '',
            'name' => 'PteroRelay Test',
        ], 200),
    ]);

    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/discord/validate-token', ['token' => 'syntactically-valid-token'])
        ->assertStatus(502);

    expect($response->getContent())
        ->not->toContain('syntactically-valid-token')
        ->not->toContain('invite_url');
});

test('Discord token validation tolerates an application without bot metadata', function (): void {
    Http::fake([
        'discord.com/api/v10/applications/@me' => Http::response([
            'id' => '123456789012345678',
            'name' => 'PteroRelay Test',
            'flags' => 0,
        ], 200),
    ]);

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/discord/validate-token', ['token' => 'syntactically-valid-token'])
        ->assertOk()
        ->assertJsonPath('bot_name', '')
        ->assertJsonPath('message_content', false);
});

test('Discord token validation converts connection failures into a safe gateway error', function (): void {
    Http::fake(fn () => throw new \Illuminate\Http\Client\ConnectionException('connection timed out'));

    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/discord/validate-token', ['token' => 'syntactically-valid-token'])
        ->assertStatus(502);

    expect($response->getContent())
        ->not->toContain('syntactically-valid-token')
        ->not->toContain('connection timed out');
});

test('guild updates reject malformed channel identifiers and incomplete payloads', function (): void {
    $agent = Support::agent();
    $guildId = Support::guild($agent);

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->putJson('/api/admin/extensions/pterorelay-discord/guilds/'.$guildId, [
            'integration_channel_id' => 'not-a-discord-id',
            'notification_channel_id' => null,
        ])
        ->assertUnprocessable();

    $this->putJson('/api/admin/extensions/pterorelay-discord/guilds/'.$guildId, [
        'integration_channel_id' => null,
    ])->assertUnprocessable();

    expect(DB::table('ext_pterorelay_guilds')->where('id', $guildId)->value('integration_channel_id'))
        ->toBeNull();
});

test('Discord token validation hides upstream service failures', function (): void {
    Http::fake([
        'discord.com/api/v10/applications/@me' => Http::response(['message' => 'upstream internal detail'], 503),
    ]);

    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/discord/validate-token', ['token' => 'syntactically-valid-token'])
        ->assertStatus(502);

    expect($response->getContent())
        ->not->toContain('syntactically-valid-token')
        ->not->toContain('upstream internal detail');
});

test('guild updates reject channels belonging to a different Discord server', function (): void {
    $agent = Support::agent();
    $guildId = Support::guild($agent, '111111111111111111');
    $otherGuildId = Support::guild(Support::agent(), '222222222222222222');

    DB::table('ext_pterorelay_discord_channels')->insert([
        'guild_id' => $otherGuildId,
        'discord_id' => '333333333333333333',
        'name' => 'Foreign channel',
        'position' => 0,
        'can_send' => true,
        'can_webhook' => false,
        'created_at' => now(),
        'updated_at' => now(),
    ]);

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->putJson('/api/admin/extensions/pterorelay-discord/guilds/'.$guildId, [
            'integration_channel_id' => '333333333333333333',
            'notification_channel_id' => null,
        ])
        ->assertUnprocessable();

    expect(DB::table('ext_pterorelay_guilds')->where('id', $guildId)->value('integration_channel_id'))
        ->toBeNull();
});

test('agent secrets are encrypted at rest and rotation replaces the previous secret', function (): void {
    $user = User::factory()->create(['root_admin' => true]);

    $created = $this->actingAs($user)
        ->postJson('/api/admin/extensions/pterorelay-discord/agents', ['name' => 'Managed agent'])
        ->assertCreated()
        ->assertJsonStructure(['agent_id', 'secret']);

    $agentId = $created->json('agent_id');
    $initialSecret = $created->json('secret');
    $storedSecret = DB::table('ext_pterorelay_agents')->where('public_id', $agentId)->value('secret');

    expect($storedSecret)->not->toBe($initialSecret)
        ->and(\PteroRelay\Models\Agent::query()->where('public_id', $agentId)->firstOrFail()->secret)->toBe($initialSecret);

    $rotated = $this->postJson('/api/admin/extensions/pterorelay-discord/agents/'.$agentId.'/rotate-secret')
        ->assertOk()
        ->assertJsonPath('agent_id', $agentId);

    $newSecret = $rotated->json('secret');
    $newStoredSecret = DB::table('ext_pterorelay_agents')->where('public_id', $agentId)->value('secret');

    expect($newSecret)->not->toBe($initialSecret)
        ->and($newStoredSecret)->not->toBe($newSecret)
        ->and(\PteroRelay\Models\Agent::query()->where('public_id', $agentId)->firstOrFail()->secret)->toBe($newSecret);
});

test('agent creation rejects missing and invalid names without creating records', function (): void {
    $before = DB::table('ext_pterorelay_agents')->count();
    $user = User::factory()->create(['root_admin' => true]);

    foreach ([[], ['name' => null], ['name' => ''], ['name' => '   '], ['name' => str_repeat('a', 81)], ['name' => ['invalid']]] as $payload) {
        $this->actingAs($user)
            ->postJson('/api/admin/extensions/pterorelay-discord/agents', $payload)
            ->assertUnprocessable();
    }

    expect(DB::table('ext_pterorelay_agents')->count())->toBe($before);
});

test('agent creation trims surrounding whitespace from valid names', function (): void {
    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/agents', ['name' => '  Managed agent  '])
        ->assertCreated();

    expect(DB::table('ext_pterorelay_agents')->where('public_id', $response->json('agent_id'))->value('name'))
        ->toBe('Managed agent');
});

test('secret rotation returns not found for an unknown agent', function (): void {
    $unknownId = (string) \Illuminate\Support\Str::uuid();

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/agents/'.$unknownId.'/rotate-secret')
        ->assertNotFound();
});

test('agent deletion returns not found for an unknown agent', function (): void {
    $unknownId = (string) \Illuminate\Support\Str::uuid();

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->deleteJson('/api/admin/extensions/pterorelay-discord/agents/'.$unknownId)
        ->assertNotFound();
});

test('agent deletion cascades its diagnostic history', function (): void {
    $agent = Support::agent();
    DB::table('ext_pterorelay_diagnostic_events')->insert([
        'agent_id' => $agent->id,
        'fingerprint' => hash('sha256', 'agent-delete-cascade'),
        'kind' => 'event_output',
        'severity' => 'error',
        'server_uuid' => null,
        'guild_id' => null,
        'message' => 'This history belongs to the deleted agent.',
        'first_seen_at' => now(),
        'last_seen_at' => now(),
        'resolved_at' => null,
    ]);

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->deleteJson('/api/admin/extensions/pterorelay-discord/agents/'.$agent->public_id)
        ->assertNoContent();

    expect(DB::table('ext_pterorelay_agents')->where('id', $agent->id)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_diagnostic_events')->where('agent_id', $agent->id)->exists())->toBeFalse();
});

test('agent creation returns a one-time 256-bit hexadecimal secret', function (): void {
    $response = $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->postJson('/api/admin/extensions/pterorelay-discord/agents', ['name' => 'Secret format test'])
        ->assertCreated();

    $secret = $response->json('secret');

    expect($secret)->toMatch('/^[a-f0-9]{64}$/')
        ->and($response->json())->not->toHaveKey('encrypted_secret');
});

test('guild updates do not partially persist when one channel is invalid', function (): void {
    $agent = Support::agent();
    $guildId = Support::guild($agent, '777777777777777777');
    DB::table('ext_pterorelay_guilds')->where('id', $guildId)->update([
        'integration_channel_id' => '888888888888888888',
        'notification_channel_id' => '999999999999999999',
    ]);
    DB::table('ext_pterorelay_discord_channels')->insert([
        'guild_id' => $guildId,
        'discord_id' => '111111111111111112',
        'name' => 'Valid integration channel',
        'position' => 0,
        'can_send' => true,
        'can_webhook' => false,
        'created_at' => now(),
        'updated_at' => now(),
    ]);

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->putJson('/api/admin/extensions/pterorelay-discord/guilds/'.$guildId, [
            'integration_channel_id' => '111111111111111112',
            'notification_channel_id' => '111111111111111113',
        ])
        ->assertUnprocessable();

    $guild = DB::table('ext_pterorelay_guilds')->where('id', $guildId)->first();
    expect($guild->integration_channel_id)->toBe('888888888888888888')
        ->and($guild->notification_channel_id)->toBe('999999999999999999');
});

test('guild updates return not found for an unknown guild', function (): void {
    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->putJson('/api/admin/extensions/pterorelay-discord/guilds/99999999', [
            'integration_channel_id' => null,
            'notification_channel_id' => null,
        ])
        ->assertNotFound();
});

test('guild updates persist channels belonging to the selected Discord server', function (): void {
    $agent = Support::agent();
    $guildId = Support::guild($agent, '444444444444444444');
    $channels = [
        [
            'guild_id' => $guildId,
            'discord_id' => '555555555555555555',
            'name' => 'Integration',
            'position' => 0,
            'can_send' => true,
            'can_webhook' => false,
            'created_at' => now(),
            'updated_at' => now(),
        ],
        [
            'guild_id' => $guildId,
            'discord_id' => '666666666666666666',
            'name' => 'Notifications',
            'position' => 1,
            'can_send' => true,
            'can_webhook' => false,
            'created_at' => now(),
            'updated_at' => now(),
        ],
    ];
    DB::table('ext_pterorelay_discord_channels')->insert($channels);

    $this->actingAs(User::factory()->create(['root_admin' => true]))
        ->putJson('/api/admin/extensions/pterorelay-discord/guilds/'.$guildId, [
            'integration_channel_id' => '555555555555555555',
            'notification_channel_id' => '666666666666666666',
        ])
        ->assertNoContent();

    $updatedGuild = DB::table('ext_pterorelay_guilds')->where('id', $guildId)->first();

    expect($updatedGuild->integration_channel_id)->toBe('555555555555555555')
        ->and($updatedGuild->notification_channel_id)->toBe('666666666666666666');
});
