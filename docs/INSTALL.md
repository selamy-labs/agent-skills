# Installing the `selamy-agent-skills` plugin

This repository publishes **skills only** in the open
[Agent Plugins 1.0.0](https://agent-plugins.org/) specification (root
`plugin.json` validated against
`https://agent-plugins.org/schemas/1.0.0/plugin.schema.json`, plus `skills/`).
`.claude-plugin/marketplace.json` is a catalog index pointing at the same
Agent Plugins 1.0.0 root — it is not a second package format.

MCP servers are intentionally **not** bundled here; manage MCP servers
separately until all supported clients read Agent Plugins `mcp.json`.

## Release bundle and checksums

Each GitHub release uses pinned Microsoft APM (`v1.0.2`) to build a
deterministic **Agent Plugins 1.0.0** `.zip` archive (`apm pack --format
agent-plugin --archive`), validated against the published 1.0.0 schema, and
attaches:

- `selamy-agent-skills-<version>.zip`
- `selamy-agent-skills-<version>.zip.sha256` (archive checksum)
- `selamy-agent-skills-<version>.contents.sha256` (sorted per-file hashes)
- `selamy-agent-skills-<version>.contents-list.sha256` (content-list checksum)

APM is used for manifest pinning (`apm.yml`) and release packing; clients
install with their own native commands below.

Verify checksums after downloading a release archive:

```bash
sha256sum -c selamy-agent-skills-<version>.zip.sha256
sha256sum -c selamy-agent-skills-<version>.contents-list.sha256
unzip selamy-agent-skills-<version>.zip
```

## Install with each client's own command

### Claude Code

Install from the marketplace index (or pin a release tag in
`.claude/settings.json`):

```bash
claude plugin marketplace add selamy-labs/agent-skills
claude plugin install selamy-agent-skills@selamy-labs
```

Or in one step inside Claude Code (2.1.275+):

```text
/plugin install selamy-agent-skills --marketplace selamy-labs/agent-skills
```

For reproducible pinned workloads, declare a release tag `ref` in
`.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "selamy-labs": {
      "source": {
        "source": "github",
        "repo": "selamy-labs/agent-skills",
        "ref": "vX.Y.Z"
      }
    }
  },
  "enabledPlugins": {
    "selamy-agent-skills@selamy-labs": true
  }
}
```

### Codex CLI

Codex reads the same marketplace index and Agent Plugins 1.0.0 root:

```bash
codex plugin marketplace add <local-clone-or-repo-url>
codex plugin add selamy-agent-skills@selamy-labs
```

### Antigravity

Install from an unpacked release bundle directory (or local checkout):

```bash
agy plugin validate ./selamy-agent-skills-<version>
agy plugin install ./selamy-agent-skills-<version>
```

### Gemini CLI

Gemini CLI's extension loader does not yet read Agent Plugins 1.0.0
`plugin.json`. Install the skills directly from the unpacked bundle's
`skills/` directory:

```bash
gemini skills install ./selamy-agent-skills-<version>/skills --scope user
```

## Public-source policy and immutability

CI runs `scripts/check_apm_public_sources.py` on every pull request and
release so non-public or external dependencies cannot enter `apm.yml`.
Install and upgrade plugins only from pinned, verified release tags outside
live agent sessions; a running agent must never install or modify its own
skills at runtime.
