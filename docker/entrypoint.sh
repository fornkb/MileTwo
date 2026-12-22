#!/bin/sh
# exec makes the app PID 1, so it receives SIGTERM and can release the worker lease.
set -eu
exec python -m app
