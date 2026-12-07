import os
import sys
import redis
import hashlib

r = redis.Redis(
    host=os.getenv("REDIS_HOST", "localhost"),
    port=int(os.getenv("REDIS_PORT", "6379")),
    decode_responses=True,
)

def build_cache_key(incident_id: str, timeline_text: str, repo_context: str) -> str:
    fingerprint = hashlib.sha256(
        (timeline_text + repo_context).encode()
    ).hexdigest()

    return f"incident:{incident_id}:{fingerprint}"

def get_cached_report(key: str):
    #Caching is optional: if Redis is not reachable, behave as a cache miss
    try:
        return r.get(key)
    except redis.exceptions.RedisError:
        #stderr, not stdout: stdout carries the protocol when running as an MCP server
        print("Redis unavailable — skipping cache", file=sys.stderr)
        return None

def set_cached_report(key: str, report: str, ttl=3600):
    try:
        r.set(key, report, ex=ttl)
    except redis.exceptions.RedisError:
        pass
