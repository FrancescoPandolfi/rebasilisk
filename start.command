#!/bin/bash
# Double-click to start Rebasilisk. Close this window to stop it.
cd "$(dirname "$0")" || exit 1
PORT="${PORT:-8765}"

# If an earlier Rebasilisk is still running on this port, replace it so you always get the latest code.
for pid in $(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null); do
  if ps -p "$pid" -o command= | grep -q "server.py"; then
    kill "$pid"
    sleep 1
  else
    echo "Port $PORT is used by another program (pid $pid). Close it or start with PORT=8766."
    exit 1
  fi
done

python3 server.py
