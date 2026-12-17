# Agent-only automatic sign-in to V2

The old app verifies an agent's password and account state, then posts a signed
handoff to `https://www.smlemporium.site/auth/agent-handoff`. V2 verifies the
same document ID against its active users and opens `/dashboard/agent` using a
new V2 session. The password and old session cookie are not sent to V2. The bare
`smlemporium.site` host redirects to `www`, so the POST uses the canonical host.

Admins, executives, managers and all other roles retain their old login flow.
Existing old-app agent sessions/remember cookies are sent through the handoff
on their next navigation. Agent API/write requests are blocked before the old
business route runs. The agent sidebar's fetch/XHR handler opens the handoff for
these responses. Static assets and logout remain available.

## Live deployment

Both apps need these code changes. Local `.env` files have matching settings,
but ignored local files are not automatically installed on Render.

1. Set `AGENT_HANDOFF_SECRET` to the **same private value** on both deployments.
   The local `.env` files already contain a generated value; do not generate
   different values per service or send it through frontend settings.
2. On V2 set `AGENT_HANDOFF_SOURCE_ORIGIN=https://smartliving-u2rf.onrender.com`.
3. Deploy/restart **V2 first**, including its `/auth/agent-handoff` receiver.
4. On the old app set `AGENT_V2_ORIGIN=https://www.smlemporium.site` and
   `AGENT_V2_REDIRECT_ENABLED=1`, then deploy/restart the old app.
5. Check an active agent login from the old HTTPS site reaches the V2 dashboard,
   and verify a manager/admin login stays on the old app.

Deploy the receiver before enabling the sender to avoid sending agents to a
missing route. `AGENT_V2_REDIRECT_ENABLED=0` disables the old-app redirect guard
for an operational rollback. This feature is disabled by default if the variable
is absent; the local old-app `.env` enables it explicitly.

## Security and account policy

- Claims expire after 60 seconds and are signed with a dedicated secret, issuer,
  audience, agent role, document ID, authentication version and random nonce.
- V2 accepts POSTs only from the configured old HTTPS origin. Claims stay in the
  form body, not query strings, and handoff responses cannot be cached or framed.
  The sender uses a nonce CSP and an origin-preserving referrer policy so browser
  Origin validation works without exposing the token.
- V2 consumes each nonce once using a unique `_id` in `agent_handoff_nonces`.
  Expired, tampered, replayed, wrong-audience or wrong-role claims are rejected.
- Pending, deleted, exited, locked or inactive accounts are not signed in. A V2
  authentication-version mismatch requires direct V2 login. No missing user is
  created, no exited user is reactivated and no customer/payment data is changed.
- The old agent session and remember cookie are cleared. V2 creates its own
  Flask-Login session and records `login_method=old_app_agent_handoff` in its
  normal login log. An invalid/expired handoff offers a direct V2 login link.

The receiver intentionally bypasses only the old-session revocation middleware
for its own endpoint, because it authenticates independently and replaces any
prior V2 session. Other V2 routes retain their normal access checks.

For nonce cleanup, create the V2-only TTL index on
`agent_handoff_nonces.expires_at` with `expireAfterSeconds=0`. Expiry and replay
protection do not rely on immediate TTL cleanup.

## Checks

`python -m pytest tests/test_agent_v2_handoff.py tests/test_agent_v2_handoff_browser.py tests/test_login_performance.py -q`

Tests cover actual login/session functions, every non-agent role, account locks,
remember cookies, token validation/replay and a browser flow between separate
HTTPS origins using isolated databases. No live user was signed in during tests.
