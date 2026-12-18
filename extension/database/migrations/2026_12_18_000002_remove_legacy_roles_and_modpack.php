<?php

declare(strict_types=1);

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/**
 * Remove the legacy Discord role authorization/cache and modpack announcement schema.
 *
 * Command authorization now uses the configured Discord channel. Discord roles remain
 * managed in Discord itself and are not synchronized or stored by PteroRelay.
 */
return new class extends Migration {
    public function up(): void
    {
        $table = 'ext_pterorelay_server_guild';
        $obsolete = array_values(array_filter(
            ['modpack_version', 'show_version', 'announce_updates', 'update_role_id'],
            static fn (string $column): bool => Schema::hasColumn($table, $column),
        ));

        if ($obsolete !== []) {
            Schema::table($table, static function (Blueprint $blueprint) use ($obsolete): void {
                $blueprint->dropColumn($obsolete);
            });
        }

        Schema::dropIfExists('ext_pterorelay_role_permissions');
        Schema::dropIfExists('ext_pterorelay_discord_roles');
    }

    /**
     * Restore the removed schema, but not its data.
     *
     * The old role mappings and modpack settings were intentionally discarded by up().
     * Recreating empty tables/columns makes the migration cycle safe for uninstall/reinstall
     * and CI; it cannot recover values that were deleted during the forward migration.
     */
    public function down(): void
    {
        if (Schema::hasTable('ext_pterorelay_server_guild')) {
            $columns = [];

            if (! Schema::hasColumn('ext_pterorelay_server_guild', 'modpack_version')) {
                $columns[] = 'modpack_version';
            }
            if (! Schema::hasColumn('ext_pterorelay_server_guild', 'show_version')) {
                $columns[] = 'show_version';
            }
            if (! Schema::hasColumn('ext_pterorelay_server_guild', 'announce_updates')) {
                $columns[] = 'announce_updates';
            }
            if (! Schema::hasColumn('ext_pterorelay_server_guild', 'update_role_id')) {
                $columns[] = 'update_role_id';
            }

            if ($columns !== []) {
                Schema::table('ext_pterorelay_server_guild', static function (Blueprint $table) use ($columns): void {
                    foreach ($columns as $column) {
                        switch ($column) {
                            case 'modpack_version':
                                $table->string($column, 100)->nullable();
                                break;
                            case 'show_version':
                                $table->boolean($column)->default(true);
                                break;
                            case 'announce_updates':
                                $table->boolean($column)->default(false);
                                break;
                            case 'update_role_id':
                                $table->string($column, 20)->nullable();
                                break;
                        }
                    }
                });
            }
        }

        if (! Schema::hasTable('ext_pterorelay_discord_roles')) {
            Schema::create('ext_pterorelay_discord_roles', static function (Blueprint $table): void {
                $table->id();
                $table->foreignId('guild_id')->constrained('ext_pterorelay_guilds')->cascadeOnDelete();
                $table->string('discord_id', 20);
                $table->string('name', 100);
                $table->integer('position')->default(0);
                $table->boolean('managed')->default(false);
                $table->timestamps();
                $table->unique(['guild_id', 'discord_id']);
            });
        }

        if (! Schema::hasTable('ext_pterorelay_role_permissions')) {
            Schema::create('ext_pterorelay_role_permissions', static function (Blueprint $table): void {
                $table->id();
                $table->foreignId('server_guild_id')->constrained('ext_pterorelay_server_guild')->cascadeOnDelete();
                $table->string('discord_role_id', 20);
                $table->boolean('can_view')->default(false);
                $table->boolean('can_power')->default(false);
                $table->boolean('can_console')->default(false);
                $table->boolean('can_configure')->default(false);
                $table->timestamps();
                $table->unique(['server_guild_id', 'discord_role_id'], 'prelay_role_permissions_unique');
            });
        }
    }
};
