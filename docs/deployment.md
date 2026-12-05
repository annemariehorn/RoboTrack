# Deploy RoboTrack

The public dashboard, https://robotrack.annemariehorn.com, runs on a small Linux server with Docker Compose. The server runs the whole pipeline (Kafka, PostgreSQL, the producer, both consumers, the retention service and Streamlit) around the clock, behind an HTTPS proxy.

## One-time setup

### 1. Create the server (Hetzner Cloud, about 10 minutes)

1. Sign up at https://www.hetzner.com/cloud and create a project.
2. **Add Server** with these choices:
   - **Location:** Nuremberg, Falkenstein or Helsinki. The lowest-cost plans are offered in the European locations; the extra ~0.1 s page latency from the US is not noticeable.
   - **Image:** Ubuntu 24.04
   - **Type:** Cost-Optimized, **CX23** (2 vCPU, 4 GB RAM, 40 GB disk). Confirm the monthly price shown before creating (about €6/month including the IPv4 address in December 2026).
   - **Networking:** keep Public IPv4 on.
   - **SSH key:** optional. Without one, Hetzner emails a root password.
3. Create the server and copy its **IPv4 address**.

### 2. Point the subdomain at the server (Wix)

Go to the Domains page of your Wix account (https://manage.wix.com/account/domains), click the **Domain Actions** menu (⋯) next to annemariehorn.com and choose **Manage DNS Records**. In the **A (Host)** section click **+ Add Record** (click **Got it** if a warning appears) and enter:

| Host name | Value | TTL |
|---|---|---|
| `robotrack` | the server's IPv4 address | 1 hour |

Click **Save**, then **Save Changes**. This only adds `robotrack.annemariehorn.com`; the main website is unchanged. If the domain is registered elsewhere and only connected to Wix, add the same A record at that registrar instead.

### 3. Run the setup command on the server

From a terminal on your laptop, `ssh root@<server-ip>` (on first login Hetzner may ask you to change the emailed password), then paste:

```bash
curl -fsSL https://raw.githubusercontent.com/annemariehorn/RoboTrack/main/deploy/vps/setup.sh | bash -s -- robotrack.annemariehorn.com
```

The script installs Docker, enables a firewall (SSH, HTTP, HTTPS only), adds swap, clones the repository to `/opt/robotrack`, generates the database password in `/opt/robotrack/.env`, builds and starts every service, and installs the automatic-deployment timer. The first build takes about 5 minutes.

### 4. Check it

Open https://robotrack.annemariehorn.com. The certificate is issued automatically once the DNS record resolves, which can take a few minutes after adding it. The dashboard shows **LIVE** within about a minute of the pipeline starting.

## Day-to-day

- **Deploying changes:** push to `main`. After GitHub Actions passes, the server picks up the commit within 5 minutes. Nothing else to do.
- **Force a redeploy:** `ssh root@<server-ip> /opt/robotrack/deploy/vps/update.sh --force`
- **See what is running:** `cd /opt/robotrack && docker compose -f docker-compose.yml -f deploy/vps/compose.vps.yml ps`
- **Read logs:** add `logs --tail=100 producer` (or `storage`, `analytics`, `retention`, `caddy`) to the same command.
- **Deployment history:** `journalctl -u robotrack-update --since today`
- **Updates to Ubuntu:** run `apt update && apt upgrade` occasionally, or enable `unattended-upgrades`.

## Storage

At the default rate the pipeline produces about 1 million events per day. The retention service deletes raw and derived rows older than `RETENTION_DAYS` (14 by default, set in `.env`) and adds the number deleted to the `pipeline_totals` table, so the dashboard's **Events streamed** figure still counts every event since the pipeline started. Kafka keeps 24 hours of messages, and each container's logs are capped at 30 MB. Two weeks of data fits comfortably on the 40 GB disk.

## Moving to another host

Any Ubuntu server with about 4 GB of RAM works: run the same setup command there, then change the Wix A record to the new IP. The public URL stays the same. To stop paying for the Hetzner server, delete it in the Hetzner console.
