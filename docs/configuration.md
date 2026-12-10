# Configuration Guide

Customize the Sissy Code Review Squad to match your project's needs.

## Configuration File

Create `.sissy/review-config.yml` in your project root. This runtime-neutral file controls which agents run and their behavior in Claude Code and Codex CLI.

When upgrading, if `.sissy/review-config.yml` is absent and
`.claude/review-config.yml` exists, `sissy-squad` copies the legacy file
unchanged to the neutral path. It never deletes or overwrites the legacy file,
and future picker saves write only `.sissy/review-config.yml`.

## Schema Reference

### Profile Selection

Set `profile` in `.sissy/review-config.yml` to control which domain agents are active:

- `frontend` *(default if omitted in an existing config)* — 5 shared + 6 frontend agents (`accessibility`, `cwv`, `seo`, `styling`, `react`, `typescript`)
- `backend` — 5 shared + 8 backend agents (`migrations`, `queries`, `locks-transactions`, `background-jobs`, `caching`, `runtime-resources`, `api-contracts`, `resilience`)
- `fullstack` — all 19 agents

If `.sissy/review-config.yml` does not exist yet, `sissy-squad` auto-detects `profile` from the repository's manifest files. Legacy `performance:` entries are automatically mapped to `cwv:`.

### Full Configuration Example

```yaml
# .sissy/review-config.yml
profile: backend  # frontend | backend | fullstack
agents:
  # Shared
  security:
    enabled: true
  code-quality:
    enabled: true
  git:
    enabled: true
  qa:
    enabled: true
  test-confidence:
    enabled: true
  # Backend (when profile is backend or fullstack)
  migrations:
    enabled: true
  queries:
    enabled: true
  locks-transactions:
    enabled: true
  background-jobs:
    enabled: true
  caching:
    enabled: true
  runtime-resources:
    enabled: true
  api-contracts:
    enabled: true
  resilience:
    enabled: true
```

### Agent Options

Each agent supports:

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `enabled` | boolean | `true` | Whether the agent should run |

## Agent Configuration

### accessibility

Reviews for WCAG 2.1 compliance (A/AA levels are blocking, AAA are suggestions).

```yaml
agents:
  accessibility:
    enabled: true   # Enable/disable accessibility reviews
```

**Enable when:** Building user-facing web applications
**Disable when:** Building CLI tools, backend services, or libraries

### security

Reviews for OWASP Top 10 vulnerabilities, secrets exposure, and auth issues.

```yaml
agents:
  security:
    enabled: true   # Always recommended
```

**Enable when:** Always (security is critical for all projects)
**Disable when:** Rarely - only for isolated test projects

### cwv *(formerly `performance`)*

Reviews Core Web Vitals (LCP, CLS, INP), bundle size, and render performance. Legacy `performance:` configs are automatically migrated to `cwv:`.

```yaml
agents:
  cwv:
    enabled: true
```

**Enable when:** Building production applications
**Disable when:** Prototypes or proof-of-concept projects

### seo

Reviews for meta tags, structured data, crawlability, and SSR/SSG patterns.

```yaml
agents:
  seo:
    enabled: true   # For web applications
    # enabled: false  # For non-web projects
```

**Enable when:** Building public-facing websites
**Disable when:** Internal tools, APIs, libraries, or CLI applications

### styling

Reviews for Tailwind CSS usage, design system adherence, and RTL support.

```yaml
agents:
  styling:
    enabled: true
```

**Enable when:** Projects using Tailwind CSS or design systems
**Disable when:** Headless libraries or backend services

### code-quality

Reviews for code smells, DRY violations, complexity, and naming conventions.

```yaml
agents:
  code-quality:
    enabled: true   # Always recommended
```

**Enable when:** Always
**Disable when:** Legacy codebases undergoing major refactoring (temporarily)

### react

Reviews for React best practices, hooks rules, component patterns, and Next.js specifics.

```yaml
agents:
  react:
    enabled: true   # For React/Next.js projects
    # enabled: false  # For Vue, Angular, or vanilla JS
```

**Enable when:** React or Next.js projects
**Disable when:** Non-React projects

### typescript

Reviews for type safety, `any` usage, type assertions, and TypeScript best practices.

```yaml
agents:
  typescript:
    enabled: true   # For TypeScript projects
    # enabled: false  # For JavaScript-only projects
```

**Enable when:** TypeScript projects
**Disable when:** Pure JavaScript projects

### git

Reviews for commit message conventions, branch naming, and MR quality.

```yaml
agents:
  git:
    enabled: true   # Always recommended
```

**Enable when:** Always
**Disable when:** Rarely

### qa

Reviews for requirements compliance, test coverage, and generates test checklists.

```yaml
agents:
  qa:
    enabled: true
```

**Enable when:** Projects with Jira integration or formal requirements
**Disable when:** Personal projects without formal tracking

## Configuration Presets

### Next.js Web Application (Full Stack)

```yaml
# Full review for production Next.js apps
agents:
  accessibility:
    enabled: true
  security:
    enabled: true
  cwv:
    enabled: true
  seo:
    enabled: true
  styling:
    enabled: true
  code-quality:
    enabled: true
  react:
    enabled: true
  typescript:
    enabled: true
  git:
    enabled: true
  qa:
    enabled: true
```

### React Component Library

```yaml
# Focus on code quality and React patterns
agents:
  accessibility:
    enabled: true
  security:
    enabled: true
  cwv:
    enabled: true
  seo:
    enabled: false    # Libraries don't need SEO
  styling:
    enabled: true
  code-quality:
    enabled: true
  react:
    enabled: true
  typescript:
    enabled: true
  git:
    enabled: true
  qa:
    enabled: false    # Adjust based on test coverage needs
```

### Internal Admin Tool

```yaml
# Reduced scope for internal tools
agents:
  accessibility:
    enabled: true     # Still important for usability
  security:
    enabled: true     # Critical for admin tools
  cwv:
    enabled: false    # Less critical for internal use
  seo:
    enabled: false    # Not needed for internal tools
  styling:
    enabled: true
  code-quality:
    enabled: true
  react:
    enabled: true
  typescript:
    enabled: true
  git:
    enabled: true
  qa:
    enabled: false
```

### Quick Code Quality Check

```yaml
# Minimal review for fast feedback
agents:
  accessibility:
    enabled: false
  security:
    enabled: true     # Always keep security
  cwv:
    enabled: false
  seo:
    enabled: false
  styling:
    enabled: false
  code-quality:
    enabled: true
  react:
    enabled: false
  typescript:
    enabled: true
  git:
    enabled: true
  qa:
    enabled: false
```

## User-Defined Rules

The plugin reads from your project's `.claude/rules/` directory. Create these files to provide project context:

### tech-stack.md

```markdown
# Tech Stack

- React 18.3
- Next.js 15 (App Router)
- TypeScript 5.x
- Tailwind CSS 3.x
- React Query 5
- Jotai 2
```

This helps agents understand your specific stack and review accordingly.

## Validation

The configuration is validated against a JSON Schema. Invalid configurations will show helpful error messages:

```
Error: Invalid configuration
  - agents.security.enabled must be a boolean
  - agents.unknownAgent is not a valid agent key
```

## Environment Variables

The plugin respects these environment variables (via GitLab MCP):

| Variable | Description |
|----------|-------------|
| `GITLAB_URL` | GitLab instance URL (default: https://gitlab.com) |
| `GITLAB_TOKEN` | Personal access token with `api` scope |

## Next Steps

- [Agents Reference](./agents.md) - Detailed description of each agent
- [Troubleshooting](./troubleshooting.md) - Common configuration issues
