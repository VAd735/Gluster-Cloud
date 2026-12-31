
#!/usr/bin/env bash
set -euo pipefail

mountpoint -q /mnt/gv0-host || { echo "ERR: /mnt/gv0-host not mounted"; exit 1; }

for h in gluster-node-1 gluster-node-2 gluster-node-3; do
  ssh -o BatchMode = yes "$h" "test -d /data/glusterfs/brick1/gv0/uploads"
done

echo "OK: mount + 3 bricks reachable"
