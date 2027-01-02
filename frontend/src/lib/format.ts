// Display formatting. Pure functions, tested in format.test.ts.

export function formatNumber(value: number): string {
  return new Intl.NumberFormat("en-AU").format(value);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

export function formatDuration(seconds: number): string {
  if (seconds < 1) return "under 1 s";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes} min ${Math.round(seconds % 60)} s`;
}

/** "5 minutes ago" style text for a past ISO timestamp. */
/** Who wrote a version: a change by the assistant names the person it worked for. */
export function authorOf(version: { authorType: string; authorName: string }): string {
  if (version.authorType !== "agent" || version.authorName === "Assistant") return version.authorName;
  return `Assistant for ${version.authorName}`;
}

export function timeAgo(iso: string, now: Date = new Date()): string {
  const seconds = Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 1000));
  if (seconds < 10) return "just now";
  if (seconds < 60) return `${seconds} seconds ago`;
  const steps: [number, string][] = [
    [60, "minute"],
    [24, "hour"],
    [30, "day"],
    [12, "month"],
    [Infinity, "year"],
  ];
  let value = seconds / 60;
  for (const [size, name] of steps) {
    if (value < size) {
      const whole = Math.floor(value);
      return `${whole} ${name}${whole === 1 ? "" : "s"} ago`;
    }
    value /= size;
  }
  return "long ago";
}

export function formatDateTime(iso: string, timezone?: string): string {
  return new Intl.DateTimeFormat("en-AU", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: timezone,
  }).format(new Date(iso));
}

/** A dataset identifier from free text: lower case, digits and underscores. */
export function toIdentifier(text: string): string {
  const base = text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  const safe = /^[0-9]/.test(base) ? `t_${base}` : base;
  return safe.slice(0, 63);
}

/** A number to round for display, so that two ways of adding up the same amounts give the same
 * text. A computer's sum of fractions is off by a hair, up or down: an average of exactly
 * 955.565 can come as 955.5649999999999, and would be a cent less in the app than in a file
 * exported from it, or the other way round. So a hair is added, away from zero: about as much as
 * such sums are off by, and at most a thousandth of the last digit shown. */
export const steady = (value: number, decimals = 2): number =>
  value + Math.sign(value) * Math.min(Math.abs(value) * 1e-12, 10 ** -decimals / 1000);

/** A measure value for display. `format` is the model's format name. */
export function formatMeasure(value: unknown, format?: string | null): string {
  if (value === null || value === undefined) return "";
  if (typeof value !== "number") return String(value);
  if (format?.startsWith("currency_")) {
    const currency = format.slice("currency_".length).toUpperCase();
    try {
      return new Intl.NumberFormat("en-AU", { style: "currency", currency }).format(steady(value));
    } catch {
      // Unknown currency code: fall through to a plain number.
    }
  }
  return format === "percent" ? formatShare(value) : new Intl.NumberFormat("en-AU", { maximumFractionDigits: 2 }).format(steady(value));
}

/** 0.256 as "25.6%". */
export const formatShare = (value: number): string =>
  new Intl.NumberFormat("en-AU", { style: "percent", maximumFractionDigits: 1 }).format(steady(value, 3));

export function formatCell(value: unknown, type?: string): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (type === "timestamp") return String(value).replace("T", " ");
  return String(value);
}
