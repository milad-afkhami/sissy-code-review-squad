# Agents Reference

The Sissy Code Review Squad consists of 19 specialized agents organized across `frontend` (11), `backend` (13), and `fullstack` (19) profiles. All enabled agents run in parallel through the Puppet Master orchestrator.

## Agent Overview

| Agent | Scope | Emoji | Focus Area | Blocking Criteria |
|-------|-------|-------|------------|-------------------|
| SecuSissy | Shared | :lock: | Security | OWASP Top 10, auth/IDOR bypass, secrets, PII leaks |
| KISS Sissy | Shared | :broom: | Code Quality | Critical code smells |
| Detached-HEAD Sissy | Shared | :books: | Git | Secrets in commits |
| BugSlayer Sissy | Shared | :white_check_mark: | QA | Missing requirements |
| HardToPlease Sissy | Shared | :test_tube: | Test Confidence | False confidence, missing scenarios |
| Colorblind Sissy | Frontend | :white_cane: | Accessibility | WCAG A/AA violations |
| TurboSissy | Frontend | :zap: | Core Web Vitals | LCP/CLS/INP regressions, heavy bundles |
| Canonical Sissy | Frontend | :globe_with_meridians: | SEO | Content hidden from crawlers |
| ChicSissy | Frontend | :art: | Styling | Design system violations |
| Hooked Sissy | Frontend | :atom_symbol: | React | Hook violations, memory leaks |
| Unknown Sissy | Frontend | :memo: | TypeScript | `any` usage, type safety |
| Immigrant Sissy | Backend | :luggage: | Migrations & Data Integrity | Deploy-breaking schema changes, hot-table locks, unsafe cascades/floats |
| Join Sissy | Backend | :dancers: | Queries | N+1 queries, unbounded scans, unsafe bulk writes |
| ACID Sissy | Backend | :mushroom: | Locks & Transactions | I/O in `atomic()`, deadlocks, pooling-unsafe locks |
| Worker Sissy | Backend | :construction_worker: | Background Jobs | Unrouted/default queues, non-idempotent tasks, unbounded retries |
| Stale Sissy | Backend | :bread: | Caching | `KEYS *`, fail-open locks/quotas, cross-tenant keys, stampedes |
| Throttled Sissy | Backend | :electric_plug: | Runtime & Resources | Worker/event-loop blocking, unbounded memory loads, leaks |
| Lawyer Sissy | Backend | :scales: | API Contracts | Breaking payload changes, bad HTTP semantics, non-idempotent writes |
| Watchdog Sissy | Backend | :dog2: | Resilience & Observability | Missing timeouts, swallowed exceptions, blind failure paths |

---

## :white_cane: Colorblind Sissy (Accessibility)

**Focus:** WCAG 2.1 compliance, ARIA implementation, semantic HTML

### Blocking Issues (:exclamation:)
- Missing or empty `alt` attributes on images
- Missing form labels or `aria-label`
- Color contrast ratios below WCAG AA (4.5:1 for text)
- Keyboard navigation traps
- Missing focus indicators
- Inaccessible interactive elements

### Suggestions (:bulb:)
- WCAG AAA improvements (enhanced contrast)
- Better semantic HTML usage
- Improved ARIA landmarks

### Nits (:nail_care:)
- Redundant ARIA attributes
- Minor semantic improvements

### Example Comment
```markdown
> SubAgent: :white_cane: Colorblind Sissy (Accessibility)
> **:exclamation: [blocking]** Image missing alt attribute

Screen readers cannot describe this image to visually impaired users.

**Current:** `<img src="logo.png" />`
**Suggested:** `<img src="logo.png" alt="Company Logo" />`

This is a WCAG 2.1 Level A violation (1.1.1 Non-text Content).
```

---

## :lock: SecuSissy (Security)

**Focus:** OWASP Top 10, secrets management, authentication

### Blocking Issues (:exclamation:)
- Hardcoded API keys or credentials
- XSS vulnerabilities (unsanitized HTML injection)
- SQL injection risks
- Missing authentication checks
- Exposed sensitive data in client-side code
- Insecure dependencies

### Suggestions (:bulb:)
- CSRF protection improvements
- Rate limiting recommendations
- Input validation patterns

### Nits (:nail_care:)
- Defense-in-depth improvements
- Security header recommendations

### Example Comment
```markdown
> SubAgent: :lock: SecuSissy (Security)
> **:exclamation: [blocking]** Hardcoded API key exposes credentials

This API key is visible in client-side code and can be extracted by anyone.

**Current:** `const API_KEY = "sk_live_abc123"`
**Suggested:** Use environment variables: `process.env.NEXT_PUBLIC_API_KEY`

This is a critical security vulnerability that could lead to unauthorized access.
```

---

## :zap: TurboSissy (Performance)

**Focus:** Core Web Vitals, bundle size, memory management

### Blocking Issues (:exclamation:)
- Memory leaks (uncleared intervals, listeners)
- Render-blocking resources
- Synchronous operations blocking main thread

### Suggestions (:bulb:)
- Bundle size optimizations
- Image optimization (using Next.js Image)
- Code splitting opportunities
- Memoization for expensive computations

### Nits (:nail_care:)
- Minor performance improvements
- `useCallback`/`useMemo` opportunities

### Example Comment
```markdown
> SubAgent: :zap: TurboSissy (Performance)
> **:exclamation: [blocking]** Memory leak from uncleared interval

This interval is never cleared, causing memory to grow indefinitely.

**Current:**
useEffect(() => {
  setInterval(() => fetchData(), 1000);
}, []);

**Suggested:**
useEffect(() => {
  const id = setInterval(() => fetchData(), 1000);
  return () => clearInterval(id);
}, []);
```

---

## :globe_with_meridians: Canonical Sissy (SEO)

**Focus:** Search engine optimization, meta tags, crawlability

### Blocking Issues (:exclamation:)
- Content hidden from crawlers (client-only rendering)
- Missing critical meta tags on public pages
- Broken canonical URLs

### Suggestions (:bulb:)
- Structured data (JSON-LD) improvements
- Meta description optimization
- Open Graph tags

### Nits (:nail_care:)
- Minor meta tag improvements
- Sitemap recommendations

### Example Comment
```markdown
> SubAgent: :globe_with_meridians: Canonical Sissy (SEO)
> **:bulb: [suggestion]** Add Open Graph meta tags for social sharing

This page lacks Open Graph tags, reducing social media preview quality.

**Suggested:** Add to page head:
<meta property="og:title" content="Page Title" />
<meta property="og:description" content="Description" />
<meta property="og:image" content="/preview.jpg" />
```

---

## :art: ChicSissy (Styling)

**Focus:** Tailwind CSS, design system adherence, RTL support

### Blocking Issues (:exclamation:)
- Design system violations (if project has one)
- Breaking visual regressions
- Missing RTL support for RTL content

### Suggestions (:bulb:)
- Tailwind best practices
- Consistent spacing/color usage
- Responsive design improvements

### Nits (:nail_care:)
- Arbitrary value usage instead of theme values
- Class ordering preferences

### Example Comment
```markdown
> SubAgent: :art: ChicSissy (Styling)
> **:nail_care: [nit]** Use theme spacing instead of arbitrary value

**Current:** `p-[17px]`
**Suggested:** `p-4` (16px) or add `17` to theme spacing

Arbitrary values reduce design system consistency.
```

---

## :broom: KISS Sissy (Code Quality)

**Focus:** Clean code, DRY principles, complexity management

### Blocking Issues (:exclamation:)
- Duplicated critical logic
- Functions exceeding complexity thresholds
- Dead code in production paths

### Suggestions (:bulb:)
- Refactoring opportunities
- Function extraction
- Naming improvements

### Nits (:nail_care:)
- Minor code style preferences
- Optional improvements

### Example Comment
```markdown
> SubAgent: :broom: KISS Sissy (Code Quality)
> **:bulb: [suggestion]** Extract duplicated fetch logic

This fetch pattern appears in 3 components with identical structure.

**Suggested:** Create `useFetchUser` hook to centralize the logic.
```

---

## :atom_symbol: Hooked Sissy (React)

**Focus:** React patterns, hooks rules, Next.js specifics

### Blocking Issues (:exclamation:)
- Missing keys in lists
- Hook rule violations (conditional hooks)
- Memory leaks in useEffect

### Suggestions (:bulb:)
- Custom hook extraction
- State management improvements
- Server vs Client component optimization

### Nits (:nail_care:)
- Minor React best practices
- Component structure suggestions

### Example Comment
```markdown
> SubAgent: :atom_symbol: Hooked Sissy (React)
> **:exclamation: [blocking]** Missing key prop in list

List items without stable keys cause reconciliation issues.

**Current:** `items.map(item => <Item {...item} />)`
**Suggested:** `items.map(item => <Item key={item.id} {...item} />)`
```

---

## :memo: Unknown Sissy (TypeScript)

**Focus:** Type safety, strict typing, TypeScript best practices

### Blocking Issues (:exclamation:)
- `any` type usage
- Unsafe type assertions (`as`)
- Non-null assertions without checks

### Suggestions (:bulb:)
- More specific type definitions
- Utility type usage
- Type guard improvements

### Nits (:nail_care:)
- Import type syntax
- Type inference preferences

### Example Comment
```markdown
> SubAgent: :memo: Unknown Sissy (TypeScript)
> **:exclamation: [blocking]** Using `any` type defeats TypeScript benefits

**Current:** `const data: any = await fetch(...)`
**Suggested:** `const data: UserResponse = await fetch(...)`

Define proper types for API responses.
```

---

## :books: Detached-HEAD Sissy (Git)

**Focus:** Commit hygiene, branch naming, MR quality

### Blocking Issues (:exclamation:)
- Secrets committed to repository
- Credentials in commit history

### Suggestions (:bulb:)
- Commit message improvements
- Branch naming conventions
- MR description quality

### Nits (:nail_care:)
- Minor commit message style
- Jira reference formatting

### Example Comment
```markdown
> SubAgent: :books: Detached-HEAD Sissy (Git)
> **:nail_care: [nit]** Commit message should use imperative mood

**Current:** "Added user authentication"
**Suggested:** "Add user authentication"

Conventional commits use imperative mood: "Add", not "Added".
```

---

## :white_check_mark: BugSlayer Sissy (QA)

**Focus:** Requirements compliance, edge cases, test checklists

### Blocking Issues (:exclamation:)
- Missing acceptance criteria implementation
- Critical edge cases unhandled
- Requirements mismatch

### Suggestions (:bulb:)
- Additional test coverage
- Edge case handling
- Error state improvements

### Nits (:nail_care:)
- Minor UX improvements
- Optional enhancements

### Output Format

BugSlayer Sissy provides two outputs:
1. **QA Analysis** - Requirements checklist and bug findings
2. **Test Checklist** - GitLab-compatible checkbox list for manual testing

---

## :test_tube: HardToPlease Sissy (Test Confidence)

**Focus:** Whether tests catch consequential defects and provide evidence of completion

**Dependency:** Loads the shared `testing-philosophy` skill at runtime. The agent does not duplicate that skill's content.

**Character:** HardToPlease Sissy — “You’re not done until I’m pleased.” Approved avatar: [`assets/avatars/hard-to-please-sissy.png`](../assets/avatars/hard-to-please-sissy.png).

**Blocking Issues (:exclamation:)**
- Consequential invariant or boundary has no test
- Tests cannot fail for a plausible defect or assert the implementation itself
- Security, isolation, data-integrity, or fail-direction behavior is untested

**Suggestions (:bulb:)**
- Missing meaningful scenario, deterministic seam, or real-run evidence
- Over-mocking, flaky tests, or coverage theatre

**Nits (:nail_care:)**
- Small assertion or test-organization improvements

---

## Backend Agents

- **:luggage: Immigrant Sissy (Migrations & Data Integrity)** — `agents/migrations.md`, avatar [`assets/avatars/immigrant-sissy.jpg`](../assets/avatars/immigrant-sissy.jpg). Enforces expand-and-contract zero-downtime migrations, concurrent hot-table indexes, safe backfills, and model data-integrity invariants (`CASCADE` safety, `Decimal` money, timezone-aware timestamps, DB-level constraints).
- **:dancers: Join Sissy (Queries)** — `agents/queries.md`, avatar [`assets/avatars/join-sissy.jpg`](../assets/avatars/join-sissy.jpg). Catches N+1 queries across full callers, enforces deterministic pagination and bounded keyset batching (without assuming `.iterator()` bounds memory when server-side cursors are off), bulk-write side effects, and secondary-store bounds.
- **:mushroom: ACID Sissy (Locks & Transactions)** — `agents/locks-transactions.md`, avatar [`assets/avatars/acid-sissy.jpg`](../assets/avatars/acid-sissy.jpg). Blocks external I/O inside `atomic()` or row locks, enforces deterministic lock ordering, `on_commit`/outbox dispatch, local timeouts, and transaction-pooling-safe advisory locks/settings.
- **:construction_worker: Worker Sissy (Background Jobs)** — `agents/background-jobs.md`, avatar [`assets/avatars/worker-sissy.jpg`](../assets/avatars/worker-sissy.jpg). Enforces explicit queue routing, pool fit, ID-based idempotent tasks safe under `acks_late`, bounded retries/batches, time limits, and beat/cron schedule hygiene.
- **:bread: Stale Sissy (Caching)** — `agents/caching.md`, avatar [`assets/avatars/stale-sissy.jpg`](../assets/avatars/stale-sissy.jpg). Distinguishes cache miss from cache error (`IGNORE_EXCEPTIONS=True`), enforces fail-open bounded reads vs fail-closed locks/quotas/idempotency, versioned tenant-scoped keys, TTLs, `on_commit` invalidation, and bans `KEYS *`.
- **:electric_plug: Throttled Sissy (Runtime & Resources)** — `agents/runtime-resources.md`, avatar [`assets/avatars/throttled-sissy.jpg`](../assets/avatars/throttled-sissy.jpg). Blocks CPU-heavy work and unpatched blocking calls on gevent/event-loop workers, unbounded memory loads, ReDoS regexes, missing payload caps, and unbounded global caches.
- **:scales: Lawyer Sissy (API Contracts)** — `agents/api-contracts.md`, avatar [`assets/avatars/lawyer-sissy.jpg`](../assets/avatars/lawyer-sissy.jpg). Prevents silent breaking API changes, enforces HTTP semantics and error envelopes, boundary validation, explicit field allowlists, write-endpoint idempotency, and OpenAPI accuracy.
- **:dog2: Watchdog Sissy (Resilience & Observability)** — `agents/resilience.md`, avatar [`assets/avatars/watchdog-sissy.jpg`](../assets/avatars/watchdog-sissy.jpg). Enforces explicit outbound timeouts, safe bounded retries, no swallowed exceptions, safe partial-failure recovery, and structured scrubbed logging/metrics without high-cardinality labels or hot-loop spam.

## How Agents Coordinate

1. **Orchestrator** (`/sissy-squad`) receives MR URL
2. **MR Parser** extracts project ID and MR IID
3. **Discovery Agent** analyzes codebase architecture
4. **All enabled agents** spawn in parallel with shared context
5. Each agent posts findings as **discussion threads** (line-specific)
6. Each agent posts a **summary note** with counts
7. **Orchestrator** aggregates results and posts final summary

## Next Steps

- [Configuration Guide](./configuration.md) - Enable/disable specific agents
- [Troubleshooting](./troubleshooting.md) - Agent-specific issues
