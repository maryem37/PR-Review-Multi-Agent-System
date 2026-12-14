import assert from "node:assert/strict";
import test from "node:test";

import { listPendingApprovals, submitApprovalDecision } from "../../app/approvals/api.mjs";

test("lists approvals with the server token and no network", async () => {
  const originalToken = process.env.APPROVALS_API_TOKEN;
  process.env.APPROVALS_API_TOKEN = "test-token";
  let request;
  try {
    const result = await listPendingApprovals({
      fetchImpl: async (url, options) => {
        request = { url, options };
        return { ok: true, json: async () => [] };
      },
    });
    assert.deepEqual(result, []);
    assert.equal(request.options.headers.authorization, "Bearer test-token");
    assert.equal(request.options.cache, "no-store");
  } finally {
    if (originalToken === undefined) delete process.env.APPROVALS_API_TOKEN;
    else process.env.APPROVALS_API_TOKEN = originalToken;
  }
});

test("posts actor, decision, and required reason", async () => {
  const originalToken = process.env.APPROVALS_API_TOKEN;
  process.env.APPROVALS_API_TOKEN = "test-token";
  let request;
  try {
    await submitApprovalDecision("review/42", "approved", "reviewer", "checked", {
      fetchImpl: async (url, options) => {
        request = { url, options };
        return { ok: true, json: async () => ({ status: "approved" }) };
      },
    });
    assert.match(request.url, /review%2F42\/decision$/);
    assert.deepEqual(JSON.parse(request.options.body), {
      decision: "approved",
      actor: "reviewer",
      reason: "checked",
    });
    assert.equal(request.options.headers.authorization, "Bearer test-token");
  } finally {
    if (originalToken === undefined) delete process.env.APPROVALS_API_TOKEN;
    else process.env.APPROVALS_API_TOKEN = originalToken;
  }
});

test("refuses API calls when the server token is unset", async () => {
  const originalToken = process.env.APPROVALS_API_TOKEN;
  delete process.env.APPROVALS_API_TOKEN;
  let called = false;
  try {
    await assert.rejects(
      listPendingApprovals({ fetchImpl: async () => { called = true; } }),
      /not configured/,
    );
    assert.equal(called, false);
  } finally {
    if (originalToken !== undefined) process.env.APPROVALS_API_TOKEN = originalToken;
  }
});
