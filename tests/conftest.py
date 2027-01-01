import sys

# The receiver only runs on Linux (systemd, symlinks, uid checks).
collect_ignore = ["test_release.py", "test_server_http.py", "test_end_to_end.py"] if sys.platform == "win32" else []
