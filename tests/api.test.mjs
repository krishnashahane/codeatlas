import test from "node:test";
import assert from "node:assert/strict";
import { errorMessage, uploadGithubUrl } from "../src/api.js";

test("API errors are always shown as readable text", () => {
  assert.equal(errorMessage("Too large."), "Too large.");
  assert.equal(errorMessage([{ msg: "Input should be a valid URL" }]), "Input should be a valid URL");
  assert.match(errorMessage(undefined), /backend is running/);
});

test("an unreachable backend gives a helpful message", async (t) => {
  t.mock.method(globalThis, "fetch", async () => {
    throw new TypeError("Failed to fetch");
  });
  await assert.rejects(uploadGithubUrl("https://github.com/a/b"), /Could not reach/);
});
