// A transform's table in the Model view (ADR-032 R3, R4): the row-level security rules
// of what it reads, carried onto its columns where they can be, or why not. A rule of
// the table itself can take the place of one that cannot be carried; before it is
// saved, the check shows, person by person, whether anyone would see more of the
// transform than they may see of what it reads.
import { useState } from "react";
import {
  type InheritanceNote, type ReplacementCheck, type RlsEntry, type TableInfo, type WorkspaceModel,
  pointer, usePatchModel, useReplacementCheck,
} from "../../lib/workspaceModel";
import { Button, ErrorNote, Field, Input, Select } from "../ui";
import { SaveError } from "./lists";

function carried(mappings: Record<string, string>[]): string {
  return mappings
    .map((mapping) => Object.entries(mapping).map(([from, to]) => (from === to ? to : `${from} as ${to}`)).join(", "))
    .join(" and ");
}

function CheckResult({ check }: { check: ReplacementCheck }) {
  return (
    <div className="space-y-2">
      {check.wider.length > 0 ? (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-300">
          With this rule, {check.wider.join(", ")} would see rows of the transform made from rows of {check.replaces} they may not see.
        </p>
      ) : (
        <p role="status" className="text-sm text-emerald-700 dark:text-emerald-400">
          Nobody would see more of the transform than they may see of {check.replaces}.
        </p>
      )}
      {check.peopleNotChecked > 0 && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          {check.peopleNotChecked} more people with attributes were not checked: only the first are.
        </p>
      )}
      <table aria-label="Who would see what" className="w-full text-xs">
        <thead>
          <tr className="text-left text-zinc-500">
            <th className="font-medium">Who</th>
            <th className="text-right font-medium">From what they may read</th>
            <th className="text-right font-medium">With the rule</th>
            <th className="text-right font-medium">More</th>
          </tr>
        </thead>
        <tbody>
          {check.people.map((person) => (
            <tr key={person.who} className="border-t border-zinc-200 dark:border-zinc-800">
              <td className="py-0.5">{person.who}</td>
              {person.error ? (
                <td colSpan={3} className="py-0.5 text-amber-700 dark:text-amber-400">
                  {person.error}
                </td>
              ) : (
                <>
                  <td className="py-0.5 text-right tabular-nums">{person.fromInputs}</td>
                  <td className="py-0.5 text-right tabular-nums">{person.withReplacement}</td>
                  <td className={`py-0.5 text-right tabular-nums ${person.more ? "font-medium text-red-700 dark:text-red-400" : ""}`}>
                    {person.more ? (person.notFromInputs ?? "yes") : "none"}
                  </td>
                </>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function NewReplacement({ model, name, notes, rules }: { model: WorkspaceModel; name: string; notes: InheritanceNote[]; rules: RlsEntry[] }) {
  const inputs = [...new Set(notes.filter((n) => n.carriedTo === null && n.replacedBy.length === 0).map((n) => n.input))];
  const [input, setInput] = useState(inputs[0] ?? "");
  const [filter, setFilter] = useState("");
  const [roles, setRoles] = useState("");
  const check = useReplacementCheck();
  const patch = usePatchModel();
  if (inputs.length === 0) return null;
  const rule: RlsEntry = {
    filter: filter.trim(),
    ...(roles.trim() ? { applies_to_roles: roles.split(",").map((r) => r.trim().toLowerCase()).filter(Boolean) } : {}),
    replaces: { table: input },
  };
  const checked = check.data && check.variables && JSON.stringify(check.variables.rule) === JSON.stringify(rule) ? check.data : null;
  return (
    <form
      aria-label="Replace a rule that is not carried"
      className="space-y-2 rounded-md border border-zinc-200 p-3 dark:border-zinc-800"
      onSubmit={(event) => {
        event.preventDefault();
        check.mutate({ table: name, rule });
      }}
    >
      <p className="text-sm font-medium">Replace a rule that is not carried</p>
      <p className="text-xs text-zinc-500">A rule of this table, on its own columns, takes the place of the input&apos;s rules. It counts until the input&apos;s rules change.</p>
      <Field label="In place of the rules of" htmlFor="replace-input">
        <Select id="replace-input" value={input} onChange={(e) => setInput(e.target.value)}>
          {inputs.map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Filter" htmlFor="replace-filter" hint="On this table's columns, for example fund IN {{ user.attributes.funds }}">
        <Input id="replace-filter" value={filter} maxLength={2000} onChange={(e) => setFilter(e.target.value)} />
      </Field>
      <Field label="Roles (optional)" htmlFor="replace-roles" hint="viewer, editor or admin, comma separated. Empty: everyone but admins.">
        <Input id="replace-roles" value={roles} onChange={(e) => setRoles(e.target.value)} />
      </Field>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" busy={check.isPending} disabled={!filter.trim() || !input}>
          Check who would see what
        </Button>
        <Button
          variant="primary"
          disabled={!checked}
          busy={patch.isPending}
          title={checked ? undefined : "Check it first."}
          onClick={() =>
            patch.mutate({
              ops: [{ op: "add", path: pointer("tables", name, "rls"), value: [...rules, rule] }],
              baseVersion: model.version,
              message: `Rule of ${name} in place of ${input}'s`,
            })
          }
        >
          Save the rule
        </Button>
      </div>
      <ErrorNote error={check.error} />
      <SaveError error={patch.error} />
      {checked && <CheckResult check={checked} />}
    </form>
  );
}

function Stale({ model, name, index, input, rule }: { model: WorkspaceModel; name: string; index: number; input: string; rule: RlsEntry }) {
  const check = useReplacementCheck();
  const patch = usePatchModel();
  const trial: RlsEntry = {
    filter: rule.filter,
    ...(rule.applies_to_roles ? { applies_to_roles: rule.applies_to_roles } : {}),
    replaces: { table: input },
  };
  return (
    <div className="mt-1 space-y-2">
      <p className="text-xs text-amber-700 dark:text-amber-400">
        Rule {index + 1} of this table replaced it, but the rules of {input} changed since, so it does not count. Check it again before you confirm it.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button className="px-2 py-1 text-xs" busy={check.isPending} onClick={() => check.mutate({ table: name, rule: trial })}>
          Check rule {index + 1}
        </Button>
        <Button
          variant="primary"
          className="px-2 py-1 text-xs"
          disabled={!check.data}
          busy={patch.isPending}
          onClick={() =>
            patch.mutate({
              ops: [{ op: "replace", path: pointer("tables", name, "rls", String(index), "replaces"), value: { table: input } }],
              baseVersion: model.version,
              message: `Confirmed rule ${index + 1} of ${name} in place of ${input}'s`,
            })
          }
        >
          Confirm it
        </Button>
      </div>
      <ErrorNote error={check.error} />
      <SaveError error={patch.error} />
      {check.data && <CheckResult check={check.data} />}
    </div>
  );
}

export function InheritedRules({ model, name, info }: { model: WorkspaceModel; name: string; info: TableInfo }) {
  const notes = info.inheritance ?? [];
  const rules = (model.document.tables[name]?.rls as RlsEntry[] | undefined) ?? [];
  return (
    <section aria-label="Rules from what it reads" className="space-y-2">
      <h3 className="text-sm font-semibold">Rules from what it reads</h3>
      <p className="text-xs text-zinc-500">
        This table is a transform&apos;s. The row-level security of the tables it reads is carried onto its columns where they can be, and applies to everyone who reads it.
      </p>
      {notes.length === 0 ? (
        <p className="text-sm text-zinc-500">The tables it reads have no rules you may see.</p>
      ) : (
        <ul className="space-y-2">
          {notes.map((note, i) => (
            <li key={`${note.input}-${i}`} className="rounded-md border border-zinc-200 p-2 text-sm dark:border-zinc-800">
              <p>
                <code className="text-xs">{note.rule}</code>{" "}
                <span className="text-xs text-zinc-500">
                  from {note.input}
                  {note.via && note.via !== note.input ? ` (a rule of ${note.via})` : ""}
                  {note.roles.length ? `, for ${note.roles.join(", ")}` : ""}
                </span>
              </p>
              {note.carriedTo ? (
                <p className="text-xs text-emerald-700 dark:text-emerald-400">Carried onto {carried(note.carriedTo)}.</p>
              ) : (
                <p className="text-xs text-amber-700 dark:text-amber-400">
                  Not carried: {note.reason}
                  {note.replacedBy.length > 0
                    ? ` Rule ${note.replacedBy.map((r) => r + 1).join(", ")} of this table takes its place.`
                    : " Until a rule of this table takes its place, people it limits see no rows of this table."}
                </p>
              )}
              {note.staleReplacements.map((index) =>
                rules[index] ? <Stale key={index} model={model} name={name} index={index} input={note.input} rule={rules[index]} /> : null,
              )}
            </li>
          ))}
        </ul>
      )}
      <NewReplacement model={model} name={name} notes={notes} rules={rules} />
    </section>
  );
}
