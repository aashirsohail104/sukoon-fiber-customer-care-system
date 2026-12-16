-- Local/dev-only reset helper for re-applying the canonical appendix schema.
-- Drops ONLY the five synthetic application tables; LangGraph checkpoint
-- tables (checkpoints, checkpoint_blobs, checkpoint_writes) are NOT dropped.
drop table if exists credits, ticket_events, tickets, outages, customers cascade;
