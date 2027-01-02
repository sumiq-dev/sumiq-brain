# Code Signing Policy

> **Status:** Pre-built desktop and connector binaries are currently **unsigned**. This policy documents our CI-only build and privacy practices in preparation for future code signing (e.g., SignPath Foundation for Windows once the project has sufficient post-launch adoption, and Apple Developer signing later).

## Scope — What Will Be Signed

- Only official Windows release binaries published on [GitHub Releases](https://github.com/sumiq-dev/sumiq-brain/releases) will be submitted for signing — specifically `sumiq-brain-windows.exe` and `sumiq-brain-connector-windows.exe`.
- Release binaries are built automatically from tagged release commits in the public repository `https://github.com/sumiq-dev/sumiq-brain` using GitHub-hosted runners via [`.github/workflows/desktop.yml`](../.github/workflows/desktop.yml) and [`.github/workflows/connector.yml`](../.github/workflows/connector.yml).
- Locally compiled developer builds are never signed.
- Bundled open-source Python runtime components retain their original upstream state and are built cleanly from source/PyPI inside the ephemeral CI runner.

## Team Roles

- **Committers and Reviewers:** `@AK6601` (project maintainer of `sumiq-dev/sumiq-brain`)
- **Approvers:** `@AK6601` (project owner responsible for cutting releases and approving signing requests)

All accounts with write access to the repository or signing approval permissions enforce multi-factor authentication (MFA).

## Privacy Policy

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

Specifically, `sumiq-brain-windows.exe` and `sumiq-brain-connector-windows.exe` include no telemetry, analytics, or background update checks. `sumiq-brain-windows.exe` runs locally (`127.0.0.1` by default) and only contacts external LLM/MCP endpoints that the user explicitly configures. `sumiq-brain-connector-windows.exe` only connects to the user's own configured `sumiq-brain` instance (`http://localhost:3000` by default, or the URL explicitly provided via `--url`, `BRAIN_URL`, or `connector-url.txt`) after the user explicitly pairs and approves the computer in their browser.
