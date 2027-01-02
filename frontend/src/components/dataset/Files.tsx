// The files that a dataset's table is made of. Files are added and taken away here, and the
// table is made again from all of them.
import { useState } from "react";
import { type Dataset, type DatasetFiles, isActive, useChangeFiles } from "../../lib/data";
import { formatBytes, formatDateTime } from "../../lib/format";
import { SavedCheckbox } from "../Saved";
import { Button, Card, ErrorNote, Field, ROW, TD, TH } from "../ui";

interface Props {
  dataset: Dataset;
  files: DatasetFiles;
  mayChange: boolean;
  maxUploadMb: number;
  timezone: string;
}

export function FilesCard({ dataset, files, mayChange, maxUploadMb, timezone }: Props) {
  const change = useChangeFiles(dataset.connectionId ?? "");
  const [tooLarge, setTooLarge] = useState("");
  const busy = isActive(dataset.lastJob) || change.isPending;

  function add(chosen: File[]) {
    if (!chosen.length) return;
    const large = chosen.find((file) => file.size > maxUploadMb * 1024 * 1024);
    setTooLarge(large ? `${large.name} is ${formatBytes(large.size)}. The limit is ${maxUploadMb} MB.` : "");
    if (!large) change.mutate({ upload: chosen });
  }

  return (
    <section aria-labelledby="files" className="mb-5">
      <h2 id="files" className="mb-2 text-base font-semibold">
        Files
      </h2>
      <Card className="p-3">
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          The table has the rows of all these files. Columns are matched by their names, and a file that lacks one has no
          values there.
        </p>
        <div className="overflow-x-auto">
          <table className="mt-2 w-full" aria-label="Files of the table">
            <thead>
              <tr>
                <th className={TH}>File</th>
                <th className={TH}>Added</th>
                <th className={`${TH} text-right`}>Size</th>
                {mayChange && <th className={TH} />}
              </tr>
            </thead>
            <tbody>
              {files.items.map((file) => (
                <tr key={file.name} className={ROW}>
                  <td className={`${TD} break-all`}>{file.name}</td>
                  <td className={TD}>{file.addedAt ? formatDateTime(file.addedAt, timezone) : "Not found on the disk"}</td>
                  <td className={`${TD} text-right tabular-nums`}>{file.sizeBytes === null ? "" : formatBytes(file.sizeBytes)}</td>
                  {mayChange && (
                    <td className={`${TD} text-right`}>
                      <Button
                        variant="ghost"
                        aria-label={`Remove ${file.name}`}
                        disabled={busy || files.items.length === 1}
                        title={files.items.length === 1 ? "A table needs at least one file." : undefined}
                        onClick={() => {
                          if (window.confirm(`Delete the file ${file.name}, and its rows from the table?`)) {
                            change.mutate({ remove: [file.name] });
                          }
                        }}
                      >
                        Remove
                      </Button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {mayChange && (
          <div className="mt-3 space-y-3">
            <Field
              label="Add files"
              htmlFor="add-files"
              hint="Each is checked first. One with the name of a file that is here already takes its place."
              error={tooLarge || undefined}
            >
              <input
                id="add-files"
                type="file"
                multiple
                accept=".csv,.tsv,.txt,.xlsx,.xlsm"
                disabled={busy}
                onChange={(event) => {
                  add([...(event.target.files ?? [])]);
                  event.target.value = "";
                }}
                className="block w-full text-sm file:mr-3 file:rounded-md file:border file:border-zinc-300 file:bg-white file:px-3 file:py-1.5 file:text-sm file:font-medium dark:file:border-zinc-700 dark:file:bg-zinc-900 dark:file:text-zinc-100"
              />
            </Field>
            <label className="flex items-center gap-2 text-sm touch:min-h-11">
              <SavedCheckbox checked={files.named} disabled={busy} save={(named) => change.mutateAsync({ named })} />
              Say in a column, source_file, which file each row came from
            </label>
            {busy && (
              <p role="status" className="text-sm">
                {change.isPending ? "The files are being checked." : "The table is being made from the files."}
              </p>
            )}
            <ErrorNote error={change.error} />
          </div>
        )}
      </Card>
    </section>
  );
}
