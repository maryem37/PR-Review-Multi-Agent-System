import { revalidatePath } from "next/cache";

import { listPendingApprovals, submitApprovalDecision } from "./api.mjs";

export default async function ApprovalPage() {
  async function recordDecision(formData) {
    "use server";
    await submitApprovalDecision(
      formData.get("review_id"),
      formData.get("decision"),
      formData.get("actor"),
      formData.get("reason"),
    );
    revalidatePath("/approvals");
  }

  let approvals;
  try {
    approvals = await listPendingApprovals();
  } catch {
    return (
      <main>
        <h1>Approval queue</h1>
        <p role="alert">The approval queue is currently unavailable.</p>
      </main>
    );
  }

  return (
    <main>
      <h1>Approval queue</h1>
      {approvals.length === 0 ? <p>No reviews need approval.</p> : null}
      <ul>
        {approvals.map((approval) => (
          <li key={approval.review_id}>
            <article>
              <h2>
                {approval.repository} #{approval.pull_request_number}
              </h2>
              <p>Review: {approval.review_id}</p>
              <p>Global confidence: {approval.global_confidence}</p>
              <ul>
                {approval.findings.map((finding, index) => (
                  <li key={`${finding.category || "finding"}-${index}`}>
                    <strong>{finding.severity}</strong> {finding.category}: {finding.rationale}
                  </li>
                ))}
              </ul>
              <form action={recordDecision}>
                <input type="hidden" name="review_id" value={approval.review_id} />
                <label>
                  Actor
                  <input name="actor" required />
                </label>
                <label>
                  Reason
                  <textarea name="reason" required />
                </label>
                <button name="decision" value="approved">Approve</button>
                <button name="decision" value="rejected">Reject</button>
              </form>
            </article>
          </li>
        ))}
      </ul>
    </main>
  );
}
