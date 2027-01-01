import { describe, expect, it } from 'vitest';
import { parseSetup, serializeSetup } from './setupTransfer';

describe('game setup transfer', () => {
    const setup = {
        format: 'pterorelay-game' as const,
        version: 1 as const,
        game: 'minecraft-java',
        overrides: {
            events: {
                join: {
                    output: {
                        format: 'embed',
                        message: { content: 'Welcome {player}' },
                        embed: {
                            color: '#5865F2',
                            author: { name: 'TargetCS', url: 'https://example.com/{player}', icon_url: 'https://example.com/icon.png' },
                            title: '{player} joined',
                            description: 'Welcome {player} to {server}',
                            fields: [{ name: 'Player', value: '{player}', inline: true }],
                            thumbnail: 'https://example.com/thumb.png',
                            image: 'https://example.com/banner.png',
                            footer: { text: 'TargetCS Gaming', icon_url: 'https://example.com/footer.png' },
                            timestamp: true,
                        },
                        sender: { mode: 'webhook', name: 'TargetCS Relay', avatar_url: 'https://example.com/avatar.png' },
                    },
                },
                chat: {
                    output: {
                        format: 'plain',
                        message: { content: '{player}: {message}' },
                        sender: { mode: 'bot' },
                    },
                },
            },
            chat_pattern: '^<(?<player>.+?)> (?<message>.+)$',
            in: {
                custom_triggers: [{
                    id: 'moderation-kick',
                    name: 'kick',
                    enabled: true,
                    pattern: '^KICK (?<player>.+?) (?<reason>.+)$',
                    output: {
                        format: 'embed',
                        message: { content: '[{server}] {player}: {reason}' },
                        embed: { description: '{reason}', color: '#ED4245' },
                        sender: { mode: 'bot' },
                    },
                }],
            },
        },
        event_colors: { join: '#57F287' },
        event_channels: { join: '123456789012345678' },
        event_senders: { join: { mode: 'webhook', name: 'Join feed' } },
        chat_in_options: { format: 'embed', template: '{player}: {message}' },
        disabled_features: ['death'],
    };

    it('preserves canonical built-in, chat and custom-trigger outputs through export/import', () => {
        const imported = parseSetup<typeof setup>(serializeSetup(setup), ['minecraft-java']);
        expect(imported).toEqual(setup);
        expect(imported.overrides.events.join.output.embed.footer.icon_url).toBe('https://example.com/footer.png');
        expect(imported.overrides.events.chat.output.sender.mode).toBe('bot');
        expect(imported.overrides.in.custom_triggers[0].output.embed.color).toBe('#ED4245');
        expect(imported.overrides.chat_pattern).toBe(setup.overrides.chat_pattern);
    });

    it('rejects unsupported games before applying imported settings', () => {
        expect(() => parseSetup(serializeSetup(setup), ['terraria']))
            .toThrow('The agent does not provide the game “minecraft-java”.');
    });

    it('rejects invalid setup versions', () => {
        const invalid = { ...setup, version: 2 };
        expect(() => parseSetup(JSON.stringify(invalid), ['minecraft-java']))
            .toThrow('This is not a PteroRelay game setup file.');
    });
});
