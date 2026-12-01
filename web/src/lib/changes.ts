import { stringify } from "lossless-json";
import { parseLosslessJson } from "./conflicts";

type JsonObject = Record<string, unknown>;
export type ChangeFeature = JsonObject & {
  properties?: JsonObject | null;
  geometry?: unknown;
};
export type ChangeKind = "added" | "modified" | "deleted" | "absent";
export type ParsedChange = {
  cursor: string;
  dataset: string;
  featureId: string;
  kind: ChangeKind;
  before: ChangeFeature | null;
  after: ChangeFeature | null;
};
/** Workspace diffs carry base/draft; published commits carry before/after. */
export function parseChange(cursor: string, raw: string): ParsedChange {
  const value = parseLosslessJson(raw) as JsonObject | null;
  if (
    !value ||
    typeof value.dataset !== "string" ||
    typeof value.featureId !== "string"
  )
    throw new Error("要素变更格式无效。");
  const workspaceDiff = Object.hasOwn(value, "base");
  const before = (workspaceDiff ? value.base : value.before) as
    ChangeFeature | null | undefined;
  const after = (workspaceDiff ? value.draft : value.after) as
    ChangeFeature | null | undefined;
  if (before === undefined || after === undefined)
    throw new Error("要素变更缺少对比数据。");
  const kind =
    before === null
      ? after === null
        ? "absent"
        : "added"
      : after === null
        ? "deleted"
        : "modified";
  return {
    cursor,
    dataset: value.dataset,
    featureId: value.featureId,
    kind,
    before,
    after,
  };
}
export type DiffRow = {
  key: string;
  label: string;
  before?: unknown;
  after?: unknown;
  hasBefore: boolean;
  hasAfter: boolean;
  changed: boolean;
  geometry: boolean;
};
function props(feature: ChangeFeature | null): JsonObject {
  return feature?.properties && typeof feature.properties === "object"
    ? feature.properties
    : {};
}
export function diffRows(change: ParsedChange): DiffRow[] {
  const keys: string[] = [];
  for (const source of [props(change.before), props(change.after)])
    for (const key of Object.keys(source))
      if (!keys.includes(key)) keys.push(key);
  const same = (a: unknown, b: unknown) => stringify(a) === stringify(b);
  const geometry: DiffRow = {
    key: "\0geometry",
    label: "几何",
    before: change.before?.geometry,
    after: change.after?.geometry,
    hasBefore: !!change.before,
    hasAfter: !!change.after,
    changed:
      !!change.before !== !!change.after ||
      !same(change.before?.geometry, change.after?.geometry),
    geometry: true,
  };
  return [
    geometry,
    ...keys.map((key) => {
      const b = props(change.before),
        a = props(change.after);
      const hasBefore = Object.hasOwn(b, key),
        hasAfter = Object.hasOwn(a, key);
      return {
        key,
        label: key,
        before: b[key],
        after: a[key],
        hasBefore,
        hasAfter,
        changed: hasBefore !== hasAfter || !same(b[key], a[key]),
        geometry: false,
      };
    }),
  ];
}
/** A readable feature label: the name-like property when present. */
export function featureName(
  feature: { properties?: JsonObject | null } | null | undefined,
): string | undefined {
  const p = feature?.properties;
  if (!p || typeof p !== "object") return;
  for (const key of [
    "name",
    "名称",
    "title",
    "label",
    "NAME",
    "Name",
    "code",
  ]) {
    const value = p[key];
    if (typeof value === "string" && value.trim()) return value;
  }
}
