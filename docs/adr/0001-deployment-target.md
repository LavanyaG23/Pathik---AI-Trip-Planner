# ADR 0001: Initial deployment target

- Status: Accepted
- Decision: Use Render for the first hosted deployment.

## Context

Pathik is an early portfolio project. It needs a managed API runtime, PostgreSQL,
and Redis without requiring the project to maintain a large cloud infrastructure
stack before the core workflow is validated.

## Decision

Target Render web services with managed PostgreSQL and Redis. Keep the API
container portable so a later move to Cloud Run or another container platform
does not change domain or application code.

## Consequences

- The first deployment can use managed data services and a containerized API.
- Production deployment automation, secrets, and service provisioning still
  need to be configured in Render and GitHub.
- The local Compose configuration is for development only; its credentials are
  not suitable for deployment.
