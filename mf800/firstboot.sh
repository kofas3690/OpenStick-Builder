#!/bin/sh
# Runs once, before SSH starts.
set -e
ssh-keygen -A
resize2fs "$(findmnt -no SOURCE /)" || echo "Could not grow the root filesystem"
touch /var/lib/mf800-firstboot-done
