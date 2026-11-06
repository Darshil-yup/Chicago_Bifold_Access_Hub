/**
 * Counted lines grouped by rack, so a long count day (hundreds of lines) can be read one rack at a time and swiped through.
 *
 * Pure functions with no React in them, so they can be tested on their own (see rackGroups.test.ts).
 */

export const NO_RACK = 'No rack';

export interface Located {
    rack?: string | null;
    level?: string | null;
    bin?: string | null;
}

/** A line plus where it sits in the original list (edits and saves address the original index). */
export interface Indexed<T> {
    item: T;
    originalIndex: number;
}

export interface RackGroup<T> {
    rack: string;           // the rack as typed, or NO_RACK
    entries: Indexed<T>[];
}

/** "A2" before "A10", "R1" before "r2": numbers inside the text compare as numbers, letters ignore case. */
export function naturalCompare(a: string, b: string): number {
    return a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' });
}

/**
 * Group lines by rack: racks in natural order ("No rack" last), and inside a rack by level then bin, then the order they were
 * counted. `items` is the list to show (already filtered); each entry keeps its index in `all` when `all` is given,
 * otherwise its index in `items`.
 */
export function groupByRack<T extends Located>(items: T[], all?: T[]): RackGroup<T>[] {
    const byRack = new Map<string, Indexed<T>[]>();
    items.forEach((item, i) => {
        const rack = (item.rack ?? '').toString().trim() || NO_RACK;
        const originalIndex = all ? all.indexOf(item) : i;
        if (!byRack.has(rack)) byRack.set(rack, []);
        byRack.get(rack)!.push({ item, originalIndex });
    });
    const groups: RackGroup<T>[] = [...byRack.entries()].map(([rack, entries]) => ({
        rack,
        entries: entries.slice().sort((x, y) =>
            naturalCompare((x.item.level ?? '').toString(), (y.item.level ?? '').toString())
            || naturalCompare((x.item.bin ?? '').toString(), (y.item.bin ?? '').toString())
            || x.originalIndex - y.originalIndex),
    }));
    groups.sort((a, b) => (a.rack === NO_RACK ? 1 : b.rack === NO_RACK ? -1 : naturalCompare(a.rack, b.rack)));
    return groups;
}

/** Which way a finger moved: 'next' (swiped left), 'prev' (swiped right), or null when it was a scroll or a tap. */
export function swipeDirection(dx: number, dy: number, minDistance = 60, maxDrift = 45): 'next' | 'prev' | null {
    if (Math.abs(dx) < minDistance || Math.abs(dy) > maxDrift || Math.abs(dy) > Math.abs(dx) / 2) return null;
    return dx < 0 ? 'next' : 'prev';
}

/** The rack to show after moving `step` racks from `current` ('ALL' counts as the position before the first rack). */
export function stepRack(racks: string[], current: string, step: 1 | -1): string {
    const order = ['ALL', ...racks];
    const at = Math.max(0, order.indexOf(current));
    return order[Math.min(order.length - 1, Math.max(0, at + step))];
}
