# Security

## Report a problem

Please do not open a public issue. Use GitHub's private form instead:
[Report a vulnerability](https://github.com/tyranterastudio-bot/CORTEX_Studio/security/advisories/new).

Say what someone could do with it, how to reproduce it, and which version or commit you used. Leave out real API keys and
other people's data. Test only on a server of your own.

This is a small project, so we cannot promise a time for an answer. We will tell you what we find, and name you in the fix if you
like.

## Which versions get fixes

Cortex Studio is an early release. Only the latest release and `main` get fixes.

## What counts

Reports that help most are about someone getting further than they may:

- Reading or changing something of another workspace, or of a private project
- Doing what a role does not allow
- Getting at stored API keys, access keys or sessions
- Making the server call private addresses through a tool, a model server or a webhook
- Getting past an approval, a reviewer, a tool's permissions or a limit

These are known, and need no report:

- No password reset, invitations or email verification, and no limit on sign-ups per address
- The public database password in `compose.yaml`, which only listens on your own computer
- Guardrails that find text by its shape or by asking a model, and miss reworded text
- The others under [Known limits](docs/architecture.md#known-limits)

## Before you run it for others

Read [Settings that matter](docs/operations.md#settings-that-matter) and [Behind a proxy](docs/operations.md#behind-a-proxy). In short: https, a
database password of your own, sign-up turned off, and a limit on requests to `/v1/auth`.
