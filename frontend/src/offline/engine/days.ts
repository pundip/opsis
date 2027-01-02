// Days and periods, for the engine of an exported file: the same rules as
// backend/opsis/semantic/calendar.py, whose answers the tests compare these with. A day is
// a number, the days since 1970. What is not in the calendar (before year 1, or after
// 9999) is null.
import type { AppConfig } from "../../lib/config";
import type { Grain } from "../../lib/semantic";

export type Calendar = AppConfig["calendar"];

/** The day of a date. Months and days past their end count on. */
function numberOf(year: number, month: number, day: number): number {
  const y = month <= 2 ? year - 1 : year; // a year that ends with February
  const era = Math.floor(y / 400);
  const ofEra = y - era * 400;
  const ofYear = Math.floor((153 * (month + (month > 2 ? -3 : 9)) + 2) / 5) + day - 1;
  return era * 146097 + ofEra * 365 + Math.floor(ofEra / 4) - Math.floor(ofEra / 100) + ofYear - 719468;
}

function partsOf(day: number): [year: number, month: number, day: number] {
  const shifted = day + 719468;
  const era = Math.floor(shifted / 146097);
  const ofEra = shifted - era * 146097;
  const years = Math.floor((ofEra - Math.floor(ofEra / 1460) + Math.floor(ofEra / 36524) - Math.floor(ofEra / 146096)) / 365);
  const ofYear = ofEra - (365 * years + Math.floor(years / 4) - Math.floor(years / 100));
  const m = Math.floor((5 * ofYear + 2) / 153);
  const month = m < 10 ? m + 3 : m - 9;
  return [years + era * 400 + (month <= 2 ? 1 : 0), month, ofYear - Math.floor((153 * m + 2) / 5) + 1];
}

export const FIRST_DAY = numberOf(1, 1, 1);
export const LAST_DAY = numberOf(9999, 12, 31);

const inCalendar = (day: number): number | null => (day >= FIRST_DAY && day <= LAST_DAY ? day : null);

/** A day written exactly as YYYY-MM-DD, or null. Nothing looser is accepted. */
export function parseDay(value: unknown): number | null {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const [year, month, day] = value.split("-").map(Number) as [number, number, number];
  const found = numberOf(year, month, day);
  const [y, m, d] = partsOf(found);
  return year >= 1 && y === year && m === month && d === day ? found : null;
}

export function writeDay(day: number): string {
  const [year, month, ofMonth] = partsOf(day);
  return `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(ofMonth).padStart(2, "0")}`;
}

/** The first day of a month some months on. */
function monthFrom(year: number, month: number, months: number): number | null {
  const index = year * 12 + (month - 1) + months;
  const wanted = Math.floor(index / 12);
  return wanted < 1 || wanted > 9999 ? null : numberOf(wanted, index - wanted * 12 + 1, 1);
}

/** The first day of the period a day is in. */
export function periodStart(day: number, grain: Grain, calendar: Calendar): number | null {
  if (grain === "day") return day;
  if (grain === "week") {
    const weekday = (((day + 3) % 7) + 7) % 7; // 0 is Monday: 1 January 1970 was a Thursday
    return inCalendar(day - (calendar.weekStart === "monday" ? weekday : (weekday + 1) % 7));
  }
  const [year, month] = partsOf(day);
  const intoYear = (month - calendar.fiscalYearStartMonth + 12) % 12;
  const back: Record<Exclude<Grain, "day" | "week">, number> = {
    month: 0,
    fiscal_month: 0,
    quarter: (month - 1) % 3,
    year: month - 1,
    fiscal_quarter: intoYear % 3,
    fiscal_year: intoYear,
  };
  return monthFrom(year, month, -back[grain]);
}

const MONTHS: Record<Exclude<Grain, "day" | "week">, number> = {
  month: 1,
  fiscal_month: 1,
  quarter: 3,
  fiscal_quarter: 3,
  year: 12,
  fiscal_year: 12,
};

/** The start of a period, whole periods forwards or backwards. */
function shiftPeriod(start: number, grain: Grain, count: number): number | null {
  if (grain === "day") return inCalendar(start + count);
  if (grain === "week") return inCalendar(start + 7 * count);
  const [year, month] = partsOf(start);
  return monthFrom(year, month, MONTHS[grain] * count);
}

/** The last day of the period that begins on this one. */
export function periodEnd(start: number, grain: Grain): number | null {
  const next = shiftPeriod(start, grain, 1);
  return next === null ? null : next - 1;
}

/** The same date a year earlier. 29 February becomes the 28th. */
export function yearBefore(day: number): number | null {
  const [year, month, ofMonth] = partsOf(day);
  if (year <= 1) return null;
  return numberOf(year - 1, month, month === 2 && ofMonth === 29 ? 28 : ofMonth);
}

/** From and to, both included. Null: no beginning, or no end. */
export type Days = [from: number | null, to: number | null];

const UNITS = "week|month|quarter|year|fiscal_quarter|fiscal_year";
const RELATIVE = new RegExp(
  `^(?:(today|yesterday|all_time)|(this|last)_(${UNITS})|last_([1-9][0-9]{0,3})_(day|${UNITS})s|(${UNITS})_to_date)$`,
);

export const isRelative = (name: unknown): name is string => typeof name === "string" && RELATIVE.test(name);

/** The days a relative range means, or undefined when there is no range of this name. */
export function relativeDays(name: string, today: number, calendar: Calendar): Days | undefined {
  const match = RELATIVE.exec(name);
  if (!match) return undefined;
  const [, fixed, which, unit, count, units, toDate] = match;
  if (fixed) return fixed === "all_time" ? [null, null] : fixed === "today" ? [today, today] : [today - 1, today - 1];
  const grain = (unit ?? units ?? toDate) as Grain;
  const start = periodStart(today, grain, calendar);
  if (which) {
    const first = start !== null && which === "last" ? shiftPeriod(start, grain, -1) : start;
    return [first, first === null ? null : periodEnd(first, grain)];
  }
  // One that would begin before the calendar does has no beginning.
  return [start !== null && count ? shiftPeriod(start, grain, -(Number(count) - 1)) : start, today];
}
