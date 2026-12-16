# Security

## Report a vulnerability

Do not open a public issue for a security problem.

1. Go to the [Security tab](https://github.com/getbeton/mcpforlaw-py/security) of this repository.
2. Click **Report a vulnerability**.
3. Give the steps to reproduce the problem and what an attacker can get.

We tell you when the fix is live.

## Scope

- The code and the files in this repository.
- The MCP for Law services that this repository connects to: `app.mcpforlaw.com` (REST API and MCP server) and `mcpforlaw.com`.

An API key is a secret. Keep it in an environment variable or in the key file of `mcpforlaw login` (mode 600). Do not put it in a repository.

Account and data questions that are not security problems go to new@mcpforlaw.com.
