# Database Replication Design

## Current approach
Our PostgreSQL cluster uses streaming replication with WAL shipping to two hot standbys.
Replication lag alarms fire when lag exceeds 30 seconds. Failover is manual and performed by the on-call engineer.

## Proposal B (2026)
Switch to logical replication for the reporting replica only, so analytics queries never block WAL replay.
Risk: logical replication does not replicate DDL; schema changes must be applied to both sides.
