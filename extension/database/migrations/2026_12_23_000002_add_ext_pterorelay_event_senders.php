<?php

declare(strict_types=1);

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration {
    public function up(): void
    {
        // Per event: {"join": {"mode": "webhook", "name": "...", "icon": "https://..."}}. Missing means the bot.
        Schema::table('ext_pterorelay_server_guild', function (Blueprint $table): void {
            $table->json('event_senders')->nullable()->after('event_channels');
        });
    }

    public function down(): void
    {
        Schema::table('ext_pterorelay_server_guild', function (Blueprint $table): void {
            $table->dropColumn('event_senders');
        });
    }
};
