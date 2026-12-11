# Authentication research and design decisions

*Last reviewed: December 2026. Provider policies change; re-check the linked sources before
relying on this document.*

## Summary

| | API-key access | Consumer subscription |
|---|---|---|
| **Anthropic** | Claude Console API keys. Pay-as-you-go, per organization/workspace. Any number of keys. | Claude Pro/Max/Team. Usable in Claude.ai and **Claude Code only**. No API credits. |
| **Google** | Gemini Developer API keys (AI Studio), per Cloud project; or Vertex AI with IAM. | Google AI Pro/Ultra (formerly Gemini Advanced). Consumer app plan, **not** an API credential. Gemini CLI's "Sign in with Google" is handled by Gemini CLI itself. |

## Anthropic Claude

**API keys.** The Claude API authenticates with the `x-api-key` header plus an
`anthropic-version` header. `GET /v1/models` lists available models with cursor pagination
(`after_id`, `limit` up to 1000). An optional `anthropic-workspace-id` header selects a
workspace for multi-workspace credentials. MultiAI uses this endpoint to verify keys,
because it is read-only and costs nothing.

- https://platform.claude.com/docs/en/api/models-list

**Subscriptions.** Anthropic's Claude Code legal and compliance documentation limits OAuth
tokens from Free/Pro/Max plans to Claude Code and Claude.ai. Using them in any other product,
tool or service, including the Agent SDK, is not permitted, and third-party developers may
not offer Claude.ai login or route requests through consumer plan credentials. Enforcement
started in early 2026.

- https://code.claude.com/docs/en/legal-and-compliance
- https://www.theregister.com/2026/02/20/anthropic_clarifies_ban_third_party_claude_access

**Decision.**

- `api-key` accounts store Console API keys.
- `cli-profile` accounts give each subscription login its own `CLAUDE_CONFIG_DIR`, a
  directory Claude Code reads at launch for its config and credentials. MultiAI only
  launches the official `claude` binary with that variable set. It never opens the files in
  that directory.
- Tokens starting `sk-ant-oat` (subscription OAuth) are **refused** as API keys.

## Google Gemini

**Gemini Developer API (AI Studio).** You authenticate with an API key tied to a Google
Cloud project. New keys from AI Studio are "authorization keys" bound to a service account.
`GET https://generativelanguage.googleapis.com/v1beta/models` lists models (paginated with
`pageSize`/`pageToken`). Google's samples pass the key as `?key=`. MultiAI sends it in the
`x-goog-api-key` header instead, so it never appears in URLs or access logs.

- https://ai.google.dev/gemini-api/docs/api-key
- https://ai.google.dev/api/models

**Vertex AI.** Gemini on Vertex AI does not use API keys for this purpose. Access is
controlled through IAM (users, groups, service accounts) using Application Default
Credentials. MultiAI stores only the project, location and an optional credentials-file
*path*, and exports `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_CLOUD_PROJECT`,
`GOOGLE_CLOUD_LOCATION` and `GOOGLE_APPLICATION_CREDENTIALS` for Google's own SDKs.

- https://docs.cloud.google.com/vertex-ai/generative-ai/docs/migrate/migrate-google-ai

**Gemini CLI.** By default, Gemini CLI stores configuration and history in `~/.gemini`. The
documented `GEMINI_CLI_HOME` variable points it at a different directory per user or job.
MultiAI's `cli-profile` accounts use one directory per account.

- https://geminicli.com/docs/cli/enterprise

**Decision.** Google AI Pro/Ultra is not treated as API access. Google OAuth tokens
(`ya29.` access tokens, `1//` refresh tokens) are **refused** as API keys.

## Which methods permit multiple accounts?

| Method | Multiple accounts | How MultiAI isolates them |
|---|---|---|
| Claude API keys | Yes | One keychain entry per account id |
| Claude Code subscription login | Yes, one login per config dir | One `CLAUDE_CONFIG_DIR` per account |
| Gemini API keys | Yes | One keychain entry per account id |
| Vertex AI | Yes | Per-account project/location/credentials path |
| Gemini CLI Google login | Yes, one login per home dir | One `GEMINI_CLI_HOME` per account |

## Explicit non-goals

MultiAI does not:

- read, copy or refresh tokens created by the official CLIs;
- reuse browser cookies or sessions;
- rotate between accounts to get around rate limits or quotas;
- proxy requests on behalf of other users.

## OpenAI Codex (added in 1.5.0)

Codex supports two sign-in methods: **Sign in with ChatGPT** for subscription access, and an
**API key** for usage-based access billed through the OpenAI Platform. With the default
`file` credential store, Codex keeps the login in `auth.json` under `CODEX_HOME` (default
`~/.codex`).

- https://developers.openai.com/codex/auth
- https://developers.openai.com/codex/config-sample

**Decision.**

- `api-key` accounts store OpenAI keys in the keychain and export `OPENAI_API_KEY`. Keys are
  verified with `GET https://api.openai.com/v1/models` (Bearer header).
- `cli-profile` accounts give each ChatGPT login its own `CODEX_HOME`, and MultiAI runs the
  official `codex login` there. It only checks whether `auth.json` exists to show
  "signed in", and never opens it.

## Update: Gemini CLI and personal accounts (June 2026)

Google announced on 19 May 2026 that from **18 June 2026** Gemini CLI stops serving personal
Google accounts, including Google AI Pro and Ultra subscribers, and pointed them to
Antigravity CLI. Gemini CLI still works with API keys (AI Studio has a free tier), Vertex AI,
and Gemini Code Assist Standard/Enterprise licences. MultiAI now recommends an API key for
Gemini and labels Google sign-in as work/school only.

- https://www.aifreeapi.com/en/posts/gemini-cli-deprecated (third-party summary; confirm
  against Google's own announcement)
