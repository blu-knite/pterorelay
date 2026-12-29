<?php

declare(strict_types=1);

use Illuminate\\Database\\Migrations\\Migration;
use Illuminate\\Database\\Schema\\Blueprint;
use Illuminate\\Support\\Facades\\Schema;

return new class extends Migration {
    public function up(): void
    {
        Schema::create('ext_pterorelay_diagnostic_events', function (Blueprint $table): void {
            $table->id();
            $table->foreignId('agent_id')->constrained('ext_pterorelay_agents')->cascadeOnDelete();
            $table->char('fingerprint', 64);
            $table->string('kind', 40);
            $table->string('severity', 10)->default('error');
            $table->string('server_uuid', 36)->nullable();
            $table->string('guild_id', 20)->nullable();
            $table->string('message', 300);
            $table->timestamp('first_seen_at');
            $table->timestamp('last_seen_at');
            $table->timestamp('resolved_at')->nullable();
            $table->index(['agent_id', 'resolved_at', 'last_seen_at'], 'prelay_diag_agent_status_seen');
            $table->index(['agent_id', 'fingerprint'], 'prelay_diag_agent_fingerprint');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('ext_pterorelay_diagnostic_events');
    }
};
