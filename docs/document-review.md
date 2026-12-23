# Optional document review

RAG Core normally makes a document searchable after its ingestion job commits.
Document review is **off by default**; upgrading does not alter existing
documents, permissions or vector indexes.

To opt in for a given installation, stop its API, take the documented private
backup, add `"document_review_required": true` to the private configuration, then
restart on the new version. An additive versioned SQLite table records this
explicit opt-in; it never re-embeds, copies or modifies existing content. Every
existing and future committed document without a review record is **pending**.
Plan for zero searchable documents until the owner approves them individually.

| Review state | Search or generation | Workspace capability | Owner |
| --- | --- | --- | --- |
| Pending | Excluded | Cannot list or read the document or its chunks | May inspect and approve or revoke |
| Approved | Eligible, subject to relevance | May list the document and read content/chunks | May review and revoke |
| Revoked | Excluded | Cannot list or read the document or its chunks | May inspect or explicitly approve again |

Upload/job routes keep their existing behavior. A capability can still upload
and inspect its workspace's ingestion status, including job metadata for
pending content. It cannot change approval state. This is a review gate for
retrieval and content reads, not a hint filter or a separate ingestion role.
A workspace capability still authorizes the entire approved workspace; it is
not a per-user identity.

The owner can inspect a document through the existing document list, raw content
and chunk endpoints. The owner list adds `review_state` only in review mode.
Set review state with an owner-authenticated request:

```text
PUT /workspaces/{workspace_id}/documents/{document_id}/review
Content-Type: application/json

{"state":"approved"}
```

Use `"revoked"` to withdraw a document. Only committed documents can be reviewed.
Repeated identical requests are idempotent. The audit stream records only the
fixed action name and workspace metadata, never document contents or reviewer
notes. Approving another workspace's identical document does not affect yours.

Both ranking branches are restricted before candidate selection: BM25 receives
only approved chunks and Qdrant receives only approved document IDs. The text
supplied to any explicitly enabled generator comes from that filtered result,
not from the owner's unrestricted preview route. Revocation blocks subsequent
reads and searches; it cannot recall evidence a request already selected or
sent to a provider, or copies users already downloaded. Revocation is not data
erasure: source bytes and embeddings remain in private storage.

Keep the setting enabled for this state directory. A newer API or backup
restore refuses a reviewed database with the flag off, including a reviewed
database that has no approvals. Preserve configuration and backups privately.
A legacy backup restored into a review-enabled installation starts pending.
Older binaries do not enforce this feature; do not serve reviewed data from
one. There is no automatic downgrade or bulk approval.
