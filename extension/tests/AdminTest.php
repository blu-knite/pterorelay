<?php

declare(strict_types=1);

namespace Pterodactyl\\Tests\\Pest\\Integration\\PteroRelay\\AdminTest;

use Illuminate\\Foundation\\Testing\\DatabaseTransactions;
use Pterodactyl\\Models\\User;
use Pterodactyl\\Tests\\Integration\\IntegrationTestCase;
use Pterodactyl\\Tests\\Integration\\PteroRelay\\Support;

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
