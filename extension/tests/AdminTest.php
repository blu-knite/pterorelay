<?php

declare(strict_types=1);

namespace Pterodactyl\Tests\Pest\Integration\PteroRelay\AdminTest;

use Illuminate\Foundation\Testing\DatabaseTransactions;
use Illuminate\Support\Facades\DB;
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
