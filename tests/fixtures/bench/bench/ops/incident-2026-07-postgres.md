# Incident report: reporting outage, 2026-07-18

## Summary
On 2026-07-18 the reporting dashboards were unavailable for most of the afternoon. Product analytics, finance
exports and the weekly KPI email were affected. No customer-facing writes were lost and the primary database stayed
healthy throughout. This report follows the blameless format: it describes what the systems did and what the people
involved knew at each moment, not who should have acted differently. The incident commander was the platform
on-call engineer for that week, supported by one database specialist and one analytics engineer who joined after
the first escalation. Communication happened in the incident channel and a status note was posted to the internal
status page twice. Customers were not notified because no external product depended on the reporting replica at
that time, although the partner portal team asked afterwards to be included in future notifications since their
own monthly statements are generated from the same reporting views. The total time from the first alert to full
recovery was 47 minutes, and the time to detect was under two minutes thanks to the existing lag alarm.

## Timeline
At 14:02 the replication lag alarm fired for the reporting standby. At 14:05 the on-call engineer confirmed that the
standby was connected and receiving WAL, so the network and the primary were ruled out early. At 14:11 dashboards
started timing out because queries on the standby were reading increasingly stale data and the analytics service
treats data older than ten minutes as an error. At 14:20 the database specialist joined and listed the active
sessions on the standby. One analytics session had been open for almost three hours, running a large join that
the finance team uses for quarter-end reconciliation. At 14:31 that session was cancelled after the finance team
agreed. WAL replay resumed immediately and the standby caught up within twelve minutes. At 14:49 dashboards were
healthy again and the incident was closed.

## Root cause
The root cause was a long-running analytics query on the hot standby combined with hot_standby_feedback being
enabled, which made the primary keep old row versions and forced the standby to pause WAL replay to avoid
cancelling the query. Replay paused for as long as the query ran, so lag grew without bound. The setting had been
enabled a month earlier to stop query cancellations, without anyone noting the trade-off in the runbook.

## Action items
Set statement_timeout to 15 minutes for the analytics role on the standby. Document the hot_standby_feedback
trade-off in the replication runbook. Evaluate Proposal B (logical replication for the reporting replica) so that
analytics queries can never block replay again. Add the partner portal team to the reporting incident contact list.
