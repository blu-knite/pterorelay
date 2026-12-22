<?php

declare(strict_types=1);

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration {
    public function up(): void
    {
        // Discord channel per module event, e.g. {"join": "123"}. A missing event uses the chat channel.
        Schema::table('ext_pterorelay_server_guild', function (Blueprint $table): void {
            $table->json('event_channels')->nullable()->after('disabled_features');
        });
    }

    public function down(): void
    {
        Schema::table('ext_pterorelay_server_guild', function (Blueprint $table): void {
            $table->dropColumn('event_channels');
        });
    }
};
