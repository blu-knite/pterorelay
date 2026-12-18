<?php

declare(strict_types=1);

use Illuminate\\Database\\Migrations\\Migration;
use Illuminate\\Database\\Schema\\Blueprint;
use Illuminate\\Support\\Facades\\Schema;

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

    public function down(): void
    {
        // Intentionally irreversible: restoring deleted role mappings and announcement
        // preferences would require inventing configuration that no longer exists.
    }
};
