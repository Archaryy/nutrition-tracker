"""Start the app on port 8001, or the next free port if that one is taken.

Run:  python run.py
Pick a different starting port with the PORT environment variable (PowerShell: $env:PORT=9000).
"""
import os
import socket

import uvicorn


def free_port(start):
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:      # nothing is listening there
                return port
    raise SystemExit(f"No free port found from {start} to {start + 49}.")


if __name__ == "__main__":
    port = free_port(int(os.environ.get("PORT", "8001")))
    print(f"Open http://127.0.0.1:{port}")
    uvicorn.run("main:app", host="127.0.0.1", port=port, reload=True)
