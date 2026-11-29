import assert from "node:assert/strict";
import test from "node:test";
import { validateBusinessResponse } from "./console-response";

test("query pages validate and normalize the server continuation without guessing from length", () => {
  const change = {
    cursor: "dataset/key/1",
    dataset: "dataset",
    featureId: "key/1",
  };
  const feature = {
    type: "Feature",
    id: "key/1",
    properties: {},
    geometry: null,
  };
  const examples = [
    {
      operation: "diff",
      page: { changes: [{ ...change, base: null, draft: null }] },
      cursor: "dataset/key/1",
    },
    {
      operation: "commit",
      page: { changes: [{ ...change, before: null, after: feature }] },
      cursor: "dataset/key/1",
    },
    {
      operation: "history",
      page: { commits: [{ revision: 9007199254740993n }] },
      cursor: 9007199254740993n,
    },
    {
      operation: "audit",
      page: { events: [{ id: 9007199254740993n }] },
      cursor: 9007199254740993n,
    },
  ];
  for (const { operation, page, cursor } of examples) {
    assert.deepEqual(
      validateBusinessResponse(operation, { ...page, nextAfter: cursor }),
      { ...page, nextAfter: cursor },
    );
    assert.deepEqual(
      validateBusinessResponse(operation, { ...page, nextAfter: null }),
      page,
    );
    assert.throws(
      () => validateBusinessResponse(operation, page),
      /Invalid business response/,
    );
    assert.throws(
      () => validateBusinessResponse(operation, { ...page, nextAfter: 2 }),
      /Invalid business response/,
    );
    assert.throws(
      () => validateBusinessResponse(operation, []),
      /Invalid business response/,
    );
  }
});
