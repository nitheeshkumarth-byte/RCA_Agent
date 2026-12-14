# Security assessment

## Verified locally

Signed RS256 tokens generated in tests exercise expiration, audience, roles and foreign tenant denials. Key lookup is substituted in the test. Tenant mismatches return 404 for incident detail, SSE, JSON package and ZIP. Tests cover reader access, restricted documents, rejected attempts to expand monitoring hosts, stale approval, unsupported model responses and untrusted log instructions. A private document cannot be retrieved through the shared graph. No application endpoint can execute a production change.

## Remaining controls

Treat this as a development system. Demo mode is unauthenticated. Only bind it to loopback and use synthetic data. Do not give the demo production credentials. Real deployment needs an independent identity provider test with signing-key rotation, TLS, short-lived tokens, authorization-code login with PKCE, session revocation and role provisioning. The browser currently uses an in-memory bearer token. Clearing the token clears the workspace, but long-running requests and token refresh need additional review.

The application enforces tenant filters and document ACLs. PostgreSQL superusers and direct object-storage access bypass those controls. Separate application, migration and reporting identities, restrict checkpoint access and add database-enforced row isolation. Protect snapshots and backups and design tenant-specific retention and revocation before loading sensitive material. Historical drafts must be reviewed before wider distribution. Redaction uses limited patterns and cannot guarantee removal of arbitrary secrets or personally identifying information. Do not submit sensitive input. Use a managed credential provider and verify trace export redaction.

The read-only tool registry cannot request arbitrary commands. The active account's external permissions are unverified. Isolate collectors from the remediation worker in production. Do not provision real monitoring credentials to any host with production change permissions. Resource quotas, egress policies, tamper-resistant auditing and disaster recovery remain unverified. See [sandbox boundaries](sandbox_security.md).
