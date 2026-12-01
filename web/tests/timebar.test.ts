import { expect, test } from 'vitest';
import { nearbyDates, stepIndex, timebarNote } from '../src/timebar';

const dates = ['2026-09-27', '2026-09-28', '2026-09-29', '2026-09-30', '2026-10-01'];

test('stepping stays inside the range', () => {
  expect(stepIndex(2, 1, 5)).toBe(3);
  expect(stepIndex(4, 1, 5)).toBe(4);
  expect(stepIndex(0, -1, 5)).toBe(0);
});

test('pre-fetch covers 3 days either side, nearest first', () => {
  expect(nearbyDates(dates, 2, 3)).toEqual(['2026-09-30', '2026-09-28', '2026-10-01', '2026-09-27']);
  expect(nearbyDates(dates, 4, 3)).toEqual(['2026-09-30', '2026-09-29', '2026-09-28']);
});

test('the time bar names the own Climate period of human and biosphere layers, not 1991–2020', () => {
  expect(timebarNote(true, null)).toBe('1991–2020 monthly means, ERA5');
  expect(timebarNote(true, 'CAMS 2025–2026')).toBe('CAMS 2025–2026, typical months');
  expect(timebarNote(false, 'CAMS 2025–2026')).toBe('ERA5, about 6 days behind real time');
});
