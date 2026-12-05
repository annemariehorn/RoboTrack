#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 server for RoboTrack.
# Run as root on the server:
#   curl -fsSL https://raw.githubusercontent.com/annemariehorn/RoboTrack/main/deploy/vps/setup.sh | bash -s -- robotrack.example.com
# It installs Docker, a firewall and swap, starts the full pipeline behind
# HTTPS, and installs a timer that deploys each tested commit on main.
# Safe to run again (for example to change the hostname).
main() {
  set -euo pipefail
  local site=${1:?Usage: setup.sh <public hostname, e.g. robotrack.example.com>}
  local repo=${REPO_URL:-https://github.com/annemariehorn/RoboTrack.git}
  local dir=/opt/robotrack
  [ "$(id -u)" = 0 ] || { echo "Please run as root." >&2; exit 1; }
  export DEBIAN_FRONTEND=noninteractive

  echo "==> Installing packages"
  apt-get update -q
  apt-get install -y -q git curl ufw python3 > /dev/null
  if ! command -v docker > /dev/null; then
    curl -fsSL https://get.docker.com | sh
  fi
  systemctl enable --now docker

  echo "==> Firewall: allow SSH, HTTP and HTTPS only"
  ufw allow OpenSSH > /dev/null
  ufw allow 80/tcp > /dev/null
  ufw allow 443/tcp > /dev/null
  ufw --force enable > /dev/null

  if ! swapon --show | grep -q .; then
    echo "==> Adding 2 GB swap"
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile > /dev/null
    swapon /swapfile
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi

  echo "==> Fetching RoboTrack"
  if [ -d "$dir/.git" ]; then
    git -C "$dir" fetch --quiet origin main
    git -C "$dir" reset --quiet --hard origin/main
  else
    git clone --quiet "$repo" "$dir"
  fi
  cd "$dir"

  if [ ! -f .env ]; then
    cp .env.example .env
    sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 18)/" .env
  fi
  sed -i "s/^SITE_ADDRESS=.*/SITE_ADDRESS=$site/" .env
  chmod 600 .env

  echo "==> Building and starting the pipeline (first build takes a few minutes)"
  docker compose -f docker-compose.yml -f deploy/vps/compose.vps.yml up -d --build --remove-orphans

  echo "==> Installing automatic deployment (checks every 5 minutes)"
  cat > /etc/systemd/system/robotrack-update.service <<EOF
[Unit]
Description=Deploy the newest tested RoboTrack commit
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=$dir/deploy/vps/update.sh
EOF
  cat > /etc/systemd/system/robotrack-update.timer <<EOF
[Unit]
Description=Check for a new tested RoboTrack commit every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
EOF
  systemctl daemon-reload
  systemctl enable --now robotrack-update.timer > /dev/null

  local ip
  ip=$(hostname -I | awk '{print $1}')
  docker compose -f docker-compose.yml -f deploy/vps/compose.vps.yml ps --format 'table {{.Service}}\t{{.Status}}'
  cat <<EOF

RoboTrack is running.
  Server IP:  $ip
  Dashboard:  https://$site
If the dashboard does not open yet, check that the DNS A record for $site
points to $ip. The HTTPS certificate is issued automatically a minute or two
after DNS resolves.
EOF
}
main "$@"
exit
