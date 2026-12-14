const API_BASE_URL = process.env.APPROVALS_API_URL || "http://127.0.0.1:8000";

async function callApprovalApi(path, { method = "GET", body, fetchImpl = fetch } = {}) {
  const token = process.env.APPROVALS_API_TOKEN;
  if (!token) throw new Error("Approval API is not configured.");

  const response = await fetchImpl(`${API_BASE_URL}/api/approvals${path}`, {
    method,
    cache: "no-store",
    headers: {
      authorization: `Bearer ${token}`,
      ...(body ? { "content-type": "application/json" } : {}),
    },
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  if (!response.ok) throw new Error(`Approval API request failed (${response.status}).`);
  return response.json();
}

export function listPendingApprovals(options) {
  return callApprovalApi("", options);
}

export function submitApprovalDecision(reviewId, decision, actor, reason, options) {
  return callApprovalApi(`/${encodeURIComponent(reviewId)}/decision`, {
    ...options,
    method: "POST",
    body: { decision, actor, reason },
  });
}
