import assert from 'node:assert/strict';
import { groupByRack, naturalCompare, swipeDirection, stepRack, NO_RACK } from './rackGroups.ts';

// natural order: A2 before A10, case ignored
assert.deepEqual(['A10', 'a2', 'A1', 'B1'].sort(naturalCompare), ['A1', 'a2', 'A10', 'B1']);

const lines = [
    { id: 1, rack: 'A10', level: '1', bin: '2' },
    { id: 2, rack: 'A2', level: '2', bin: '1' },
    { id: 3, rack: 'A2', level: '1', bin: '10' },
    { id: 4, rack: '', level: '1', bin: '1' },
    { id: 5, rack: 'A2', level: '1', bin: '9' },
    { id: 6, rack: undefined, level: '3', bin: '3' },
    { id: 7, rack: ' B1 ', level: '1', bin: '1' },
];
const groups = groupByRack(lines);
assert.deepEqual(groups.map((g) => g.rack), ['A2', 'A10', 'B1', NO_RACK]);                 // natural order, "No rack" last
assert.deepEqual(groups[0].entries.map((e) => e.item.id), [5, 3, 2]);                         // by level, then bin (9 before 10), then count order
assert.deepEqual(groups[3].entries.map((e) => e.item.id), [4, 6]);                            // blank and missing racks together
assert.equal(groups.reduce((n, g) => n + g.entries.length, 0), lines.length);                 // nothing lost, nothing doubled

// original indexes survive filtering
const shown = lines.filter((l) => l.id !== 3);
const filtered = groupByRack(shown, lines);
assert.deepEqual(filtered[0].entries.map((e) => e.originalIndex), [4, 1]);                    // ids 5 and 2 sit at indexes 4 and 1 of the full list

// a big day: 710 lines over 40 racks
const big = Array.from({ length: 710 }, (_, i) => ({ rack: `R${(i % 40) + 1}`, level: String(i % 5), bin: String(i % 7) }));
const bg = groupByRack(big);
assert.equal(bg.length, 40);
assert.equal(bg[0].rack, 'R1');
assert.equal(bg[39].rack, 'R40');
assert.equal(bg.reduce((n, g) => n + g.entries.length, 0), 710);
assert.ok(Math.max(...bg.map((g) => g.entries.length)) <= 18);                                // each page is short enough to read

// swipes
assert.equal(swipeDirection(-120, 10), 'next');
assert.equal(swipeDirection(120, -10), 'prev');
assert.equal(swipeDirection(-30, 5), null);                                                    // too short
assert.equal(swipeDirection(-100, 90), null);                                                  // mostly a scroll
assert.equal(swipeDirection(-70, 40), null);                                                   // diagonal

// stepping through racks ('ALL' is before the first)
const racks = ['A2', 'A10', 'B1'];
assert.equal(stepRack(racks, 'ALL', 1), 'A2');
assert.equal(stepRack(racks, 'A2', 1), 'A10');
assert.equal(stepRack(racks, 'B1', 1), 'B1');                                                  // stops at the end
assert.equal(stepRack(racks, 'A2', -1), 'ALL');
assert.equal(stepRack(racks, 'ALL', -1), 'ALL');
assert.equal(stepRack([], 'ALL', 1), 'ALL');
console.log('rackGroups: all checks passed');
