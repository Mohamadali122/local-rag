# Legacy MySQL Replication (billing cluster)

## Topology
The billing database still runs on MySQL 8 with classic asynchronous binlog replication from one primary to three
replicas in the same rack. This cluster is separate from the PostgreSQL cluster described in the architecture folder
and is scheduled for retirement once billing moves to the shared platform.

## Monitoring
Seconds_Behind_Source is scraped every 15 seconds. The replication lag alert for the billing cluster fires only when
lag stays above 120 seconds for five consecutive minutes, because nightly batch jobs routinely push lag to 90 seconds.
Disk space on replicas is monitored separately.

## Failover
Failover is automatic: Orchestrator promotes the most up-to-date replica within about 40 seconds and updates the
ProxySQL routing table. Humans are paged afterwards to verify data consistency.
