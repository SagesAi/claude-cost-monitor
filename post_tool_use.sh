#!/usr/bin/env bash
# cc-monitor PostToolUse hook
# Place in .claude/settings.json as a PostToolUse hook command.
# Sends tool event to monitor daemon.

INPUT=$(cat)

HOOK_URL="http://127.0.0.1:7723/hook"
TIMESTAMP=$(date +%s.%N 2>/dev/null || date +%s)

PAYLOAD=$(printf '%s\n' "$INPUT" | python3 -c "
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
print(json.dumps(event))
" 2>/dev/null)

if [ -n "$PAYLOAD" ]; then
    curl -s -X POST "$HOOK_URL" \
        -H "Content-Type: application/json" \
        -d "$PAYLOAD" \
        --max-time 1 \
        -o /dev/null 2>/dev/null || true
fi

# Always exit 0 so Claude Code is not blocked
exit 0
