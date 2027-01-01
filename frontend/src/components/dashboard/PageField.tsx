// The page an item is on, when a dashboard has more than one.
import type { Page } from "../../lib/dashboard";
import { Field, Select } from "../ui";

export function PageField({ pages, page, onPage }: { pages: Page[]; page: string | undefined; onPage: (page: string) => void }) {
  if (pages.length < 2) return null;
  return (
    <Field label="Page" htmlFor="item-page">
      <Select id="item-page" value={page ?? ""} onChange={(event) => onPage(event.target.value)}>
        {pages.map(({ id, title }) => (
          <option key={id} value={id}>
            {title}
          </option>
        ))}
      </Select>
    </Field>
  );
}
