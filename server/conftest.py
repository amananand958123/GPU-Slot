"""Test environment. Must load before any test module imports app."""
import os
os.environ.setdefault("GS_USER_PREFIX", "gt")      # never collide with live lease users (gs<N>) when run on the server
os.environ.update(GS_ADMIN_PASSWORD="pw", GS_KILL_GRACE="1", GS_TICK="0", GS_WORK="/tmp/gs-test-work", GS_WD_INTERVAL="0", GS_DISK_INTERVAL="0",
                  GS_MAX_UPLOAD="1000", GS_MAX_DISK_GB="0.000001", GS_MAX_LOG_MB="0.0005")
