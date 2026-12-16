# Instructions for an AI agent that uses mcpforlaw-py

Your human wants to search, read or cite US law from Python or from a shell. Follow these steps. Stop and ask the human only where this file says "ask".

## 1. Install

```bash
pip install mcpforlaw
mcpforlaw --version
```

Check: the version prints. No other package is needed.

## 2. Get a key

Use the first case that fits:

1. `MCPFORLAW_API_KEY` is set: use it. Do not print it.
2. The human is at the machine: run `mcpforlaw login`. Show the human the URL and the code from the output, and ask them to approve it. The key goes to `~/.config/mcpforlaw/key` (mode 600).
3. No human at hand: `POST https://app.mcpforlaw.com/api/v1/agent/signup` with the onboarding answers gives a key at once ([guide](https://github.com/getbeton/mcpforlaw-api-reference/blob/main/guide.md#agent-sign-up)). Ask the human for their email if they want to keep the account.

Do not write a key into a repository, a log or a chat message.

## 3. Work

- Find documents: `mcpforlaw search '<query>' -j <jurisdiction id> -t <type>`. Jurisdiction ids: `us-federal`, `us-<state>` (`us-new-york`). Types: `statute`, `regulation`, `court-rule`, `opinion`, `filing`, `notice`.
- A citation to a document: `mcpforlaw cite "8 Del. C. § 141"`.
- Check a draft: `mcpforlaw verify draft.txt`. Report each `miss` and `WRONG` line to the human. A `miss` means "not in the index", not "fake".
- Any other tool: `mcpforlaw call <tool> '<json>'`; `mcpforlaw tools` lists them.
- Add `--json` when you parse the output.

## 4. Limits

- Exit code 2 with `free_limit` or `paid_plan_required`: show the human the `next step` line, then stop. Do not retry.
- Exit code 1: a network or server error. Try once more after 30 seconds, then report.
- Tell the human that the results are not legal advice.
