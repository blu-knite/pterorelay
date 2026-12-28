export type SetupFileHeader = {
    format: 'pterorelay-game';
    version: 1;
    game: string;
};

/** Serialize an exported setup without reshaping nested adapter/output configuration. */
export function serializeSetup<T extends SetupFileHeader>(setup: T): string {
    return JSON.stringify(setup, null, 2);
}

/**
 * Parse and validate a setup before applying any of it to editor state.
 * The payload is returned unchanged so canonical event output fields survive import.
 */
export function parseSetup<T extends SetupFileHeader>(json: string, supportedGames: readonly string[]): T {
    const parsed: unknown = JSON.parse(json);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('This is not a PteroRelay game setup file.');
    }

    const setup = parsed as Partial<SetupFileHeader>;
    if (setup.format !== 'pterorelay-game' || setup.version !== 1 || typeof setup.game !== 'string') {
        throw new Error('This is not a PteroRelay game setup file.');
    }
    if (!supportedGames.includes(setup.game)) {
        throw new Error(`The agent does not provide the game “${setup.game}”.`);
    }

    return parsed as T;
}
