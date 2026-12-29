import assert from "node:assert/strict";
import { test } from "node:test";
import { cn } from "./utils";

test("Mapseek type scale and foreground colors merge independently", () => {
  assert.equal(
    cn("text-body-md-medium text-primary-foreground", "text-body-md"),
    "text-primary-foreground text-body-md",
  );
  assert.equal(
    cn("text-body-sm text-muted-foreground", "text-destructive"),
    "text-body-sm text-destructive",
  );
});
