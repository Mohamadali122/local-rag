# Architecture Proposal A — Event Bus

Use a single Kafka cluster as the event backbone. Services publish domain events; consumers own their read models.
Estimated cost: 3 brokers. Main risk: operational complexity for a team of four engineers.
Decision status: rejected in review on 2026-03-14 because the team lacks Kafka experience.
