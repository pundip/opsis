// What an exported file says under its tiles and pages: who took it out of Opsis, when, and
// how old the data is (brief v2, section 8). And what a tile of it cannot do. Tested in
// captions.test.ts.
import { periodLabel } from "../lib/calendar";
import { formatDateTime } from "../lib/format";
import { itemsOn } from "../lib/pages";
import type { Item } from "../lib/dashboard";
import type { ExportedFile, Model } from "./engine/file";

/** Why a tile always shows the same. Nothing is said of one that shows nothing. */
function stays(why: string): string | null {
  if (why === "kept") return "Kept as it was: filters and slicers do not change it.";
  if (why.startsWith("formula")) return "Filters and slicers do not change it: a file cannot work out its formula.";
  if (why === "several") return "Filters and slicers do not change it: a file cannot work out a many-to-many relationship.";
  return null;
}

/** A date is not broken over two lines. */
const inOneLine = (date: string) => date.replace(/(?<!,) /g, "\u00a0");

export class Captions {
  constructor(
    private readonly about: ExportedFile["about"],
    private readonly view: ExportedFile["view"],
    private readonly model: Pick<Model, "spec" | "asAt" | "still">,
    /** Whether some of a tile's numbers can be close, and not exact. */
    private readonly isClose: (id: string) => boolean,
  ) {}

  get day(): string {
    return periodLabel(this.about.today, "day", this.about.calendar);
  }

  private exported = (asAt?: string): string => {
    const age = asAt ? ` Data as at ${inOneLine(formatDateTime(asAt, this.about.calendar.timezone))}.` : "";
    return `Exported from ${this.about.branding.name} by ${this.about.by} on ${inOneLine(this.day)}.${age}`;
  };

  tile = ({ id }: Item): string => {
    const notes = [this.exported(this.model.asAt[id])];
    if (this.view.interactive) {
      const why = this.model.still[id];
      const said = why ? stays(why) : null;
      if (said) notes.push(said);
      else if (this.isClose(id)) notes.push("Numbers marked ≈ are within about 2%.");
    }
    return notes.join(" ");
  };

  /** A page is as old as the oldest data on it. */
  page = (page: string | undefined): string => {
    const ages = itemsOn(this.model.spec, page).flatMap(({ id }) => this.model.asAt[id] ?? []);
    const oldest = ages.sort((a, b) => Date.parse(a) - Date.parse(b))[0];
    return this.exported(oldest);
  };
}
