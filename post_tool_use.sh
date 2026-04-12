#!/usr/bin/env bash
# cc-monitor PostToolUse hook
# Place in .claude/settings.json as a PostToolUse hook command.
# Sends tool event to monitor daemon.

INPUT=$(cat)

HOOK_LOG="${HOME}/.claude/cc-monitor-hook-client.log"
HOOK_URL="http://127.0.0.1:7723/hook"

log_hook() {
    printf '%s %s\n' \
        "$(date '+%Y-%m-%dT%H:%M:%S%z')" \
        "$1" >> "$HOOK_LOG" 2>/dev/null || true
}

PARSED=$(printf '%s\n' "$INPUT" | python3 -c "
import sys, json, time

try:
    data = json.load(sys.stdin)
except:
    data = {}

# tool_input is intentionally omitted: it may contain passwords, API tokens,
# or other secrets embedded in Bash commands and file paths.
event = {
    'hook_type':   'PostToolUse',
    'tool_name':   data.get('tool_name', ''),
    'session_id':  data.get('session_id', ''),
    'timestamp':   time.time(),
    'tool_response': str(data.get('tool_response', ''))[:200],
}
print(json.dumps({
    'payload': event,
    'tool_name': event['tool_name'],
    'session_id': event['session_id'],
}))
" 2>/dev/null)

if [ -n "$PARSED" ]; then
    PAYLOAD=$(printf '%s\n' "$PARSED" | python3 -c "import sys, json; print(json.dumps(json.load(sys.stdin)['payload']))" 2>/dev/null)
    TOOL_NAME=$(printf '%s\n' "$PARSED" | python3 -c "import sys, json; print(json.load(sys.stdin).get('tool_name', ''))" 2>/dev/null)
    SESSION_ID=$(printf '%s\n' "$PARSED" | python3 -c "import sys, json; print(json.load(sys.stdin).get('session_id', ''))" 2>/dev/null)
    HTTP_CODE=$(curl -s -X POST "$HOOK_URL" \
        -H "Content-Type: application/json" \
        -d "$PAYLOAD" \
        --max-time 1 \
        -o /dev/null \
        -w "%{http_code}" 2>/dev/null || true)
    if [ "$HTTP_CODE" = "200" ]; then
        log_hook "sent tool=${TOOL_NAME:-unknown} session=${SESSION_ID:-unknown} http=200"
    else
        log_hook "send_failed tool=${TOOL_NAME:-unknown} session=${SESSION_ID:-unknown} http=${HTTP_CODE:-n/a}"
    fi
else
    log_hook "parse_failed"
fi

# Always exit 0 so Claude Code is not blocked
exit 0
