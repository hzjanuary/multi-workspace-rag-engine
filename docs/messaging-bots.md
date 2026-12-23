# Optional Telegram and Discord retrieval adapter

The adapter is a separate local service, off unless started by the operator.
It does not change the core API. It sends no Bot API requests, does not
register webhooks or commands, and does not call model providers. An authorized
`/rag` query uses the core's loopback `/search` endpoint. Responses contain up to
three matching filenames and page references, not excerpts or generated answers.

Only enable a route if the mapped recipients may see the existence and
filenames of documents in that workspace. Telegram and Discord still process
queries and returned metadata. Use a dedicated shareable workspace, not a
private workspace whose contents the recipients cannot access.

## Start the local adapter

Use the current Python 3.12 project environment. The core's private
`api_url` must explicitly point at an IPv4 or IPv6 literal loopback address,
e.g. `http://127.0.0.1:8000`. Start the existing core normally, then run:

```bash
uv run --frozen python -m rag_core.bot_api
```

This starts one process bound to `127.0.0.1:8002`, with no provider clients or
access logs. Discord additionally requires **OpenSSL 3+** on the adapter host
for Ed25519 signature verification. The existing core/Streamlit images are
not modified by this feature; install the adapter separately in a Python
environment on the same host/network namespace as the loopback core.

To receive events from a provider, arrange HTTPS through an operator-controlled
reverse proxy. Forward **only** `POST /telegram/webhook` and/or
`POST /discord/interactions`, preserving Discord's raw request bytes and
signature headers. Do not expose `/admin/bots`, forward other methods or paths,
or turn on proxy request-body/header logging. Apply reasonable outer connection,
body and rate limits; the adapter has its own limits but is not a DDoS service.

## Configure on loopback (owner only)

For the optional **Telegram** and **Discord** sections in the **Settings** dialog, run Streamlit as a
trusted local UI on the same host/network namespace as the adapter:

```bash
RAG_BOT_SETTINGS=1 uv run --frozen --extra ui streamlit run app.py --server.address 127.0.0.1
```

Open the UI locally and connect with the same core owner token. Select the
workspace, open **Settings**, and choose **Telegram** or **Discord**.
Enter a separate scoped workspace capability and the platform secret or key,
then enter one allowlist row per line with space-separated decimal IDs. Use
`user_id chat_id` for Telegram or `user_id guild_id channel_id` for Discord.
To enable retrieval, select **Enable after saving**. To remove existing
configuration, confirm **Remove configuration**. Saving replaces the selected
platform's entire configuration; masked credentials are cleared on submit
and stored credentials are not read back.

The UI flag defaults to off. It always connects server-side to the fixed
`http://127.0.0.1:8002` adapter, ignores proxy settings and does not follow
redirects. Scoped workspace logins can use **Connection** but cannot see or edit bot controls. Closing **Settings** does not clear the active chat. Changing credentials or disconnecting does. Do not
enable owner settings in a publicly accessible Streamlit instance.

Alternatively, use the existing RAG owner bearer for these *local* endpoints:

| Method | Path | Effect |
| --- | --- | --- |
| GET | `/admin/bots` | Return per-platform `configured`, `enabled`, `available` flags only. |
| PUT | `/admin/bots/telegram` or `/admin/bots/discord` | Replace that platform's complete config. Omitting `enabled` leaves it disabled. |
| DELETE | `/admin/bots/telegram` or `/admin/bots/discord` | Remove that platform's config and disable it. |

PUT is a JSON object. Both platforms require `workspace_id` (the core's opaque
workspace ID), `workspace_capability` (a separate scoped bearer for that
workspace), `scopes`, and optionally `enabled` (boolean, defaults to false).
The adapter rejects the core's owner token as a workspace capability.
Limits: at most 32 exact scope entries per platform.

- **Telegram:** `webhook_secret` must be an independently generated
  32–256 character URL-safe secret. `scopes` contains objects with `user_id`
  and `chat_id` as decimal strings, both for a **private chat**. The
  webhook uses the matching secret header. The user sends `/rag query`.
  Groups, bot-origin messages, edits and unrelated updates do not retrieve.
- **Discord:** `public_key` is the application's 64-hex-character Ed25519
  public key. `scopes` contains `user_id`, `guild_id`, and `channel_id`
  decimal strings. The command must be `/rag` with one required string
  option named `query`. Replies are ephemeral and cannot ping users.

Send secrets from a private request file or an authenticated local client; do
not paste real owner tokens or workspace capabilities into chat, command history,
examples, or URLs. Configuration is atomically written to `bot-config.json`
inside the core's owner-only state directory with mode `0600`. The owner
bearer itself is not copied to this file. The scoped capability and Telegram
webhook secret are plaintext at rest protected by the filesystem, never sent
back by configuration endpoints. DELETE removes them from current config; it
does not securely erase backups or revoke an already issued core capability.
Rotate the relevant credential if it was exposed.

The operator must separately add the provider endpoint and Discord command in
their provider settings. Save operations never contact the providers or even
validate credentials over the network. The existing core authenticates the scoped
capability and authorizes the fixed workspace when retrieval occurs.

## Limits and verification

No backlog or worker queue: excess requests are rejected. Request bodies,
message lengths, concurrent requests, lookup time, rate and replay state are
bounded. Discord verifies the Ed25519 headers and a fresh timestamp before JSON
parsing, answers a signed PING even without a command, and responds inline;
Telegram checks the configured secret before parsing and rejects stale queries.
Each accepted event is claimed before lookup. Duplicates are suppressed for
the bounded in-memory replay window; do not run multiple replicas. Replay
history resets if the adapter restarts, so this is not exactly-once delivery.
For Telegram, only successfully authorized private-chat queries can produce
a `sendMessage` reply in the webhook HTTP response. Telegram does not report
whether that in-band send succeeded; retries do not cause a second attempt.
Discord does not defer or
retry; if local retrieval is too slow, the adapter sends a fixed unavailable
message when it can respond within the webhook deadline.

The test suite uses a disposable private config, synthetic JSON, local
transport fixtures and locally signed Discord requests. No webhooks were
registered, no real bot keys were used, and neither platform's network
delivery was exercised.

Protocol references: [Telegram Bot API webhook setup](https://core.telegram.org/bots/api#setwebhook)
and [Discord interaction validation](https://docs.discord.com/developers/interactions/overview).
