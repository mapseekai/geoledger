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

test("projected and geographic XY overlays fit points, lines and polygons without reversing X", () => {
  for (const [x, y] of [
    [500000, 3500000],
    [100, 180],
    [104, 30],
  ]) {
    const ring = [
      [x, y],
      [x + 2, y],
      [x + 2, y + 1],
      [x, y],
    ];
    const [[left], [right], [path], [ringPath]] = previewShapes(
      [
        { type: "Point", coordinates: ring[0] },
        { type: "Point", coordinates: ring[1] },
        { type: "LineString", coordinates: ring },
        { type: "Polygon", coordinates: [ring] },
      ],
      { width: 280, height: 200, padding: 18 },
    );
    assert.deepEqual(left, { kind: "point", x: 18, y: 161 });
    assert.deepEqual(right, { kind: "point", x: 262, y: 161 });
    assert.deepEqual(path, {
      kind: "path",
      d: "M18 161 L262 161 L262 39 L18 161",
      closed: false,
    });
    assert.deepEqual(ringPath, {
      kind: "path",
      d: "M18 161 L262 161 L262 39 L18 161 Z",
      closed: true,
    });
  }
  assert.deepEqual(
    previewShapes([{ type: "Point", coordinates: [1, 2] }], {
      width: 280,
      height: 200,
      padding: 18,
    }),
    [[{ kind: "point", x: 140, y: 100 }]],
  );
});

test("a tiny horizontal separation keeps both points finite and ordered", () => {
  const [[a], [b]] = previewShapes(
    [0, 1e-307].map((x) => ({ type: "Point", coordinates: [x, 180] })),
    { width: 280, height: 200, padding: 18 },
  );
  assert(a.kind === "point" && b.kind === "point");
  assert(18 <= a.x && a.x < b.x && b.x <= 262);
  assert.equal(a.y, 100);
  assert.equal(b.y, 100);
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
