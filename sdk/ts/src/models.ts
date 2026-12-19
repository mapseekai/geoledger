import { parse } from "lossless-json";
export type Json =
  null | boolean | string | number | bigint | Json[] | { [key: string]: Json };
export interface Feature {
  type: "Feature";
  id: string;
  properties: { [key: string]: Json };
  geometry: Json;
}
/** Parse JSON without silently rounding integral properties. */
export function parseJson(raw: string): Json {
  return parse(raw, undefined, (token) => {
    const match = /^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(token);
    if (!match) throw new Error("invalid JSON number");
    const digits = (match[2] + (match[3] ?? "")).replace(/^0+/, "");
    if (!digits) return token.startsWith("-") ? -0 : 0;
    const number = Number(token);
    if (!Number.isFinite(number) || number === 0)
      throw new Error("JSON number outside finite binary64 range");
    const scale = Number(match[4] ?? 0) - (match[3]?.length ?? 0);
    let integer: string | undefined;
    if (scale >= 0 && digits.length + scale <= 310)
      integer = digits + "0".repeat(scale);
    else if (
      scale < 0 &&
      -scale < digits.length &&
      digits
        .slice(scale)
        .split("")
        .every((c) => c === "0")
    )
      integer = digits.slice(0, scale);
    if (integer !== undefined) {
      const exact = BigInt((match[1] || "") + integer);
      return exact >= -9007199254740991n && exact <= 9007199254740991n
        ? Number(exact)
        : exact;
    }
    if (Math.abs(number) >= 2 ** 53)
      throw new Error("fractional JSON number cannot be represented safely");
    return number;
  }) as Json;
}

export interface ServerInfo {
  platformAdmin: boolean;
  version: string;
  backend: string;
  formatVersion: number;
  maxRequestBytes: number;
  maxFeatureBytes: number;
}

export interface Project {
  id: string;
  name: string;
  head: bigint;
  role: string;
  /** `active`, `archived` (read-only) or `deleted`. */
  state: string;
}

export interface Member {
  subject: string;
  role: string;
}

export type GeometryType = "point" | "line" | "polygon";

export interface PostgisTable {
  schema: string;
  table: string;
  idColumn: string;
  geometryColumn: string;
}
export interface Dataset {
  postgisTable?: PostgisTable;
  geometryType: GeometryType;
  coordinateDimension: 2 | 3;
  crs: string;
  id: string;
  name: string;
}

export interface WorkspaceInfo {
  id: string;
  baseRevision: bigint;
  version: bigint;
  status: string;
}

export interface SaveResult {
  warnings: string[];
  version: bigint;
  changes: bigint;
}

export interface DiscardResult {
  version: bigint;
  status: string;
}

export interface FeaturePage {
  crs: string;
  features: Feature[];
  revision: bigint;
  workspaceVersion?: bigint;
  /** Absent on the final page; pass the opaque value back unchanged. */
  nextAfter?: string;
}

export interface SchemaField {
  name: string;
  type: string;
  nullable: boolean;
  editable: boolean;
}
export interface DatasetSchema {
  revision: bigint;
  workspaceVersion?: bigint;
  fields: SchemaField[];
}
export interface SchemaQuery {
  revision?: bigint;
  workspace?: string;
}
export interface AddField {
  name: string;
  type: "string" | "number" | "integer" | "boolean" | "json";
}
export interface SchemaEdit {
  dataset: string;
  add?: readonly AddField[];
  drop?: readonly string[];
}
export interface SchemaChange {
  dataset: string;
  before: SchemaField[];
  after: SchemaField[];
}

export interface Change {
  cursor: string;
  dataset: string;
  featureId: string;
  base: Feature | null;
  draft: Feature | null;
  before: Feature | null;
  after: Feature | null;
}

export interface Diff {
  schemaChanges: SchemaChange[];
  baseRevision: bigint;
  version: bigint;
  changes: Change[];
  /** Absent at the current read snapshot end; pass back unchanged. */
  nextAfter?: string;
}

export interface Conflict {
  cursor: string;
  dataset: string;
  featureId: string;
  fields: string[];
  base: Feature | null;
  current: Feature | null;
  draft: Feature | null;
  reason: string;
  resolvedAgainstRevision?: bigint;
}

export interface Conflicts {
  head: bigint;
  version: bigint;
  total: bigint;
  /** Opaque continuation position; truncated indicates whether more conflicts remain. */
  nextAfter?: string;
  truncated: boolean;
  conflicts: Conflict[];
}

export interface Commit {
  revision: bigint;
  subject: string;
  message: string;
  createdAt: string;
  sourceWorkspace: string;
  sourceBaseRevision: bigint;
}
/** Commits are ordered by ascending revision. Later requests may see new publications. */
export interface HistoryPage {
  commits: Commit[];
  /** Absent at the current read snapshot end. */
  nextAfter?: bigint;
}
export interface CommitChanges {
  schemaChanges: SchemaChange[];
  revision: bigint;
  changes: Change[];
  /** Absent at the current read snapshot end; pass back unchanged. */
  nextAfter?: string;
}

export interface AuditEvent {
  id: bigint;
  subject: string;
  action: string;
  detail: Json;
  createdAt: string;
}

export interface AuditPage {
  events: AuditEvent[];
  nextAfter?: bigint;
}

export interface PublicationResult {
  revision: bigint;
  workspace: string;
  version: bigint;
  status: string;
  changes: bigint;
}

export interface ResolutionResult {
  head: bigint;
  version: bigint;
  remainingConflicts: bigint;
}

export interface RebaseResult {
  baseRevision: bigint;
  version: bigint;
  changes: bigint;
}

/** Cursor page: after is opaque and must be returned unchanged; limit bounds one request. */
export interface Page {
  after?: string;
  limit?: number;
}
export interface FeatureQuery extends Page {
  workspace?: string;
  revision?: bigint;
  featureId?: string;
  bbox?: number[];
}
export interface Edit {
  dataset: string;
  featureId: string;
  feature: Feature | string | null;
}
export interface Publication {
  readonly project: string;
  readonly workspace: string;
  readonly expectedWorkspaceVersion: bigint;
  readonly requestId: string;
  readonly message: string;
}

export type ChangeCounts = { added: bigint; deleted: bigint; modified: bigint };
export type ChangeSummary = {
  schemaChanges: SchemaChange[];
  total: ChangeCounts;
  datasets: (ChangeCounts & { id: string; name: string })[];
  version?: bigint;
  revision?: bigint;
};
