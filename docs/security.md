# Identity and access

See [the assessment](security_assessment.md) for tested and unverified controls. Enterprise mode requires an RS256 JWT whose issuer, audience, subject, expiry and canonical tenant UUID match the service settings. Read roles are viewer, engineer or reviewer. The curator role grants upload and reindex. Combine it with a read role for search. Admin is tenant-local and does not override private document readers. Mapped aliases include administrator, infrastructure-engineer, database-engineer, application-engineer, incident-reviewer and observer. All engineer aliases currently have identical permissions.

Use MONITORS entries that refer to environment variable names instead of embedding secrets. The integration screen can narrow a provisioned host list or disable an integration. It cannot replace an endpoint, credential, datasource or command. Store all deployment credentials outside Git. Never expose a local admin demo to the network.
