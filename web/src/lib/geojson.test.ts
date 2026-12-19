import assert from "node:assert/strict";
import test from "node:test";
import { featureText, pretty } from "./geojson";

test("feature editing and display preserve uint64, exponent tokens and user field names", () => {
  const input =
    '{"type":"Feature","properties":{"exact":18446744073709551615,"geojson":"keep","detail_json":"keep","exponent":1.00000000000000001e18},"geometry":null}';
  const edited = featureText(pretty(input), "a");
  assert.match(edited, /18446744073709551615/);
  assert.match(edited, /1.00000000000000001e18/);
  assert.match(edited, /"id":"a"/);
  assert.throws(() => featureText('{"type":"Feature","id":"other"}', "a"));
  assert.throws(() => featureText("null", "a"));
});
