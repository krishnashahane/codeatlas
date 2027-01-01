import test from "node:test";
import assert from "node:assert/strict";
import { fitTransform } from "../src/utils/graphHelpers.js";

test("the initial view contains every node", () => {
  const size = { width: 800, height: 600 };
  const nodes = [{ x: -3000, y: 50 }, { x: 4000, y: -900 }, { x: 10, y: 2500 }];
  const transform = fitTransform(nodes, size);
  for (const node of nodes) {
    const [x, y] = transform.apply([node.x, node.y]);
    assert.ok(x >= 0 && x <= size.width, `x=${x}`);
    assert.ok(y >= 0 && y <= size.height, `y=${y}`);
  }
});

test("a single node is centred without magnification", () => {
  const transform = fitTransform([{ x: 5, y: 5 }], { width: 800, height: 600 });
  assert.equal(transform.k, 1);
  assert.deepEqual(transform.apply([5, 5]), [400, 300]);
});
