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
