import { describe, expect, it } from "vitest";
import type { AppConfig, Me } from "./config";
import { navItems } from "./nav";

const config: AppConfig = {
  appName: "Opsis",
  version: "0.1.0",
  deployMode: "local",
  authMode: "none",
  jobRunner: "inline",
  mcpAuth: "none",
  assistantProvider: "ollama",
  assistantModel: "gemma4:12b",
  publicBaseUrl: "http://localhost:8080",
  basePath: "",
  maxUploadMb: 200,
  features: {
    scheduledRefresh: false,
    publicShareLinks: false,
    email: false,
    assistant: true,
    backups: false,
    sqlLab: false,
    staticExport: false,
    scripts: false,
    tableApi: true,
  },
  calendar: {
    timezone: "Australia/Melbourne",
    weekStart: "monday",
    fiscalYearStartMonth: 7,
    fiscalYearLabel: "fy_end_year",
  },
  branding: { name: "Opsis" },
};

const admin: Me = {
  id: "1",
  email: "admin@localhost",
  displayName: "Local admin",
  role: "admin",
  authMethod: "none",
  groups: [],
  mustChangePassword: false,
  hasPassword: false,
  google: false,
  permissions: [
    "dashboards:view", "datasets:edit", "models:edit", "connections:manage",
    "users:manage", "settings:manage",
  ],
};

const paths = (c: AppConfig, me: Me | null) => navItems(c, me).map((item) => item.path);

describe("navItems", () => {
  it("shows scripts to those who may write them, when they are on", () => {
    const on = { ...config, features: { ...config.features, scripts: true } };
    const author = { ...admin, permissions: [...admin.permissions, "scripts:manage"] };
    expect(paths(on, author)).toContain("/scripts");
    expect(paths(config, author)).not.toContain("/scripts");
    expect(paths(on, admin)).not.toContain("/scripts");
  });

  it("shows nothing when nobody is signed in", () => {
    expect(paths(config, null)).toEqual([]);
  });

  it("follows feature flags", () => {
    expect(paths(config, admin)).not.toContain("/schedules");
    const flipped = { ...config, features: { ...config.features, scheduledRefresh: true } };
    expect(paths(flipped, admin)).toContain("/schedules");
    expect(paths(flipped, admin)).not.toContain("/sql-lab");
    const lab = { ...config, features: { ...config.features, sqlLab: true } };
    expect(paths(lab, admin)).toContain("/sql-lab");
    expect(paths(lab, admin)).toContain("/lineage");
  });

  it("hides user management in single-admin mode only", () => {
    expect(paths(config, admin)).not.toContain("/users");
    expect(paths({ ...config, authMode: "full" }, admin)).toContain("/users");
  });

  it("follows permissions", () => {
    const viewer: Me = { ...admin, role: "viewer", permissions: ["dashboards:view"] };
    expect(paths(config, viewer)).toEqual(["/dashboards"]);
    expect(paths(config, { ...viewer, permissions: ["visuals:manage"] })).toEqual(["/visuals"]);
  });
});

