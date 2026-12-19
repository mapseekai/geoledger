import { z } from "zod";
const text = (bytes: number) =>
  z
    .string()
    .min(1)
    .refine((value) => new TextEncoder().encode(value).length <= bytes);
const id = text(200);
const featureId = text(256);
const revision = z
  .string()
  .regex(/^(0|[1-9][0-9]*)$/, { abort: true })
  .refine((v) => BigInt(v) <= 9223372036854775807n);
const page = {
  after: z.string().max(512).optional(),
  limit: z.number().int().min(1).max(100).optional(),
};
const project = { project: id };
const workspace = { ...project, workspace: id };
const version = { ...workspace, version: revision };
const edit = z.strictObject({
  dataset: id,
  featureId,
  feature: z.string().min(1).nullable(),
});
/** The feature query contract shared by both HTTP entry points. */
export const featuresRequestSchema = z.strictObject({
  action: z.literal("features"),
  ...project,
  dataset: id,
  ...page,
  limit: z.number().int().min(1).max(1000).optional(),
  bbox: z
    .tuple([
      z.number().finite(),
      z.number().finite(),
      z.number().finite(),
      z.number().finite(),
    ])
    .optional(),
  workspaceVersion: revision.optional(),
  workspace: id.optional(),
  revision: revision.optional(),
  featureId: featureId.optional(),
});

export const requestSchema = z.discriminatedUnion("action", [
  z.strictObject({
    action: z.literal("renameProject"),
    ...project,
    name: text(256),
  }),
  z.strictObject({
    action: z.literal("renameDataset"),
    ...project,
    dataset: id,
    name: text(256),
  }),
  z.strictObject({
    action: z.literal("deleteDataset"),
    ...project,
    dataset: id,
    confirmName: text(256),
  }),
  z.strictObject({ action: z.literal("info") }),
  z.strictObject({ action: z.literal("projects"), ...page }),
  z.strictObject({ action: z.literal("project"), ...project }),
  z.strictObject({ action: z.literal("createProject"), name: text(256) }),
  z.strictObject({ action: z.literal("datasets"), ...project, ...page }),
  z.strictObject({
    action: z.literal("createDataset"),
    ...project,
    name: text(256),
    geometryType: z.enum(["point", "line", "polygon"]),
    coordinateDimension: z.union([z.literal(2), z.literal(3)]).default(2),
    crs: text(16384).default("EPSG:4326"),
  }),
  z.strictObject({
    action: z.literal("registerTable"),
    ...project,
    name: text(256),
    source: z.strictObject({
      schema: text(63),
      table: text(63),
      idColumn: text(63),
      geometryColumn: text(63),
    }),
  }),
  z.strictObject({ action: z.literal("workspaces"), ...project, ...page }),
  z.strictObject({ action: z.literal("createWorkspace"), ...project }),
  z.strictObject({ action: z.literal("workspace"), ...workspace }),
  z.strictObject({
    action: z.literal("workspaceSummary"),
    ...workspace,
  }),
  z.strictObject({
    action: z.literal("commitSummary"),
    ...project,
    revision,
  }),
  featuresRequestSchema,
  z.strictObject({
    action: z.literal("save"),
    ...version,
    edits: z.array(edit).min(1).max(100),
  }),
  z.strictObject({
    action: z.literal("publish"),
    ...version,
    requestId: z.uuid(),
    message: text(2048),
  }),
  z.strictObject({ action: z.literal("diff"), ...workspace, ...page }),
  z.strictObject({ action: z.literal("conflicts"), ...workspace, ...page }),
  z.strictObject({
    action: z.literal("resolve"),
    ...version,
    head: revision,
    edits: z.array(edit).max(100),
  }),
  z.strictObject({
    action: z.literal("rebase"),
    ...version,
    head: revision,
    edits: z.array(edit).max(100),
  }),
  z.strictObject({ action: z.literal("discard"), ...version }),
  z.strictObject({
    action: z.literal("history"),
    ...project,
    after: revision.optional(),
    limit: page.limit,
  }),
  z.strictObject({
    action: z.literal("commit"),
    ...project,
    revision,
    ...page,
  }),
  z.strictObject({ action: z.literal("restore"), ...project, revision }),
  z.strictObject({
    action: z.literal("audit"),
    ...project,
    after: revision.optional(),
    limit: page.limit,
  }),
  z.strictObject({
    action: z.literal("setMember"),
    ...project,
    currentPassword: text(1024),
    subject: text(128),
    role: z.enum(["owner", "editor", "viewer"]),
  }),
  z.strictObject({ action: z.literal("members"), ...project, ...page }),
  z.strictObject({
    action: z.literal("removeMember"),
    ...project,
    subject: text(128),
    currentPassword: text(1024),
  }),
  z.strictObject({
    action: z.literal("archiveProject"),
    ...project,
    archived: z.boolean(),
  }),
  z.strictObject({
    action: z.literal("deleteProject"),
    ...project,
    confirmName: text(256),
  }),
]);
