import {
  credentials,
  InterceptingCall,
  Interceptor,
  ServiceError,
} from "@grpc/grpc-js";
import { once } from "node:events";
import { randomUUID } from "node:crypto";
import { isIP } from "node:net";
import { stringify } from "lossless-json";
import * as wire from "./_internal/geoledger/v1/geoledger";
import * as model from "./models";
import * as convert from "./_internal/convert";
export type {
  Json,
  Feature,
  Project,
  Member,
  Dataset,
  GeometryType,
  WorkspaceInfo,
  ServerInfo,
  SaveResult,
  DiscardResult,
  FeaturePage,
  SchemaField,
  DatasetSchema,
  SchemaQuery,
  AddField,
  SchemaEdit,
  SchemaChange,
  Change,
  ChangeCounts,
  ChangeSummary,
  Diff,
  Conflict,
  Conflicts,
  Commit,
  HistoryPage,
  CommitChanges,
  AuditEvent,
  AuditPage,
  PublicationResult,
  ResolutionResult,
  RebaseResult,
  Page,
  FeatureQuery,
  Edit,
  Publication,
} from "./models";
export { parseJson } from "./models";

export class GeoLedgerError extends Error {
  constructor(
    public readonly code: string,
    message: string,
    public readonly requestId?: string,
    public readonly conflicts?: model.Conflicts,
    public readonly uncertain = false,
  ) {
    super(message);
    this.name = "GeoLedgerError";
  }
}
const invalid = (message: string) =>
  new GeoLedgerError("invalid_argument", message);
function failure(error: ServiceError): GeoLedgerError {
  const uncertain = [1, 2, 4, 8, 11, 13, 14, 15].includes(error.code);
  try {
    const raw = error.metadata.get("grpc-status-details-bin")[0];
    if (Buffer.isBuffer(raw)) {
      const envelope = wire.RpcStatus.decode(raw);
      if (envelope.code !== error.code) throw new Error("Mismatched RPC status");
      const detail = envelope.details.find(
        (d) => d.typeUrl === "type.googleapis.com/geoledger.v1.ErrorDetail",
      );
      if (detail) {
        const d = wire.ErrorDetail.decode(detail.value);
        if (!d.code.trim()) throw new Error("Missing business error code");
        return new GeoLedgerError(
          d.code,
          d.message,
          d.requestId,
          d.conflicts ? convert.decodeConflicts(d.conflicts) : undefined,
          uncertain || (d.code === "workspace_version_conflict" &&
            (error.code !== 10 || !d.message.trim() || !d.requestId.trim() || d.conflicts !== undefined)),
        );
      }
    }
  } catch {
    /* Optional malformed details must not replace the original error. */
  }
  const codes: Record<number, string> = {
    1: "cancelled",
    3: "invalid_argument",
    4: "deadline_exceeded",
    5: "not_found",
    6: "conflict",
    7: "permission_denied",
    8: "resource_exhausted",
    9: "conflict",
    10: "conflict",
    11: "resource_exhausted",
    16: "unauthenticated",
  };
  return new GeoLedgerError(
    codes[error.code] || "unavailable",
    error.details || "request failed",
    undefined,
    undefined,
    uncertain || [6, 9, 10].includes(error.code),
  );
}
export function stringifyJson(value: unknown): string {
  const validate = (v: unknown, seen: Set<object>) => {
    if (
      typeof v === "number" &&
      (!Number.isFinite(v) || (Number.isInteger(v) && !Number.isSafeInteger(v)))
    )
      throw invalid(
        "use bigint or JSON text for integers beyond Number.MAX_SAFE_INTEGER",
      );
    if (v && typeof v === "object") {
      if (seen.has(v)) throw invalid("cyclic JSON is not supported");
      seen.add(v);
      for (const child of Object.values(v)) validate(child, seen);
      seen.delete(v);
    }
  };
  validate(value, new Set());
  const encoded = stringify(value);
  if (encoded === undefined) throw invalid("JSON value required");
  return encoded;
}
// Workspace.save needs the ID before sending. Only its exact parsed string can
// skip a second parse. Direct batch edits still go through the full validator.
const checkedGeoJson = Symbol("checkedGeoJson");
function edits(items: readonly (model.Edit & { [checkedGeoJson]?: string })[]): wire.Edit[] {
  return items.map((e) => {
    if (!Object.hasOwn(e, "feature") || e.feature === undefined)
      throw invalid("edit requires an explicit feature; use null for deletion");
    let feature: wire.Feature | undefined;
    if (e.feature !== null) {
      const geojson =
        typeof e.feature === "string" ? e.feature : stringifyJson(e.feature);
      if (e[checkedGeoJson] !== geojson) {
        try {
          model.parseJson(geojson);
        } catch {
          throw invalid("invalid GeoJSON");
        }
      }
      feature = { geojson };
    }
    return { dataset: e.dataset, featureId: e.featureId, feature };
  });
}
function revision(v: bigint): string {
  if (typeof v !== "bigint" || v < 0n || v > 9223372036854775807n)
    throw invalid("revision must be a nonnegative signed-64-bit bigint");
  return v.toString();
}
const page = (p: model.Page = {}) => ({
  after: p.after ?? "",
  limit: p.limit === undefined ? undefined : String(p.limit),
});

// grpc-js skips the local timer above this limit.
const MAX_TIMEOUT_MS = 2_147_483_647;

/**
 * Owns one Node.js gRPC channel; use API Keys, never browser Sessions.
 * RPCs reject with GeoLedgerError. The constructor deadline applies to each RPC;
 * individual calls do not accept AbortSignal. Closing cancels outstanding RPCs,
 * but cancellation or timeout does not prove a write was rolled back.
 * Always close this client when its owner finishes using it.
 */
export class Client {
  #rpc: wire.GeoLedgerClient;
  #closed = false;
  /**
   * `timeoutMs` must be finite, greater than zero and at most 2,147,483,647.
   *
   * Plaintext `http://` is accepted only for loopback hosts unless `options.allowInsecure`
   * (or `GL_ALLOW_INSECURE_TRANSPORT=true`) is set: the API Key would otherwise cross
   * the network unencrypted.
   */
  constructor(
    endpoint: string,
    apiKey: string,
    timeoutMs = 30_000,
    options: ClientOptions = {},
  ) {
    let url: URL;
    try {
      url = new URL(endpoint);
    } catch {
      throw invalid("endpoint must be http(s)://host:port");
    }
    if (
      !["http:", "https:"].includes(url.protocol) ||
      !url.host ||
      url.pathname !== "/" ||
      url.search ||
      url.username ||
      url.password ||
      url.hash
    )
      throw invalid("endpoint must be http(s)://host:port");
    if (
      !/^glk_[0-9a-f]{64}$/.test(apiKey) ||
      !Number.isFinite(timeoutMs) ||
      timeoutMs <= 0
    )
      throw invalid("API Key and finite positive timeout required");
    if (timeoutMs > MAX_TIMEOUT_MS)
      throw invalid(`timeoutMs must be at most ${MAX_TIMEOUT_MS} milliseconds`);
    if (
      url.protocol === "http:" &&
      !isLoopbackHost(url.hostname) &&
      !options.allowInsecure &&
      !["1", "true", "yes"].includes(
        process.env.GL_ALLOW_INSECURE_TRANSPORT ?? "",
      )
    )
      throw invalid(
        "refusing to send credentials over plaintext http to a non-loopback host; use https or allowInsecure",
      );
    const auth: Interceptor = (options, nextCall) => {
      options.deadline = Date.now() + timeoutMs;
      return new InterceptingCall(nextCall(options), {
        start(metadata, listener, next) {
          metadata.set("authorization", `Bearer ${apiKey}`);
          next(metadata, listener);
        },
      });
    };
    this.#rpc = new wire.GeoLedgerClient(
      url.host,
      url.protocol === "https:"
        ? credentials.createSsl()
        : credentials.createInsecure(),
      {
        interceptors: [auth],
        "grpc.max_receive_message_length": -1,
        "grpc.max_send_message_length": -1,
        "grpc.enable_retries": 0,
      },
    );
  }
  /** Release the channel and cancel outstanding calls. Repeated close is safe; new calls reject. */
  close(): void {
    this.#closed = true;
    this.#rpc.close();
  }
  #call<W, T>(
    send: (cb: (error: ServiceError | null, response?: W) => void) => void,
    decode: (reply: W) => T,
    invalidMessage = "invalid data received from server",
  ): Promise<T> {
    if (this.#closed) return Promise.reject(invalid("client is closed"));
    return new Promise((resolve, reject) => {
      try {
        send((error, reply) => {
          if (error) {
            reject(failure(error));
            return;
          }
          try {
            if (reply === undefined) throw new Error();
            resolve(decode(reply));
          } catch {
            reject(
              new GeoLedgerError(
                "invalid_response",
                invalidMessage,
                undefined,
                undefined,
                true,
              ),
            );
          }
        });
      } catch (e) {
        reject(e instanceof GeoLedgerError ? e : invalid("invalid request"));
      }
    });
  }
  info(): Promise<model.ServerInfo> {
    return this.#call((cb) => this.#rpc.info({}, cb), convert.decodeServerInfo);
  }
  createProject(name: string): Promise<model.Project> {
    return this.#call(
      (cb) => this.#rpc.createProject({ name }, cb),
      convert.decodeProject,
    );
  }
  project(project: string): Promise<model.Project> {
    return this.#call(
      (cb) => this.#rpc.getProject({ project }, cb),
      convert.decodeProject,
    );
  }
  projects(p: model.Page = {}): Promise<model.Project[]> {
    return this.#call<wire.ProjectsReply, model.Project[]>(
      (cb) => this.#rpc.listProjects(page(p), cb),
      (r) => r.projects.map(convert.decodeProject),
    );
  }
  async setMember(
    project: string,
    subject: string,
    role: string,
  ): Promise<void> {
    await this.#call(
      (cb) => this.#rpc.setMember({ project, subject, role }, cb),
      (r: wire.OkReply) => r.ok,
    );
  }
  /** Active members ordered by subject. */
  members(project: string, p: model.Page = {}): Promise<model.Member[]> {
    return this.#call<wire.MembersReply, model.Member[]>(
      (cb) => this.#rpc.listMembers({ project, ...page(p) }, cb),
      (r) => r.members.map(convert.decodeMember),
    );
  }
  /** Remove a member (owners/administrators) or leave when `subject` is the caller. */
  async removeMember(project: string, subject: string): Promise<void> {
    await this.#call(
      (cb) => this.#rpc.removeMember({ project, subject }, cb),
      (r: wire.OkReply) => r.ok,
    );
  }
  /** Archive (read-only) or reactivate a project. */
  archiveProject(project: string, archived = true): Promise<model.Project> {
    return this.#call(
      (cb) => this.#rpc.archiveProject({ project, archived }, cb),
      convert.decodeProject,
    );
  }
  /** Delete all project data and retain its audit tombstone; `confirmName` must equal its name. */
  async deleteProject(project: string, confirmName: string): Promise<void> {
    await this.#call(
      (cb) => this.#rpc.deleteProject({ project, confirmName }, cb),
      (r: wire.OkReply) => r.ok,
    );
  }
  renameProject(project: string, name: string): Promise<model.Project> {
    return this.#call(
      (cb) => this.#rpc.renameProject({ project, name }, cb),
      convert.decodeProject,
    );
  }
  renameDataset(
    project: string,
    dataset: string,
    name: string,
  ): Promise<model.Dataset> {
    return this.#call(
      (cb) => this.#rpc.renameDataset({ project, dataset, name }, cb),
      convert.decodeDataset,
    );
  }
  async deleteDataset(
    project: string,
    dataset: string,
    confirmName: string,
  ): Promise<void> {
    await this.#call(
      (cb) => this.#rpc.deleteDataset({ project, dataset, confirmName }, cb),
      () => undefined,
    );
  }
  createDataset(
    project: string,
    name: string,
    geometryType: model.GeometryType,
    coordinateDimension: 2 | 3 = 2,
    crs = "EPSG:4326",
  ): Promise<model.Dataset> {
    return this.#call(
      (cb) =>
        this.#rpc.createDataset(
          { project, name, geometryType, coordinateDimension, crs },
          cb,
        ),
      convert.decodeDataset,
    );
  }
  /** Register an existing PostGIS table, creating its initial published revision. */
  registerTable(
    project: string,
    name: string,
    postgisTable: model.PostgisTable,
  ): Promise<model.Dataset> {
    return this.#call(
      (cb) =>
        this.#rpc.createDataset(
          {
            project,
            name,
            geometryType: "",
            coordinateDimension: 0,
            postgisTable,
            crs: "",
          },
          cb,
        ),
      convert.decodeDataset,
    );
  }
  datasets(project: string, p: model.Page = {}): Promise<model.Dataset[]> {
    return this.#call<wire.DatasetsReply, model.Dataset[]>(
      (cb) => this.#rpc.listDatasets({ project, ...page(p) }, cb),
      (r) => r.datasets.map(convert.decodeDataset),
    );
  }
  async createWorkspace(project: string): Promise<Workspace> {
    const info = await this.#call(
      (cb) => this.#rpc.createWorkspace({ project }, cb),
      convert.decodeWorkspaceInfo,
    );
    return new Workspace(this, project, info);
  }
  async workspace(project: string, workspace: string): Promise<Workspace> {
    const info = await this.workspaceInfo(project, workspace);
    return new Workspace(this, project, info);
  }
  workspaceInfo(
    project: string,
    workspace: string,
  ): Promise<model.WorkspaceInfo> {
    return this.#call(
      (cb) => this.#rpc.getWorkspace({ project, workspace }, cb),
      convert.decodeWorkspaceInfo,
    );
  }
  workspaces(
    project: string,
    p: model.Page = {},
  ): Promise<model.WorkspaceInfo[]> {
    return this.#call<wire.WorkspacesReply, model.WorkspaceInfo[]>(
      (cb) => this.#rpc.listWorkspaces({ project, ...page(p) }, cb),
      (r) => r.workspaces.map(convert.decodeWorkspaceInfo),
    );
  }
  /**
   * Read one page. Pass nextAfter back unchanged; absence means the final page.
   * Pin revision for a multi-page published snapshot. Feature properties preserve
   * integer precision (bigint where necessary); stringifyJson serializes them safely.
   */
  features(
    project: string,
    dataset: string,
    q: model.FeatureQuery = {},
  ): Promise<model.FeaturePage> {
    return this.#call<wire.FeaturesReply, model.FeaturePage>((cb) => {
      const stream = this.#rpc.featuresStream({
        project,
        dataset,
        ...page(q),
        workspace: q.workspace,
        revision: q.revision === undefined ? undefined : revision(q.revision),
        featureId: q.featureId,
        bbox: q.bbox ?? [],
      });
      const chunks: Buffer[] = [];
      let failed = false;
      let expected: bigint | undefined;
      let received = 0n;
      stream.on("data", (chunk: wire.DataChunk) => {
        if (failed) return;
        try {
          if (expected === undefined) expected = BigInt(chunk.totalBytes);
          else if (chunk.totalBytes !== "0") throw new Error();
          received += BigInt(chunk.data.length);
          if (received > expected) throw new Error();
          chunks.push(chunk.data);
        } catch {
          failed = true;
          cb({
            code: 13,
            details: "invalid streamed response",
          } as ServiceError);
          stream.cancel();
        }
      });
      stream.on("error", (error: ServiceError) => {
        failed = true;
        cb(error);
      });
      stream.on("end", () => {
        if (failed) return;
        try {
          if (expected === undefined || received !== expected)
            throw new Error();
          cb(null, wire.FeaturesReply.decode(Buffer.concat(chunks)));
        } catch {
          cb({
            code: 13,
            details: "invalid streamed response",
          } as ServiceError);
        }
      });
    }, convert.decodeFeaturePage);
  }

  schema(
    project: string,
    dataset: string,
    q: model.SchemaQuery = {},
  ): Promise<model.DatasetSchema> {
    if (q.workspace !== undefined && q.revision !== undefined)
      return Promise.reject(
        invalid("schema query cannot combine workspace and revision"),
      );
    return this.#call(
      (cb) => this.#rpc.schema({
        project,
        dataset,
        workspace: q.workspace,
        revision: q.revision === undefined ? undefined : revision(q.revision),
      }, cb),
      convert.decodeDatasetSchema,
    );
  }

  workspaceSummary(
    project: string,
    workspace: string,
  ): Promise<model.ChangeSummary> {
    return this.#call(
      (cb) => this.#rpc.workspaceSummary({ project, workspace }, cb),
      convert.decodeChangeSummary,
    );
  }
  commitSummary(
    project: string,
    version: bigint,
  ): Promise<model.ChangeSummary> {
    return this.#call(
      (cb) =>
        this.#rpc.commitSummary({ project, revision: revision(version) }, cb),
      convert.decodeChangeSummary,
    );
  }
  history(project: string, after = 0n, limit = 100): Promise<model.HistoryPage> {
    return this.#call(
      (cb) =>
        this.#rpc.history(
          { project, after: revision(after), limit: String(limit) },
          cb,
        ),
      convert.decodeHistoryPage,
    );
  }
  commit(
    project: string,
    version: bigint,
    p: model.Page = {},
  ): Promise<model.CommitChanges> {
    return this.#call(
      (cb) =>
        this.#rpc.commit(
          { project, revision: revision(version), ...page(p) },
          cb,
        ),
      convert.decodeCommitChanges,
    );
  }
  audit(project: string, after = 0n, limit = 100): Promise<model.AuditPage> {
    return this.#call(
      (cb) =>
        this.#rpc.audit(
          { project, after: revision(after), limit: String(limit) },
          cb,
        ),
      convert.decodeAuditPage,
    );
  }
  /**
   * Publish exactly this intent. After an uncertain failure retry the same requestId,
   * version and message; creating a new intent can duplicate a completed operation.
   * Prefer Workspace.publish when the SDK should retain that retry state for you.
   */
  publish(intent: model.Publication): Promise<model.PublicationResult> {
    const expectedVersion = intent.expectedWorkspaceVersion;
    const workspace = intent.workspace;
    return this.#call(
      (cb) =>
        this.#rpc.publish(
          {
            ...intent,
            expectedWorkspaceVersion: revision(intent.expectedWorkspaceVersion),
          },
          cb,
        ),
      (reply: wire.PublishReply) => {
        const result = convert.decodePublicationResult(reply);
        if (result.workspace !== workspace || result.status !== "published" ||
          result.revision <= 0n || expectedVersion < 0n || expectedVersion >= 9223372036854775807n ||
          result.version !== expectedVersion + 1n || result.changes < 0n)
          throw new Error("Invalid publication receipt");
        return result;
      },
    );
  }
  async restore(project: string, version: bigint): Promise<Workspace> {
    const info = await this.#call(
      (cb) => this.#rpc.restore({ project, revision: revision(version) }, cb),
      convert.decodeWorkspaceInfo,
    );
    return new Workspace(this, project, info);
  }
  save(
    project: string,
    workspace: string,
    version: bigint,
    items: readonly model.Edit[],
    schemaEdits?: readonly model.SchemaEdit[],
  ): Promise<model.SaveResult> {
    return this.#call<wire.SaveReply, model.SaveResult>((cb) => {
      const request = {
        project,
        workspace,
        expectedWorkspaceVersion: revision(version),
        edits: edits(items),
        schemaEdits: schemaEdits === undefined ? undefined : {
          edits: schemaEdits.map((change) => ({
            dataset: change.dataset,
            add: [...(change.add ?? [])],
            drop: [...(change.drop ?? [])],
          })),
        },
      };
      const bytes = wire.SaveRequest.encode(request).finish();
      if (bytes.length <= 64 * 1024) {
        this.#rpc.save(request, cb);
        return;
      }
      const stream = this.#rpc.saveStream(cb);
      // Respect HTTP/2 backpressure and stop producing chunks after cancellation.
      void (async () => {
        for (let offset = 0; offset < bytes.length; offset += 64 * 1024) {
          if (
            !stream.write({
              data: Buffer.from(bytes.subarray(offset, offset + 64 * 1024)),
              totalBytes: offset === 0 ? String(bytes.length) : "0",
            })
          )
            await once(stream, "drain");
        }
        stream.end();
      })().catch(() => stream.cancel());
    }, (reply) => {
      const result = convert.decodeSaveResult(reply);
      if (result.version !== version + 1n || result.version > 9223372036854775807n || result.changes < 0n) {
        throw new Error("invalid save result");
      }
      return result;
    }, "invalid save response; refresh the workspace before retrying");
  }

  diff(
    project: string,
    workspace: string,
    p: model.Page = {},
  ): Promise<model.Diff> {
    return this.#call(
      (cb) => this.#rpc.diff({ project, workspace, ...page(p) }, cb),
      convert.decodeDiff,
    );
  }
  conflicts(
    project: string,
    workspace: string,
    p: model.Page = {},
  ): Promise<model.Conflicts> {
    return this.#call(
      (cb) => this.#rpc.conflicts({ project, workspace, ...page(p) }, cb),
      convert.decodeConflicts,
    );
  }
  resolve(
    project: string,
    workspace: string,
    version: bigint,
    head: bigint,
    items: readonly model.Edit[],
  ): Promise<model.ResolutionResult> {
    return this.#call(
      (cb) =>
        this.#rpc.resolve(
          {
            project,
            workspace,
            expectedWorkspaceVersion: revision(version),
            expectedHead: revision(head),
            resolutions: edits(items),
          },
          cb,
        ),
      convert.decodeResolutionResult,
    );
  }
  rebase(
    project: string,
    workspace: string,
    version: bigint,
    head: bigint,
    items: readonly model.Edit[] = [],
  ): Promise<model.RebaseResult> {
    return this.#call(
      (cb) =>
        this.#rpc.rebase(
          {
            project,
            workspace,
            expectedWorkspaceVersion: revision(version),
            expectedHead: revision(head),
            resolutions: edits(items),
          },
          cb,
        ),
      convert.decodeRebaseResult,
    );
  }
  discard(
    project: string,
    workspace: string,
    version: bigint,
  ): Promise<model.DiscardResult> {
    return this.#call(
      (cb) =>
        this.#rpc.discard(
          { project, workspace, expectedWorkspaceVersion: revision(version) },
          cb,
        ),
      convert.decodeDiscardResult,
    );
  }
}
export interface ClientOptions {
  /** Permit plaintext http:// to a non-loopback host (trusted private networks only). */
  allowInsecure?: boolean;
}
/** True for `localhost` and loopback IP literals. */
export function isLoopbackHost(host: string): boolean {
  const h = host.replace(/^\[|\]$/g, "").toLowerCase();
  if (h === "localhost" || h === "::1") return true;
  if (isIP(h) === 4) return h.startsWith("127.");
  return false;
}
/** Create a channel-owning Client. The caller must close it, preferably in finally. */
export function connect(
  endpoint: string,
  apiKey: string,
  timeoutMs = 30_000,
  options: ClientOptions = {},
): Client {
  return new Client(endpoint, apiKey, timeoutMs, options);
}

/**
 * Versioned draft bound to its Client. Mutations reject overlapping operations
 * rather than queueing them. The handle does not own or close the shared client.
 * An uncertain publication retains an immutable original request and blocks edits.
 */
export class Workspace {
  #info: model.WorkspaceInfo;
  #pending: model.Publication | undefined;
  #busy = false;
  constructor(
    private readonly client: Client,
    private readonly project: string,
    info: model.WorkspaceInfo,
  ) {
    this.#info = Object.freeze({ ...info });
  }
  get id(): string {
    return this.#info.id;
  }
  get info(): Readonly<model.WorkspaceInfo> {
    return this.#info;
  }
  /**
   * Original immutable publication intent, retained after uncertain outcomes and
   * successful publication so retries remain identical. Undefined before publishing
   * or after a definitive business rejection releases the intent.
   */
  get pendingPublication(): model.Publication | undefined {
    return this.#pending;
  }
  #editable(): void {
    if (this.#pending)
      throw invalid(
        "retry the pending publication before changing this workspace",
      );
    if (this.#info.status !== "open") throw invalid("workspace is closed");
  }
  #update<
    T extends { version?: bigint; status?: string; baseRevision?: bigint },
  >(r: T): T {
    this.#info = Object.freeze({
      ...this.#info,
      ...(r.version === undefined ? {} : { version: r.version }),
      ...(r.status === undefined ? {} : { status: r.status }),
      ...(r.baseRevision === undefined ? {} : { baseRevision: r.baseRevision }),
    });
    return r;
  }
  async #exclusive<T>(fn: () => Promise<T>): Promise<T> {
    if (this.#busy)
      throw invalid(
        "workspace operation already in progress; await it before starting another",
      );
    this.#busy = true;
    try {
      return await fn();
    } finally {
      this.#busy = false;
    }
  }
  /** Reload draft metadata without clearing an unresolved publication intent. */
  async refresh(): Promise<Readonly<model.WorkspaceInfo>> {
    return this.#exclusive(async () => {
      this.#info = Object.freeze(
        await this.client.workspaceInfo(this.project, this.id),
      );
      return this.info;
    });
  }
  async save(
    dataset: string,
    feature: model.Feature | string,
  ): Promise<model.SaveResult> {
    let parsed;
    try {
      parsed = typeof feature === "string" ? model.parseJson(feature) : feature;
    } catch {
      throw invalid("invalid GeoJSON");
    }
    if (
      !parsed ||
      typeof parsed !== "object" ||
      !("id" in parsed) ||
      typeof parsed.id !== "string"
    )
      throw invalid("GeoJSON Feature requires a string id");
    const edit = { dataset, featureId: parsed.id, feature,
      ...(typeof feature === "string" ? { [checkedGeoJson]: feature } : {}),
    };
    return this.saveBatch([edit]);
  }
  delete(dataset: string, featureId: string): Promise<model.SaveResult> {
    return this.saveBatch([{ dataset, featureId, feature: null }]);
  }
  saveBatch(items: readonly model.Edit[]): Promise<model.SaveResult> {
    return this.saveChanges(items);
  }
  /** Undefined preserves schema intent; an empty array clears it relative to base. */
  saveChanges(
    items: readonly model.Edit[],
    schemaEdits?: readonly model.SchemaEdit[],
  ): Promise<model.SaveResult> {
    return this.#exclusive(async () => {
      this.#editable();
      return this.#update(
        await this.client.save(this.project, this.id, this.info.version, items, schemaEdits),
      );
    });
  }
  features(
    dataset: string,
    q: Omit<model.FeatureQuery, "workspace" | "revision"> = {},
  ): Promise<model.FeaturePage> {
    if ("workspace" in q || "revision" in q)
      return Promise.reject(
        invalid("draft queries cannot override workspace or revision"),
      );
    return this.client.features(this.project, dataset, {
      ...q,
      workspace: this.id,
    });
  }
  schema(dataset: string): Promise<model.DatasetSchema> {
    return this.client.schema(this.project, dataset, { workspace: this.id });
  }
  diff(p: model.Page = {}): Promise<model.Diff> {
    return this.client.diff(this.project, this.id, p);
  }
  conflicts(p: model.Page = {}): Promise<model.Conflicts> {
    return this.client.conflicts(this.project, this.id, p);
  }
  /**
   * Publish or retry the retained request. Retrying requires the original message;
   * uncertainty and later authentication failures keep the intent and block edits.
   * Await this operation before starting another mutation on this handle.
   */
  publish(message: string): Promise<model.PublicationResult> {
    return this.#exclusive(async () => {
      const wasPending = this.#pending !== undefined;
      if (!this.#pending) {
        this.#editable();
        this.#pending = Object.freeze({
          project: this.project,
          workspace: this.id,
          expectedWorkspaceVersion: this.info.version,
          requestId: randomUUID(),
          message,
        });
      } else if (this.#pending.message !== message)
        throw invalid(
          "retry the pending publication with the original message",
        );
      try {
        return this.#update(await this.client.publish(this.#pending));
      } catch (e) {
        if (e instanceof GeoLedgerError) {
          // An earlier unknown attempt can only be released by a permanent
          // workspace-version rejection, not a HEAD-dependent merge conflict.
          if (
            !e.uncertain &&
            (!wasPending || e.code === "workspace_version_conflict")
          )
            this.#pending = undefined;
        }
        throw e;
      }
    });
  }
  resolve(
    head: bigint,
    items: readonly model.Edit[],
  ): Promise<model.ResolutionResult> {
    return this.#exclusive(async () => {
      this.#editable();
      return this.#update(
        await this.client.resolve(
          this.project,
          this.id,
          this.info.version,
          head,
          items,
        ),
      );
    });
  }
  rebase(
    head: bigint,
    items: readonly model.Edit[] = [],
  ): Promise<model.RebaseResult> {
    return this.#exclusive(async () => {
      this.#editable();
      return this.#update(
        await this.client.rebase(
          this.project,
          this.id,
          this.info.version,
          head,
          items,
        ),
      );
    });
  }
  /** Discard an editable draft. An unresolved publication must be settled first. */
  discard(): Promise<model.DiscardResult> {
    return this.#exclusive(async () => {
      this.#editable();
      return this.#update(
        await this.client.discard(this.project, this.id, this.info.version),
      );
    });
  }
}
