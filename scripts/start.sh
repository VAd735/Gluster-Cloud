
#!/usr/bin/env bash
set -euo pipefail

PRIMARY_VOLFILE_SERVER="gluster-node-1"
BACKUP_VOLFILE_SERVER="gluster-node-2"
VOLUME_NAME="gv0"
MOUNT_POINT="/mnt/gv0-host"
APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../app" && pwd)"

sudo mkdir -p "$MOUNT_POINT"
if ! mountpoint -q "$MOUNT_POINT"; then
    sudo mount -t glusterfs \
        -o "backupvolfile-server=${BACKUP_VOLFILE_SERVER}" \
        "${PRIMARY_VOLFILE_SERVER}:/${VOLUME_NAME}" \
        "$MOUNT_POINT"
fi

cd "$APP_DIR"
exec python3 app.py
