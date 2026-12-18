<?php

declare(strict_types=1);

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration {
    public function up(): void
    {
        Schema::table('ext_pterorelay_server_guild', function (Blueprint $table): void {
            // Multiple game servers may share one Discord guild but need distinct command channels.
            $table->string('command_channel_id', 20)->nullable()->after('chat_channel_id');
        });
    }

    public function down(): void
    {
        Schema::table('ext_pterorelay_server_guild', function (Blueprint $table): void {
            $table->dropColumn('command_channel_id');
        });
    }
};
