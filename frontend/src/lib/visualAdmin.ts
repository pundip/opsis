// The admin side of imported visuals: what was uploaded, what is installed, and the rows
// the playground tries a visual with.
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { SampleData } from "../visuals/sandbox/preview";
import { type ErrorDetail, apiDelete, apiGet, apiPatch, apiPost } from "./api";
import type { Item, ItemData, Manifest } from "./dashboard";

const BASE = "/api/visual-packages";

export interface VisualPackage {
  id: string;
  visual: string;
  version: string;
  name: string;
  author: string;
  description: string;
  icon: string | null;
  size: number;
  warnings: ErrorDetail[];
  uploadedAt: string;
  uploadedBy: string | null;
  /** null: it waits, and only the playground has it. */
  installedAt: string | null;
  installedBy: string | null;
  enabled: boolean;
  usedBy: { id: string; title: string; draft: boolean; published: boolean }[];
}

export interface PackageDetail extends VisualPackage {
  manifest: Manifest;
  files: { name: string; size: number }[];
  sampleData: SampleData | null;
  readme: string | null;
  /** The versions of this visual that are installed, oldest first. */
  installedVersions: string[];
}

/** Where a package is, under the API and in the app alike. */
export const packagePath = ({ id, visual, version, installedAt }: VisualPackage): string =>
  installedAt ? `installed/${visual}/${version}` : `uploads/${id}`;
export const packageFile = (made: VisualPackage): string => `${BASE}/${packagePath(made)}/file`;

export const useVisualAdmin = () =>
  useQuery({
    queryKey: ["visuals", "admin"],
    queryFn: () => apiGet<{ installed: VisualPackage[]; uploads: VisualPackage[] }>(BASE),
  });

export const usePackage = (path: string) =>
  useQuery({
    queryKey: ["visuals", "package", path],
    queryFn: () => apiGet<PackageDetail>(`${BASE}/${path}`),
    retry: false,
    refetchOnWindowFocus: false,
  });

export const useAuthoringPrompt = () =>
  useQuery({
    queryKey: ["visuals", "prompt"],
    queryFn: () => apiGet<{ prompt: string }>(`${BASE}/authoring-prompt`),
    staleTime: Infinity,
  });

/** Dashboards and the editor know which visuals there are too. The package on the screen is not
 * fetched again: an upload that was installed or discarded is no longer there. */
function useChanged() {
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: ["visuals", "package"], refetchType: "none" });
    void client.invalidateQueries({ queryKey: ["visuals"], predicate: ({ queryKey }) => queryKey[1] !== "package" });
    void client.invalidateQueries({ queryKey: ["dashboards"] });
  };
}

export function useUploadPackage() {
  const changed = useChanged();
  return useMutation({
    mutationFn: (file: Blob) => {
      const form = new FormData();
      form.append("file", file, "package.opsisviz");
      return apiPost<PackageDetail>(`${BASE}/uploads`, form);
    },
    onSuccess: changed,
  });
}

export function useInstallPackage() {
  const changed = useChanged();
  return useMutation({ mutationFn: (id: string) => apiPost<PackageDetail>(`${BASE}/uploads/${id}/install`), onSuccess: changed });
}

export function useSwitchPackage() {
  const changed = useChanged();
  return useMutation({
    mutationFn: ({ made, enabled }: { made: VisualPackage; enabled: boolean }) =>
      apiPatch<PackageDetail>(`${BASE}/${packagePath(made)}`, { enabled }),
    onSuccess: changed,
  });
}

/** Discard an upload, or remove an installed version. */
export function useRemovePackage() {
  const changed = useChanged();
  return useMutation({ mutationFn: (made: VisualPackage) => apiDelete(`${BASE}/${packagePath(made)}`), onSuccess: changed });
}

/** The rows a package gets with fields of a dataset, as on a dashboard. */
export function usePreviewData(made: VisualPackage, { dataset, bindings, limit }: Pick<Item, "dataset" | "bindings" | "limit">, enabled: boolean) {
  const body = {
    ...(made.installedAt ? { visual: made.visual, version: made.version } : { uploadId: made.id }),
    dataset,
    bindings,
    limit,
  };
  return useQuery({
    queryKey: ["visual-preview", JSON.stringify(body)],
    queryFn: () => apiPost<ItemData>(`${BASE}/preview-data`, body),
    enabled,
    retry: false,
    placeholderData: keepPreviousData,
  });
}
