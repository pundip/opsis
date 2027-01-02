// Admins: who may take a dashboard out of Opsis as a file (on the Users page), and what such
// a file may be (on the Settings page). ADR-044.
import { useState } from "react";
import { Link } from "react-router-dom";
import { type Grant, useExportAccess, useSetExportGrant, useSetExportSettings } from "../lib/exports";
import { SavedCheckbox, SavedSelect } from "./Saved";
import { Badge, Button, Card, Empty, ErrorNote, Field, Input, ROW, TD, TH } from "./ui";

const GRANTS: Record<string, Grant> = { "": null, yes: true, no: false };
const named = (grant: Grant) => (grant === null ? "" : grant ? "yes" : "no");

export function ExportAccess() {
  const access = useExportAccess();
  const grant = useSetExportGrant();
  const data = access.data;
  const choice = (grantee: string, label: string, now: Grant, unsaid: string, disabled = false) => (
    <SavedSelect
      label={label}
      className="!w-44"
      value={named(now)}
      disabled={grant.isPending || disabled}
      save={(value) => grant.mutateAsync({ grantee, allowed: GRANTS[value]! })}
    >
      <option value="">{unsaid}</option>
      <option value="yes">May export</option>
      <option value="no">May not export</option>
    </SavedSelect>
  );
  return (
    <>
      <ErrorNote error={access.error ?? grant.error} />
      {data && (
        <Card className="mb-5 p-4">
          <h2 className="mb-1 font-medium">Who may export</h2>
          <p className="mb-3 text-sm text-zinc-600 dark:text-zinc-400">
            An exported file has its data in it, and Opsis cannot take it back. This is for dashboards as files, and for tables that are
            downloaded or read by other tools, which only editors and admins can do. Editors and admins may export, and viewers may not,
            unless you say otherwise here. What you choose for a person comes before their groups, and for groups a no comes before a yes. A change
            takes effect at once. {data.static ? "The size limit is" : "Whether files can be interactive, and how large, is"} on the{" "}
            <Link to="/settings" className="text-brand underline">
              Settings
            </Link>{" "}
            page.
          </p>
          {data.groups.length > 0 && (
            <fieldset className="mb-4">
              <legend className="mb-1 text-sm font-medium">Groups</legend>
              <ul className="space-y-2">
                {data.groups.map((group) => (
                  <li key={group.id} className="flex flex-wrap items-center gap-2 text-sm">
                    {choice(`group:${group.id}`, `Whether the group ${group.name} may export`, group.grant, "By role")}
                    {group.name}
                  </li>
                ))}
              </ul>
            </fieldset>
          )}
          {data.people.length === 0 ? (
            <Empty>No people yet.</Empty>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full" aria-label="Who may export">
                <thead>
                  <tr>
                    <th className={TH}>Person</th>
                    <th className={TH}>Role</th>
                    <th className={TH}>Exporting</th>
                    <th className={TH}>Now</th>
                  </tr>
                </thead>
                <tbody>
                  {data.people.map((person) => (
                    <tr key={person.id} className={ROW}>
                      <td className={TD}>
                        <span className="font-medium">{person.displayName}</span>
                        <span className="block text-xs text-zinc-500">{person.email}</span>
                      </td>
                      <td className={`${TD} capitalize`}>{person.role}</td>
                      <td className={TD}>
                        {choice(`user:${person.id}`, `Whether ${person.email} may export`, person.grant, "By role or group", !person.isActive)}
                      </td>
                      <td className={TD}>{person.may ? <Badge tone="good">Yes</Badge> : <Badge>No</Badge>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </>
  );
}

export function ExportSettingsCard({ signIn }: { signIn: boolean }) {
  const access = useExportAccess();
  const save = useSetExportSettings();
  const [typed, setTyped] = useState<string | null>(null);
  const data = access.data;
  const limit = Number(typed ?? data?.maxMb);
  const valid = Number.isInteger(limit) && limit >= 1 && limit <= (data?.largestMaxMb ?? 0);
  return (
    <Card className="mb-5 p-4">
      <h2 className="mb-1 font-medium">Exported files</h2>
      <p className="mb-3 text-sm text-zinc-600 dark:text-zinc-400">
        A dashboard can be saved as a file that works without Opsis. All of the data it needs is in it, and whoever has the file can read
        that.
        {signIn && (
          <>
            {" "}
            Who may export is on the{" "}
            <Link to="/users" className="text-brand underline">
              Users
            </Link>{" "}
            page.
          </>
        )}
      </p>
      <ErrorNote error={access.error ?? save.error} />
      {data && (
        <div className="space-y-3">
          <label className="flex items-center gap-2 text-sm">
            <SavedCheckbox checked={data.interactive} disabled={save.isPending} save={(value) => save.mutateAsync({ interactive: value })} />
            Dashboards can be exported as interactive files
          </label>
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              save.mutate({ maxMb: limit === data.defaultMaxMb ? null : limit }, { onSuccess: () => setTyped(null) });
            }}
          >
            <Field
              label="Largest interactive file, in MB"
              htmlFor="export-max-mb"
              hint={`EXPORT_MAX_MB in .env says ${data.defaultMaxMb}.`}
              error={valid ? undefined : `A whole number from 1 to ${data.largestMaxMb}.`}
            >
              <Input
                id="export-max-mb"
                type="number"
                min={1}
                max={data.largestMaxMb}
                className="!w-32"
                value={typed ?? data.maxMb}
                onChange={(event) => setTyped(event.target.value)}
              />
            </Field>
            <Button type="submit" className="mb-5" busy={save.isPending} disabled={!valid || limit === data.maxMb}>
              Save
            </Button>
          </form>
        </div>
      )}
    </Card>
  );
}
