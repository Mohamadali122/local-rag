# Architecture Proposal C — Work Queue

Use RabbitMQ as a simple work queue between the web tier and the background workers instead of a full event bus.
Producers enqueue jobs; workers acknowledge them after completion; failed jobs go to a dead-letter queue after
five attempts. Estimated cost: two nodes in a mirrored setup.
Decision status: accepted on 2026-04-02 as the lighter alternative after the event-bus proposal was rejected.
Main risk: the queue becomes a hidden coupling point if job payloads are not versioned.
