import assert from "node:assert/strict";
import test from "node:test";
import { previewShapes } from "./geometry-preview";

test("geometry preview projects all versions into one viewport", () => {
  const [a, b] = previewShapes(
    [
      { type: "Point", coordinates: [104, 30] },
      {
        type: "LineString",
        coordinates: [
          [104, 30],
          [104.01, 30.01],
        ],
      },
    ],
    { width: 100, height: 100, padding: 10 },
  );
  assert(a[0].kind === "point");
  assert(b[0].kind === "path");
  assert(b[0].d.startsWith(`M${a[0].x} ${a[0].y} L`));
});

test("null, empty and non-numeric thumbnail coordinates produce no shapes", () => {
  const shapes = previewShapes(
    [
      null,
      { type: "GeometryCollection", geometries: [] },
      { type: "Point", coordinates: [0, null] },
    ],
    { width: 100, height: 100, padding: 10 },
  );
  assert.deepEqual(shapes, [[], [], []]);
});
