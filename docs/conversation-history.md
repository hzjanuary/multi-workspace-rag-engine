# Optional conversation history API

By default RAG Core stores neither prompts nor answers as conversation turns.
Set `"conversation_retention_days": 1` through `30` in the private operator
configuration and restart to allow **explicit** history writes. The default
`0` disables the history API. Neither `/search` nor `/ask` creates, writes, reads,
or sends conversation state. A client must decide what to save and obtain
whatever consent its application requires. Enabling storage does not enable
generation or attach a bot.

The normal `Authorization: Bearer` workspace capability or installation owner
token is required. A workspace capability is shared authorization, not a person
or account. Access to each conversation additionally requires its own independent
random `X-RAG-Conversation-Token`. Only a hash is stored. The secret is returned
once, on creation, and never in read or append responses. Clients must keep it
private and must not put it in URLs or logs. There is no workspace-wide history
listing or owner endpoint to read another conversation without that secret.

| Method / path (under `/workspaces/{workspace_id}`) | Request and behavior |
| --- | --- |
| `POST /conversations` | JSON `{}` or `{"retention_days": 1}` within the operator maximum; returns ID, creation and expiry epoch seconds and the one-time conversation token |
| `GET /conversations/{id}` | Requires conversation token header; returns bounded ordered turns, created/expiry timestamps, never the token |
| `POST /conversations/{id}/turns` | Requires conversation token header; JSON `{"role":"user","content":"Example"}` or role `assistant`; both are client-supplied labels, not proof of model generation |
| `DELETE /conversations/{id}?confirm={id}` | Requires conversation token header and exact ID confirmation; deletes conversation and turns |

Wrong or missing conversation secrets and expired IDs return not found for
authorized workspace callers. Keep the token somewhere private: it is not
recoverable via HTTP. Use a new conversation if it is lost. Workspace deletion
removes all of its saved conversations. API responses carrying conversation data
include `Cache-Control: no-store`.

Retention is a fixed deadline from creation, not reset by messages. Existing
deadlines do not change if the operator changes the default. Expired
conversations are unavailable even before physical cleanup. The API prunes
expired rows at startup and periodically (normally about once a minute while
the worker is running); explicit deletion does not wait for cleanup. While
the API is offline, expired rows remain until restart. If the feature is
disabled after use, expiry cleanup and workspace deletion still run; the API
does not return or append history. Maximums: 16 active conversations per
workspace, 256 per installation, 32 turns per conversation, 2,048 UTF-8 bytes per
turn. Whole history is bounded; clients can manually start a fresh conversation.

The separate `conversations-v1.sqlite3` file is owned by the API user, mode 0600,
inside the existing private state directory. It contains plaintext content and
is excluded from the standard RAG backup, vector storage, metadata and restore.
Restoring the standard backup into a fresh state does not restore history. Restore
refuses a destination containing a pre-existing history file, rather than
re-associating old conversations with restored workspaces.
Keep it outside Git, operator logs and unapproved file backups. SQLite uses
secure-delete for removed rows, but OS snapshots, previous exports or file
copies are outside the API's control. Do not promise forensic erasure.
