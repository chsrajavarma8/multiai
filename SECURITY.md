# Security Policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Use GitHub's
[private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
on this repository. We aim to acknowledge reports within 72 hours.

Never include real API keys in a report. Rotate any key you believe was exposed.

## Threat model (summary)

**In scope**

- Secrets leaking to terminal output, logs, tracebacks, URLs, the metadata database or
  the config file.
- One account's credential being used for, or exposed to, another account.
- Weaknesses in the encrypted vault (KDF parameters, AEAD use, file permissions).
- Child processes launched by `multiai exec` inheriting unintended credentials.

**Out of scope**

- An attacker who already runs code as your OS user. They can read your unlocked keychain,
  your environment, and the memory of processes you start. This is the same as for any
  CLI tool.
- Credentials stored by the official Gemini CLI / Claude Code inside `cli-profile`
  directories. Those files are written and protected by those tools.

## Design

| Control | Implementation |
|---|---|
| Secret storage | OS keychain via `keyring`; or AES-256-GCM vault, scrypt KDF (N=2¹⁶, r=8, p=1), per-entry 96-bit random nonce, entry key bound as associated data |
| Isolation | Credentials keyed by immutable random account id; `exec` scrubs provider env vars before injecting |
| Output hygiene | `Secret` wrapper masks `str`/`repr`/`format` and cannot be pickled; provider errors pass through `redact()`; tracebacks never show locals |
| Transport | HTTPS to official API hosts only; keys in headers, never in query strings; redirects not followed |
| Input | Keys only via hidden prompt, stdin or a named env var, never argv; subscription OAuth tokens are refused |
| Files | Data dir `0700`, database and vault `0600` on POSIX; vault written atomically |
