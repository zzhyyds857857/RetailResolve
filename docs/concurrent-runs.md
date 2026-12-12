# PostgreSQL concurrent turns

A session owns a durable thread. A Run identifies one accepted HTTP send and binds one
attempt. Only the executor that created it may start work. A Runtime is a bounded
local cache. The previous safe checkpoint and publication must verify before work.

Use the registry transaction for key lookup, limits and dirty registration. Commit
completion with the safe anchor. Fence lost executors using their dedicated PostgreSQL
connection locks. Quarantine uncertainty without retrying or releasing reservations.
Verify with two Web processes, PostgreSQL, MCP stdio and scripted transport.
