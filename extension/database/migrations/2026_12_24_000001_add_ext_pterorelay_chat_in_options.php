<?php

declare(strict_types=1);

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration {
    public function up(): void
    {
        // Game to Discord: {"format": "embed", "template": "**{player}:** {message}", "title": "...", "color": "#RRGGBB"}.
        Schema::table('ext_pterorelay_server_guild', function (Blueprint $table): void {
            $table->json('chat_in_options')->nullable()->after('event_senders');
        });
    }

    public function down(): void
    {
        Schema::table('ext_pterorelay_server_guild', function (Blueprint $table): void {
            $table->dropColumn('chat_in_options');
        });
    }
};
