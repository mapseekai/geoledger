import assert from "node:assert/strict";
import test from "node:test";
import { stringifyJson } from "@geoledger/client";
import { stubConsoleClient } from "./fixtures/console-client";
import { execute, encode } from "../src/lib/operations";
import { publication, readPublication } from "../src/lib/publication";
import { requestSchema } from "../src/lib/requests";
import { featureCollection, featureQuery } from "../src/lib/feature-collection";

test("table registration uses the private business transport and validates the source", async () => {
  const source = {
    schema: "business",
    table: "roads",
    idColumn: "id",
    geometryColumn: "geom",
  };
  const request = {
    action: "registerTable",
    project: "p",
    name: "roads",
    source,
  };
  const client = stubConsoleClient({
    registerTable: async (...args: unknown[]) => {
      assert.deepEqual(args, ["p", "roads", source]);
      return {
        id: "d",
        name: "roads",
        geometryType: "line",
        coordinateDimension: 2,
        postgisTable: source,
        crs: "LOCAL:test",
      };
    },
  });
  assert.equal(requestSchema.safeParse(request).success, true);
  assert.deepEqual(await execute(client, request), {
    id: "d",
    name: "roads",
    geometryType: "line",
    coordinateDimension: 2,
    postgisTable: source,
    crs: "LOCAL:test",
    crsDefinition: "LOCAL:test",
  });
  assert.equal(
    requestSchema.safeParse({ ...request, source: { ...source, table: "" } })
      .success,
    false,
  );
});

test("BFF preserves exact revisions and immutable publication", async () => {
  const intent = publication(
    "project",
    "workspace",
    "9007199254740993",
    "message",
  );
  const restored = readPublication(JSON.stringify(intent))!;
  assert.deepEqual(restored, intent);
  assert(Object.isFrozen(restored));
  const calls: unknown[] = [];
  const client = stubConsoleClient({
    publish: async (v: unknown) => {
      calls.push(v);
      return {
        revision: 9007199254740994n,
        workspace: "workspace",
        version: 0n,
        status: "published",
        changes: 0n,
      };
    },
  });
  assert.equal(
    encode(await execute(client, restored)),
    '{"revision":"9007199254740994","workspace":"workspace","version":"0","status":"published","changes":"0"}',
  );
  await execute(client, restored);
  assert.deepEqual(calls[0], calls[1]);
  assert.equal(
    (calls[0] as { expectedWorkspaceVersion: bigint }).expectedWorkspaceVersion,
    9007199254740993n,
  );
});

test("BFF returns FeatureCollection and preserves numeric GeoJSON properties", async () => {
  const client = stubConsoleClient({
    features: async () => ({
      crs: "EPSG:4326",
      revision: 5n,
      features: [
        {
          id: "a",
          type: "Feature",
          properties: { big: 18446744073709551615n, geojson: "untouched" },
          geometry: null,
        },
      ],
    }),
  });
  const result = (await execute(client, {
    action: "features",
    project: "p",
    dataset: "d",
  })) as { type: string; features: unknown[] };
  assert.equal(result.type, "FeatureCollection");
  assert.match(stringifyJson(result.features[0]), /"big":18446744073709551615/);
  assert.match(stringifyJson(result.features[0]), /"geojson":"untouched"/);
});

test("GET and POST each validate a feature query once before dispatch", async (context) => {
  const project = "feature-query-validation-project";
  const validated = context.mock.method(TextEncoder.prototype, "encode");
  const calls = context.mock.fn(async () => ({
    crs: "EPSG:4326",
    features: [],
    revision: 5n,
    nextAfter: "z",
  }));
  const client = stubConsoleClient({ features: calls });
  const parseCount = () =>
    validated.mock.calls.filter((call) => call.arguments[0] === project).length;

  const bbox = [-1, 0, 2, 3] as const;
  const query = featureQuery(
    project,
    "d",
    new URLSearchParams({ bbox: bbox.join(","), limit: "1" }),
  );
  const get = await featureCollection(client, query);
  assert.equal(parseCount(), 1);
  assert.equal(calls.mock.callCount(), 1);

  const postQuery = {
    action: "features",
    project,
    dataset: "d",
    bbox,
    limit: 1,
  };
  const post = await execute(client, postQuery);
  assert.equal(parseCount(), 2);
  assert.equal(calls.mock.callCount(), 2);
  assert.equal(get.links[1].href.includes("revision=5"), true);
  assert.deepEqual(
    calls.mock.calls[0].arguments,
    calls.mock.calls[1].arguments,
  );
  assert.match(encode(post), /"revision":"5"/);
  await assert.rejects(
    execute(client, { ...postQuery, bbox: [-1, null, 2, 3] }),
  );
  assert.equal(calls.mock.callCount(), 2);
});
