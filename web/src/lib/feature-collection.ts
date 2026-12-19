import { GeoLedgerError } from "@geoledger/client";
import type { ConsoleClient } from "./console-client";
import { featuresRequestSchema } from "./requests";
import { featureItemsUrl } from "./feature-links";
export async function featureCollection(
  client: Pick<ConsoleClient, "features">,
  r: ReturnType<typeof featureQuery>,
) {
  const page = await client.features(r.project, r.dataset, {
    ...r,
    revision: r.revision === undefined ? undefined : BigInt(r.revision),
  });
  if (
    r.workspaceVersion !== undefined &&
    page.workspaceVersion !== BigInt(r.workspaceVersion)
  )
    throw new GeoLedgerError("conflict", "工作区已变化，请刷新后重新加载。");
  const snapshot = {
    ...r,
    revision: r.workspace ? undefined : page.revision.toString(),
    workspaceVersion: page.workspaceVersion?.toString(),
  };
  const links = [
    {
      rel: "self",
      type:
        page.crs === "EPSG:4326" ? "application/geo+json" : "application/json",
      href: featureItemsUrl(snapshot),
    },
  ];
  if (page.nextAfter)
    links.push({
      rel: "next",
      type:
        page.crs === "EPSG:4326" ? "application/geo+json" : "application/json",
      href: featureItemsUrl({ ...snapshot, after: page.nextAfter }),
    });
  return {
    type: "FeatureCollection" as const,
    crs: { type: "name", properties: { name: page.crs } },
    features: page.features,
    links,
    numberReturned: page.features.length,
    timeStamp: new Date().toISOString(),
    revision: page.revision.toString(),
    workspaceVersion: page.workspaceVersion?.toString(),
    nextAfter: page.nextAfter,
  };
}
export function featureQuery(
  project: string,
  dataset: string,
  params: URLSearchParams,
) {
  const input: Record<string, unknown> = {
    action: "features",
    project,
    dataset,
  };
  for (const [key, value] of params) {
    if (key in input || params.getAll(key).length !== 1)
      throw new GeoLedgerError("invalid_argument", "重复或不支持的查询参数。");
    if (key === "bbox") {
      const coordinates = value.split(",");
      if (coordinates.some((coordinate) => !coordinate.trim()))
        throw new GeoLedgerError("invalid_argument", "bbox 的坐标不能为空。");
      input[key] = coordinates.map(Number);
    } else {
      input[key] = key === "limit" ? Number(value) : value;
    }
  }
  return featuresRequestSchema.parse(input);
}
