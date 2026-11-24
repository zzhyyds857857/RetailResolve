"""Atomic Redis mutations for versioned conversation memory.

Every mutation gets an opaque version, including the first append after expiry.
The outbox has no session TTL: a successful Chroma upsert acknowledges one field.
"""

MEMORY_TTL_SECONDS = 86400
MAX_PENDING_EPISODES = 16
RECENT_AFTER_COMPRESSION = 5

# KEYS: working list, version. ARGV: message, new version, TTL.
APPEND = """
-- Fail on an invalid version key type before pushing a message.
redis.call('GET', KEYS[2])
local count = redis.call('LPUSH', KEYS[1], ARGV[1])
redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3])
redis.call('EXPIRE', KEYS[1], ARGV[3])
return count
"""

# KEYS: working list, summary, version, outbox hash.
# ARGV: snapshot version, snapshot summary, snapshot size, new summary,
#       episode ID, episode JSON, TTL, outbox capacity, newest messages to keep.
# Validate reads and limits before writing. LTRIM keeps existing list entries,
# so there is no interval where a deleted list has to be rebuilt.
COMPRESS = """
if redis.call('GET', KEYS[3]) ~= ARGV[1]
    or (redis.call('GET', KEYS[2]) or '') ~= ARGV[2]
    or redis.call('LLEN', KEYS[1]) ~= tonumber(ARGV[3]) then
    return 0
end
if redis.call('HLEN', KEYS[4]) >= tonumber(ARGV[8]) then
    return -1
end
redis.call('HSET', KEYS[4], ARGV[5], ARGV[6])
redis.call('SET', KEYS[2], ARGV[4], 'EX', ARGV[7])
redis.call('SET', KEYS[3], ARGV[5], 'EX', ARGV[7])
redis.call('LTRIM', KEYS[1], 0, tonumber(ARGV[9]) - 1)
redis.call('EXPIRE', KEYS[1], ARGV[7])
return 1
"""
