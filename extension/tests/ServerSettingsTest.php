<?php

declare(strict_types=1);

namespace Pterodactyl\Tests\Pest\Integration\PteroRelay\ServerSettingsTest;

use Illuminate\Foundation\Testing\DatabaseTransactions;
use Illuminate\Support\Facades\DB;
use Pterodactyl\Models\User;
use Pterodactyl\Tests\Integration\IntegrationTestCase;
use Pterodactyl\Tests\Integration\PteroRelay\Support;

uses(IntegrationTestCase::class, DatabaseTransactions::class);

beforeEach(function (): void {
    $this->extensionDirectory = Support::install();
    $this->agent = Support::agent();
    $this->guild = Support::guild($this->agent);
});

afterEach(function (): void {
    Support::uninstall($this->extensionDirectory);
});

function settingsUrl(object $server, string $path = ''): string
{
    return "/api/client/servers/{$server->uuid}/extensions/pterorelay-discord/settings{$path}";
}

function linkCode(int $guildId, string $code = 'ABCDE23456', ?\DateTimeInterface $expires = null): void
{
    DB::table('ext_pterorelay_link_codes')->insert([
        'guild_id' => $guildId, 'code' => $code, 'discord_user_id' => '222222222222222222',
        'expires_at' => $expires ?? now()->addMinutes(15), 'created_at' => now(), 'updated_at' => now(),
    ]);
}

function roles(array $overrides = []): array
{
    return ['roles' => [['role_id' => '333333333333333333', 'view' => true, 'power' => false, 'console' => false, 'configure' => false, ...$overrides]]];
}

test('the server owner links their Discord with a link code, once', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    linkCode($this->guild);

    $this->actingAs($owner)->postJson(settingsUrl($server), ['code' => 'abcde-23456'])->assertCreated();
    $this->actingAs($owner)->postJson(settingsUrl($server), ['code' => 'ABCDE-23456'])->assertUnprocessable();

    expect(DB::table('ext_pterorelay_server_guild')->where('server_id', $server->id)->where('guild_id', $this->guild)->exists())->toBeTrue();
});

test('expired link codes are refused', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    linkCode($this->guild, 'ABCDE23456', now()->subMinute());

    $this->actingAs($owner)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertUnprocessable();
});

test('only panel administrators link a Discord server without a code', function (): void {
    [$owner, $server] = $this->generateTestAccount();

    $this->actingAs($owner)->postJson(settingsUrl($server), ['guild_id' => $this->guild])->assertForbidden();
    $this->actingAs(User::factory()->create(['root_admin' => true]))->postJson(settingsUrl($server), ['guild_id' => $this->guild])->assertCreated();
});

test('subusers without the configure permission cannot link or change anything', function (): void {
    [$user, $server] = $this->generateTestAccount(['websocket.connect']);
    linkCode($this->guild);
    $binding = Support::bind($server, $this->guild);

    $this->actingAs($user)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertForbidden();
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertForbidden();
});

test('the removed Discord role-permission endpoint is unavailable', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild);

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/roles"), ['roles' => []])->assertNotFound();
});

test('the owner sees only the Discord servers linked to their server', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    Support::bind($server, $this->guild);
    Support::guild(Support::agent(), '999999999999999999');

    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();

    expect($response->json('guilds'))->toBeEmpty()
        ->and(count($response->json('bindings')))->toBe(1);
});

test('the owner gets an invite link for every deployed bot', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $agent = Support::agent(['bot' => json_encode(['id' => '444444444444444444', 'name' => 'Game Bot', 'application_id' => '555555555555555555'], JSON_THROW_ON_ERROR)]);
    Support::agent(['bot' => json_encode(['id' => '666666666666666666', 'name' => 'No App'], JSON_THROW_ON_ERROR)]);

    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();

    // The agent from beforeEach has no bot and the second one no application id, so only one invite.
    expect($response->json('invites'))->toBe([[
        'name' => 'Game Bot',
        'url' => 'https://discord.com/oauth2/authorize?client_id=555555555555555555&scope=bot%20applications.commands&permissions=536955968',
    ]])
        ->and($response->getContent())->not->toContain($agent->secret)
        ->and($response->getContent())->not->toContain($agent->public_id);
});

function channel(int $guildId, string $discordId, string $name = 'channel'): void
{
    DB::table('ext_pterorelay_discord_channels')->insert([
        'guild_id' => $guildId, 'discord_id' => $discordId, 'name' => $name, 'can_send' => true,
        'created_at' => now(), 'updated_at' => now(),
    ]);
}

function integration(array $overrides = []): array
{
    return [
        'game_adapter' => 'minecraft-java', 'chat_enabled' => true,
        'event_colors' => null, 'disabled_features' => [], 'adapter_config' => null, ...$overrides,
    ];
}

test('canonical event output is accepted and persisted without flattening embed or sender settings', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);
    $output = [
        'format' => 'embed',
        'message' => ['content' => 'Accompanying text'],
        'embed' => [
            'color' => '#5865F2',
            'author' => ['name' => 'TargetCS', 'url' => 'https://example.com/{player}', 'icon_url' => 'https://example.com/icon.png'],
            'title' => '{player} joined',
            'description' => 'Welcome {player} to {server}',
            'fields' => [['name' => 'Player', 'value' => '{player}', 'inline' => true]],
            'thumbnail' => 'https://example.com/thumb.png',
            'image' => 'https://example.com/banner.png',
            'footer' => ['text' => 'TargetCS Gaming', 'icon_url' => 'https://example.com/footer.png'],
            'timestamp' => true,
        ],
        'sender' => ['mode' => 'webhook', 'name' => 'TargetCS Relay', 'avatar_url' => 'https://example.com/avatar.png'],
    ];

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration([
        'chat_enabled' => false,
        'adapter_config' => ['events' => ['join' => ['output' => $output]]],
    ]))->assertNoContent();

    $stored = json_decode(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->value('adapter_config'), true);
    $storedOutput = $stored['events']['join']['output'];
    $sortObjectKeys = function (array &$value) use (&$sortObjectKeys): void {
        foreach ($value as &$item) {
            if (is_array($item)) {
                $sortObjectKeys($item);
            }
        }
        unset($item);

        if (!array_is_list($value)) {
            ksort($value);
        }
    };
    $sortObjectKeys($storedOutput);
    $sortObjectKeys($output);

    expect($storedOutput)->toBe($output);
});

test('canonical event output rejects non-https embed image URLs', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration([
        'chat_enabled' => false,
        'adapter_config' => ['events' => ['join' => ['output' => [
            'format' => 'embed',
            'embed' => ['image' => 'http://example.com/banner.png'],
            'sender' => ['mode' => 'bot'],
        ]]]],
    ]))->assertUnprocessable();
});

test('canonical chat and custom trigger outputs are accepted and persisted', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);
    $chatOutput = [
        'format' => 'embed',
        'message' => ['content' => '{player}: {message}'],
        'embed' => [
            'color' => '#5865F2',
            'description' => '{player}: {message}',
            'image' => 'https://example.com/chat.png',
        ],
        'sender' => ['mode' => 'webhook', 'name' => '{player}'],
    ];
    $triggerOutput = [
        'format' => 'plain',
        'message' => ['content' => '[{server}] {player}: {reason}'],
        'sender' => ['mode' => 'bot'],
    ];

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration([
        'chat_enabled' => false,
        'adapter_config' => [
            'events' => ['chat' => ['output' => $chatOutput]],
            'in' => ['custom_triggers' => [[
                'id' => 'moderation-kick',
                'name' => 'kick',
                'enabled' => true,
                'pattern' => '^KICK (?P<player>.+?) (?P<reason>.+)$',
                'message' => '{line}',
                'format' => 'plain',
                'destination' => 'notification',
                'output' => $triggerOutput,
            ]]],
        ],
    ]))->assertNoContent();

    $stored = json_decode(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->value('adapter_config'), true);
    expect($stored['events']['chat']['output']['embed']['image'])->toBe('https://example.com/chat.png')
        ->and($stored['in']['custom_triggers'][0]['output']['message']['content'])->toBe('[{server}] {player}: {reason}');
});

test('canonical custom trigger output rejects non-https image URLs', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration([
        'chat_enabled' => false,
        'adapter_config' => ['in' => ['custom_triggers' => [[
            'id' => 'moderation-kick',
            'name' => 'kick',
            'enabled' => true,
            'pattern' => '^KICK (?P<player>.+)$',
            'output' => [
                'format' => 'embed',
                'embed' => ['image' => 'http://example.com/banner.png'],
                'sender' => ['mode' => 'bot'],
            ],
        ]]]],
    ]))->assertUnprocessable();
});

test('custom trigger removal overrides can be persisted without a pattern', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration([
        'chat_enabled' => false,
        'adapter_config' => ['in' => ['custom_triggers' => [[
            'id' => 'preset-trigger',
            'remove' => true,
        ]]]],
    ]))->assertNoContent();

    $stored = json_decode(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->value('adapter_config'), true);
    expect($stored['in']['custom_triggers'])->toBe([['id' => 'preset-trigger', 'remove' => true]]);
});

test('the owner sees whether the bot of a linked Discord server is online', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    Support::bind($server, $this->guild);

    $this->agent->forceFill(['last_seen_at' => now()->subSeconds(10)])->save();
    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();
    expect($response->json('bindings.0.agent_online'))->toBeTrue()
        ->and($response->json('bindings.0.agent_last_seen_at'))->toBeString()
        ->and($response->json('bindings.0.guild_left_at'))->toBeNull()
        ->and($response->getContent())->not->toContain($this->agent->public_id);

    $this->agent->forceFill(['last_seen_at' => now()->subMinutes(10)])->save();
    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();
    expect($response->json('bindings.0.agent_online'))->toBeFalse()
        ->and($response->json('bindings.0.agent_last_seen_at'))->toBeString();

    $this->agent->forceFill(['last_seen_at' => null])->save();
    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();
    expect($response->json('bindings.0.agent_online'))->toBeFalse()
        ->and($response->json('bindings.0.agent_last_seen_at'))->toBeNull();
});

test('the owner sees when the bot is no longer in a linked Discord server', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    Support::bind($server, $this->guild);
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['left_at' => '2026-01-02 03:04:05']);

    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();

    expect($response->json('bindings.0.guild_left_at'))->toBe(\Carbon\CarbonImmutable::parse('2026-01-02 03:04:05')->toAtomString());
});

test('the owner unlinks a Discord server', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild);

    $this->actingAs($owner)->deleteJson(settingsUrl($server, "/{$binding}"))->assertNoContent();

    expect(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->exists())->toBeTrue();
});

test('subusers without the configure permission cannot unlink', function (): void {
    [$user, $server] = $this->generateTestAccount(['websocket.connect']);
    $binding = Support::bind($server, $this->guild);

    $this->actingAs($user)->deleteJson(settingsUrl($server, "/{$binding}"))->assertForbidden();

    expect(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeTrue();
});

test('a binding of another server cannot be unlinked through this one', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    $binding = Support::bind($other, $this->guild);

    $this->actingAs($owner)->deleteJson(settingsUrl($server, "/{$binding}"))->assertNotFound();

    expect(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeTrue();
});

test('deleting a server removes its links', function (): void {
    [, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild);
    new \Pterodactyl\Tests\Support\Fakes\FakeDaemonServer();

    $this->app->make(\Pterodactyl\Contracts\Servers\DeletesServers::class)->withForce()->delete($server);

    expect(DB::table('servers')->where('id', $server->id)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->exists())->toBeTrue();
});

test('changing the game needs the console permission', function (): void {
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
        ['id' => 'terraria', 'defaults' => ['out' => ['template' => 'say {line}']]],
    ])])->save();
    [$user, $server] = $this->generateTestAccount(['ext.pterorelay-discord.configure', 'websocket.connect']);
    $binding = Support::bind($server, $this->guild);

    // Saving without changing the game or the command is fine.
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertNoContent();
    // Another game brings another broadcast command (and other stripped characters).
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration(['game_adapter' => 'terraria']))->assertForbidden();

    [$console, $other] = $this->generateTestAccount(['ext.pterorelay-discord.configure', 'websocket.connect', 'control.console']);
    $otherBinding = Support::bind($other, $this->guild);
    $this->actingAs($console)->putJson(settingsUrl($other, "/{$otherBinding}/integration"), integration(['game_adapter' => 'terraria']))->assertNoContent();
});

test('turning the relay on or changing its patterns needs console read access', function (): void {
    [$user, $server] = $this->generateTestAccount(['ext.pterorelay-discord.configure']);
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertForbidden();
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration(['chat_enabled' => false]))->assertNoContent();
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration([
        'chat_enabled' => false, 'adapter_config' => ['in' => ['patterns' => ['broadcast' => '{message}']]],
    ]))->assertForbidden();

    [$reader, $other] = $this->generateTestAccount(['ext.pterorelay-discord.configure', 'websocket.connect']);
    $otherBinding = Support::bind($other, $this->guild, ['chat_enabled' => false]);
    $this->actingAs($reader)->putJson(settingsUrl($other, "/{$otherBinding}/integration"), integration())->assertNoContent();
});

test('linking turns the relay on with the game suggested by the egg', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'match' => ['eggs' => [$server->egg->name]], 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
    ])])->save();
    linkCode($this->guild);

    $id = $this->actingAs($owner)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertCreated()->json('id');

    $binding = DB::table('ext_pterorelay_server_guild')->where('id', $id)->first();
    expect($binding->game_adapter)->toBe('minecraft-java')->and((bool) $binding->chat_enabled)->toBeTrue();
});

test('linking leaves the relay off for users who may not read or command the console', function (): void {
    [$user, $server] = $this->generateTestAccount(['ext.pterorelay-discord.configure']);
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'match' => ['eggs' => [$server->egg->name]], 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
    ])])->save();
    linkCode($this->guild);

    $id = $this->actingAs($user)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertCreated()->json('id');

    $binding = DB::table('ext_pterorelay_server_guild')->where('id', $id)->first();
    expect($binding->game_adapter)->toBeNull()->and((bool) $binding->chat_enabled)->toBeFalse();
});

test('two servers cannot both relay into the integration channel', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    channel($this->guild, '444444444444444444', 'integration');
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['integration_channel_id' => '444444444444444444']);
    Support::bind($other, $this->guild);
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertUnprocessable();
    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration(['chat_enabled' => false]))->assertNoContent();
});

test('linking leaves the relay off when another server relays into the integration channel', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'match' => ['eggs' => [$server->egg->name]], 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
    ])])->save();
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['integration_channel_id' => '444444444444444444']);
    Support::bind($other, $this->guild);
    linkCode($this->guild);

    $id = $this->actingAs($owner)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertCreated()->json('id');

    expect((bool) DB::table('ext_pterorelay_server_guild')->where('id', $id)->value('chat_enabled'))->toBeFalse();
});

test('the owner sees which chat channels other servers use, without their names', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    [, $third] = $this->generateTestAccount();
    [, $quiet] = $this->generateTestAccount();
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['integration_channel_id' => '444444444444444444']);
    Support::bind($server, $this->guild, ['chat_channel_id' => '666666666666666666']);
    Support::bind($other, $this->guild, ['chat_channel_id' => '555555555555555555']);
    Support::bind($third, $this->guild);
    Support::bind($quiet, $this->guild, ['chat_channel_id' => '777777777777777777', 'chat_enabled' => false]);

    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();

    expect($response->json('bindings.0.used_channels'))->toEqualCanonicalizing(['555555555555555555', '444444444444444444'])
        ->and($response->getContent())->not->toContain($other->name)
        ->and($response->getContent())->not->toContain($third->name);
});

,
                'message' => '{line}',
                'format' => 'plain',
                'destination' => 'notification',
                'output' => $triggerOutput,
            ]]],
        ],
    ]))->assertNoContent();

    $stored = json_decode(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->value('adapter_config'), true);
    expect($stored['events']['chat']['output']['embed']['image'])->toBe('https://example.com/chat.png')
        ->and($stored['in']['custom_triggers'][0]['output']['message']['content'])->toBe('[{server}] {player}: {reason}');
});

test('canonical custom trigger output rejects non-https image URLs', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration([
        'chat_enabled' => false,
        'adapter_config' => ['in' => ['custom_triggers' => [[
            'id' => 'moderation-kick',
            'name' => 'kick',
            'enabled' => true,
            'pattern' => '^KICK (?P<player>.+)
test('the owner sees whether the bot of a linked Discord server is online', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    Support::bind($server, $this->guild);

    $this->agent->forceFill(['last_seen_at' => now()->subSeconds(10)])->save();
    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();
    expect($response->json('bindings.0.agent_online'))->toBeTrue()
        ->and($response->json('bindings.0.agent_last_seen_at'))->toBeString()
        ->and($response->json('bindings.0.guild_left_at'))->toBeNull()
        ->and($response->getContent())->not->toContain($this->agent->public_id);

    $this->agent->forceFill(['last_seen_at' => now()->subMinutes(10)])->save();
    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();
    expect($response->json('bindings.0.agent_online'))->toBeFalse()
        ->and($response->json('bindings.0.agent_last_seen_at'))->toBeString();

    $this->agent->forceFill(['last_seen_at' => null])->save();
    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();
    expect($response->json('bindings.0.agent_online'))->toBeFalse()
        ->and($response->json('bindings.0.agent_last_seen_at'))->toBeNull();
});

test('the owner sees when the bot is no longer in a linked Discord server', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    Support::bind($server, $this->guild);
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['left_at' => '2026-01-02 03:04:05']);

    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();

    expect($response->json('bindings.0.guild_left_at'))->toBe(\Carbon\CarbonImmutable::parse('2026-01-02 03:04:05')->toAtomString());
});

test('the owner unlinks a Discord server', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild);

    $this->actingAs($owner)->deleteJson(settingsUrl($server, "/{$binding}"))->assertNoContent();

    expect(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->exists())->toBeTrue();
});

test('subusers without the configure permission cannot unlink', function (): void {
    [$user, $server] = $this->generateTestAccount(['websocket.connect']);
    $binding = Support::bind($server, $this->guild);

    $this->actingAs($user)->deleteJson(settingsUrl($server, "/{$binding}"))->assertForbidden();

    expect(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeTrue();
});

test('a binding of another server cannot be unlinked through this one', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    $binding = Support::bind($other, $this->guild);

    $this->actingAs($owner)->deleteJson(settingsUrl($server, "/{$binding}"))->assertNotFound();

    expect(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeTrue();
});

test('deleting a server removes its links', function (): void {
    [, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild);
    new \Pterodactyl\Tests\Support\Fakes\FakeDaemonServer();

    $this->app->make(\Pterodactyl\Contracts\Servers\DeletesServers::class)->withForce()->delete($server);

    expect(DB::table('servers')->where('id', $server->id)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->exists())->toBeTrue();
});

test('changing the game needs the console permission', function (): void {
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
        ['id' => 'terraria', 'defaults' => ['out' => ['template' => 'say {line}']]],
    ])])->save();
    [$user, $server] = $this->generateTestAccount(['ext.pterorelay-discord.configure', 'websocket.connect']);
    $binding = Support::bind($server, $this->guild);

    // Saving without changing the game or the command is fine.
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertNoContent();
    // Another game brings another broadcast command (and other stripped characters).
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration(['game_adapter' => 'terraria']))->assertForbidden();

    [$console, $other] = $this->generateTestAccount(['ext.pterorelay-discord.configure', 'websocket.connect', 'control.console']);
    $otherBinding = Support::bind($other, $this->guild);
    $this->actingAs($console)->putJson(settingsUrl($other, "/{$otherBinding}/integration"), integration(['game_adapter' => 'terraria']))->assertNoContent();
});

test('turning the relay on or changing its patterns needs console read access', function (): void {
    [$user, $server] = $this->generateTestAccount(['ext.pterorelay-discord.configure']);
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertForbidden();
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration(['chat_enabled' => false]))->assertNoContent();
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration([
        'chat_enabled' => false, 'adapter_config' => ['in' => ['patterns' => ['broadcast' => '{message}']]],
    ]))->assertForbidden();

    [$reader, $other] = $this->generateTestAccount(['ext.pterorelay-discord.configure', 'websocket.connect']);
    $otherBinding = Support::bind($other, $this->guild, ['chat_enabled' => false]);
    $this->actingAs($reader)->putJson(settingsUrl($other, "/{$otherBinding}/integration"), integration())->assertNoContent();
});

test('linking turns the relay on with the game suggested by the egg', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'match' => ['eggs' => [$server->egg->name]], 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
    ])])->save();
    linkCode($this->guild);

    $id = $this->actingAs($owner)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertCreated()->json('id');

    $binding = DB::table('ext_pterorelay_server_guild')->where('id', $id)->first();
    expect($binding->game_adapter)->toBe('minecraft-java')->and((bool) $binding->chat_enabled)->toBeTrue();
});

test('linking leaves the relay off for users who may not read or command the console', function (): void {
    [$user, $server] = $this->generateTestAccount(['ext.pterorelay-discord.configure']);
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'match' => ['eggs' => [$server->egg->name]], 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
    ])])->save();
    linkCode($this->guild);

    $id = $this->actingAs($user)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertCreated()->json('id');

    $binding = DB::table('ext_pterorelay_server_guild')->where('id', $id)->first();
    expect($binding->game_adapter)->toBeNull()->and((bool) $binding->chat_enabled)->toBeFalse();
});

test('two servers cannot both relay into the integration channel', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    channel($this->guild, '444444444444444444', 'integration');
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['integration_channel_id' => '444444444444444444']);
    Support::bind($other, $this->guild);
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertUnprocessable();
    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration(['chat_enabled' => false]))->assertNoContent();
});

test('linking leaves the relay off when another server relays into the integration channel', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'match' => ['eggs' => [$server->egg->name]], 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
    ])])->save();
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['integration_channel_id' => '444444444444444444']);
    Support::bind($other, $this->guild);
    linkCode($this->guild);

    $id = $this->actingAs($owner)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertCreated()->json('id');

    expect((bool) DB::table('ext_pterorelay_server_guild')->where('id', $id)->value('chat_enabled'))->toBeFalse();
});

test('the owner sees which chat channels other servers use, without their names', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    [, $third] = $this->generateTestAccount();
    [, $quiet] = $this->generateTestAccount();
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['integration_channel_id' => '444444444444444444']);
    Support::bind($server, $this->guild, ['chat_channel_id' => '666666666666666666']);
    Support::bind($other, $this->guild, ['chat_channel_id' => '555555555555555555']);
    Support::bind($third, $this->guild);
    Support::bind($quiet, $this->guild, ['chat_channel_id' => '777777777777777777', 'chat_enabled' => false]);

    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();

    expect($response->json('bindings.0.used_channels'))->toEqualCanonicalizing(['555555555555555555', '444444444444444444'])
        ->and($response->getContent())->not->toContain($other->name)
        ->and($response->getContent())->not->toContain($third->name);
});

,
            'output' => [
                'format' => 'embed',
                'embed' => ['image' => 'http://example.com/banner.png'],
                'sender' => ['mode' => 'bot'],
            ],
        ]]]],
    ]))->assertUnprocessable();
});

test('the owner sees whether the bot of a linked Discord server is online', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    Support::bind($server, $this->guild);

    $this->agent->forceFill(['last_seen_at' => now()->subSeconds(10)])->save();
    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();
    expect($response->json('bindings.0.agent_online'))->toBeTrue()
        ->and($response->json('bindings.0.agent_last_seen_at'))->toBeString()
        ->and($response->json('bindings.0.guild_left_at'))->toBeNull()
        ->and($response->getContent())->not->toContain($this->agent->public_id);

    $this->agent->forceFill(['last_seen_at' => now()->subMinutes(10)])->save();
    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();
    expect($response->json('bindings.0.agent_online'))->toBeFalse()
        ->and($response->json('bindings.0.agent_last_seen_at'))->toBeString();

    $this->agent->forceFill(['last_seen_at' => null])->save();
    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();
    expect($response->json('bindings.0.agent_online'))->toBeFalse()
        ->and($response->json('bindings.0.agent_last_seen_at'))->toBeNull();
});

test('the owner sees when the bot is no longer in a linked Discord server', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    Support::bind($server, $this->guild);
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['left_at' => '2026-01-02 03:04:05']);

    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();

    expect($response->json('bindings.0.guild_left_at'))->toBe(\Carbon\CarbonImmutable::parse('2026-01-02 03:04:05')->toAtomString());
});

test('the owner unlinks a Discord server', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild);

    $this->actingAs($owner)->deleteJson(settingsUrl($server, "/{$binding}"))->assertNoContent();

    expect(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->exists())->toBeTrue();
});

test('subusers without the configure permission cannot unlink', function (): void {
    [$user, $server] = $this->generateTestAccount(['websocket.connect']);
    $binding = Support::bind($server, $this->guild);

    $this->actingAs($user)->deleteJson(settingsUrl($server, "/{$binding}"))->assertForbidden();

    expect(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeTrue();
});

test('a binding of another server cannot be unlinked through this one', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    $binding = Support::bind($other, $this->guild);

    $this->actingAs($owner)->deleteJson(settingsUrl($server, "/{$binding}"))->assertNotFound();

    expect(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeTrue();
});

test('deleting a server removes its links', function (): void {
    [, $server] = $this->generateTestAccount();
    $binding = Support::bind($server, $this->guild);
    new \Pterodactyl\Tests\Support\Fakes\FakeDaemonServer();

    $this->app->make(\Pterodactyl\Contracts\Servers\DeletesServers::class)->withForce()->delete($server);

    expect(DB::table('servers')->where('id', $server->id)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_server_guild')->where('id', $binding)->exists())->toBeFalse()
        ->and(DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->exists())->toBeTrue();
});

test('changing the game needs the console permission', function (): void {
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
        ['id' => 'terraria', 'defaults' => ['out' => ['template' => 'say {line}']]],
    ])])->save();
    [$user, $server] = $this->generateTestAccount(['ext.pterorelay-discord.configure', 'websocket.connect']);
    $binding = Support::bind($server, $this->guild);

    // Saving without changing the game or the command is fine.
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertNoContent();
    // Another game brings another broadcast command (and other stripped characters).
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration(['game_adapter' => 'terraria']))->assertForbidden();

    [$console, $other] = $this->generateTestAccount(['ext.pterorelay-discord.configure', 'websocket.connect', 'control.console']);
    $otherBinding = Support::bind($other, $this->guild);
    $this->actingAs($console)->putJson(settingsUrl($other, "/{$otherBinding}/integration"), integration(['game_adapter' => 'terraria']))->assertNoContent();
});

test('turning the relay on or changing its patterns needs console read access', function (): void {
    [$user, $server] = $this->generateTestAccount(['ext.pterorelay-discord.configure']);
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertForbidden();
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration(['chat_enabled' => false]))->assertNoContent();
    $this->actingAs($user)->putJson(settingsUrl($server, "/{$binding}/integration"), integration([
        'chat_enabled' => false, 'adapter_config' => ['in' => ['patterns' => ['broadcast' => '{message}']]],
    ]))->assertForbidden();

    [$reader, $other] = $this->generateTestAccount(['ext.pterorelay-discord.configure', 'websocket.connect']);
    $otherBinding = Support::bind($other, $this->guild, ['chat_enabled' => false]);
    $this->actingAs($reader)->putJson(settingsUrl($other, "/{$otherBinding}/integration"), integration())->assertNoContent();
});

test('linking turns the relay on with the game suggested by the egg', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'match' => ['eggs' => [$server->egg->name]], 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
    ])])->save();
    linkCode($this->guild);

    $id = $this->actingAs($owner)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertCreated()->json('id');

    $binding = DB::table('ext_pterorelay_server_guild')->where('id', $id)->first();
    expect($binding->game_adapter)->toBe('minecraft-java')->and((bool) $binding->chat_enabled)->toBeTrue();
});

test('linking leaves the relay off for users who may not read or command the console', function (): void {
    [$user, $server] = $this->generateTestAccount(['ext.pterorelay-discord.configure']);
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'match' => ['eggs' => [$server->egg->name]], 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
    ])])->save();
    linkCode($this->guild);

    $id = $this->actingAs($user)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertCreated()->json('id');

    $binding = DB::table('ext_pterorelay_server_guild')->where('id', $id)->first();
    expect($binding->game_adapter)->toBeNull()->and((bool) $binding->chat_enabled)->toBeFalse();
});

test('two servers cannot both relay into the integration channel', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    channel($this->guild, '444444444444444444', 'integration');
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['integration_channel_id' => '444444444444444444']);
    Support::bind($other, $this->guild);
    $binding = Support::bind($server, $this->guild, ['chat_enabled' => false]);

    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration())->assertUnprocessable();
    $this->actingAs($owner)->putJson(settingsUrl($server, "/{$binding}/integration"), integration(['chat_enabled' => false]))->assertNoContent();
});

test('linking leaves the relay off when another server relays into the integration channel', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    $this->agent->forceFill(['adapters' => json_encode([
        ['id' => 'minecraft-java', 'match' => ['eggs' => [$server->egg->name]], 'defaults' => ['out' => ['template' => 'tellraw @a {json}']]],
    ])])->save();
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['integration_channel_id' => '444444444444444444']);
    Support::bind($other, $this->guild);
    linkCode($this->guild);

    $id = $this->actingAs($owner)->postJson(settingsUrl($server), ['code' => 'ABCDE23456'])->assertCreated()->json('id');

    expect((bool) DB::table('ext_pterorelay_server_guild')->where('id', $id)->value('chat_enabled'))->toBeFalse();
});

test('the owner sees which chat channels other servers use, without their names', function (): void {
    [$owner, $server] = $this->generateTestAccount();
    [, $other] = $this->generateTestAccount();
    [, $third] = $this->generateTestAccount();
    [, $quiet] = $this->generateTestAccount();
    DB::table('ext_pterorelay_guilds')->where('id', $this->guild)->update(['integration_channel_id' => '444444444444444444']);
    Support::bind($server, $this->guild, ['chat_channel_id' => '666666666666666666']);
    Support::bind($other, $this->guild, ['chat_channel_id' => '555555555555555555']);
    Support::bind($third, $this->guild);
    Support::bind($quiet, $this->guild, ['chat_channel_id' => '777777777777777777', 'chat_enabled' => false]);

    $response = $this->actingAs($owner)->getJson(settingsUrl($server))->assertOk();

    expect($response->json('bindings.0.used_channels'))->toEqualCanonicalizing(['555555555555555555', '444444444444444444'])
        ->and($response->getContent())->not->toContain($other->name)
        ->and($response->getContent())->not->toContain($third->name);
});

