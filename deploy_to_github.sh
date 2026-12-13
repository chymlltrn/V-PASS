#!/bin/sh
set -eu
cd "$(dirname "$0")"
cmp index.html docs/index.html
cmp dashboard.html docs/dashboard.html
cmp batch.html docs/batch.html
echo 'V-PASS V3.2 static sample is ready in docs/index.html. No Git changes were made.'
echo 'To publish the synthetic page, use the manual Deploy Pages workflow in a reviewed, clean repository.'
