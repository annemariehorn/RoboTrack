# Deploy RoboTrack

The public dashboard, https://robotrack.annemariehorn.com, runs on a small Linux server with Docker Compose. The server runs the whole pipeline (Kafka, PostgreSQL, the producer, all three consumers, the retention service, the real-robot replay, the nightly Prefect checks, the read-only API and Streamlit) around the clock, behind an HTTPS proxy that sends `/api` to the API and everything else to the dashboard.

## One-time setup

You need a Linux server (Ubuntu 24.04, about 4 GB of RAM or more, x86 or ARM64) with a public IP. Two tested options:

- **Option A — Oracle Cloud Always Free ($0).** An Ampere ARM server that is free indefinitely. Oracle requires a credit card at sign-up for identity verification. Free capacity is sometimes unavailable in busy regions; if every availability domain reports *Out of capacity*, upgrading the account to **Pay As You Go** usually gets you a server right away, and Always Free resources stay free on it (set a small budget alert under Billing to be safe). Oracle may also reclaim Always Free servers it considers idle (CPU, network and memory all under 20% for 7 days) on free-only accounts. The live server uses about 1.3–1.4 GB of its 4 GB (roughly a third) with two weeks of data stored and the fault classifier loaded, plus about 350 MB for Prefect, above that line.
- **Option B — Hetzner Cloud (about €6/month).** Simplest and most predictable. Use it if Oracle sign-up or capacity fails.

### Option A: create an Oracle Cloud Always Free server

1. Sign up at https://www.oracle.com/cloud/free/. Choose the **home region** closest to you (it cannot be changed later).
2. In the console: **Compute → Instances → Create instance**.
   - **Image:** Change image → **Canonical Ubuntu 24.04**.
   - **Shape:** Change shape → **Ampere** → **VM.Standard.A1.Flex**, **1 OCPU, 4 GB memory**. It should show *Always Free-eligible*.
   - **Networking:** create a new virtual cloud network with a **public subnet**, and keep **Automatically assign public IPv4 address** on.
   - **SSH keys:** choose **Generate a key pair for me** and **Save private key**.
   - If you see *Out of capacity*, pick another availability domain or try again later.
3. Open ports 80 and 443 in Oracle's network firewall: on the instance page, open the **subnet**, then its **security list** (the default one), and **Add Ingress Rules**: Source CIDR `0.0.0.0/0`, IP protocol **TCP**, destination port range `80,443`.
4. Copy the instance's **public IP address**.
5. Log in from a terminal on your laptop (the user is `ubuntu`):

   ```bash
   chmod 600 ~/Downloads/ssh-key-*.key
   ssh -i ~/Downloads/ssh-key-*.key ubuntu@<server-ip>
   ```

The setup script also opens 80/443 in the firewall rules that Oracle's Ubuntu image ships with, so step 3 is the only console firewall change.

### Option B: create a Hetzner Cloud server

1. Sign up at https://www.hetzner.com/cloud and create a project.
2. **Add Server**: location **Nuremberg, Falkenstein or Helsinki** (lowest prices); image **Ubuntu 24.04**; type **Cost-Optimized CX23** (2 vCPU, 4 GB RAM, 40 GB disk; about €6/month including the IPv4 address in December 2026 — confirm the price shown); keep **Public IPv4** on. Without an SSH key, Hetzner emails a root password.
3. Copy the **IPv4 address** and log in with `ssh root@<server-ip>`.

### Point the subdomain at the server (Wix)

Go to the Domains page of your Wix account (https://manage.wix.com/account/domains), click the **Domain Actions** menu (⋯) next to annemariehorn.com and choose **Manage DNS Records**. In the **A (Host)** section click **+ Add Record** (click **Got it** if a warning appears) and enter:

| Host name | Value | TTL |
|---|---|---|
| `robotrack` | the server's public IP address | 1 hour |

Click **Save**, then **Save Changes**. This only adds `robotrack.annemariehorn.com`; the main website is unchanged. If the domain is registered elsewhere and only connected to Wix, add the same A record at that registrar instead.

### Run the setup command on the server

While logged in to the server, paste:

```bash
curl -fsSL https://raw.githubusercontent.com/annemariehorn/RoboTrack/main/deploy/vps/setup.sh | sudo bash -s -- robotrack.annemariehorn.com
```

The script installs Docker, opens only SSH, HTTP and HTTPS in the server firewall, adds swap, clones the repository to `/opt/robotrack`, generates the database passwords (the owner's and the API's read-only user's) and Prefect credential in `/opt/robotrack/.env`, builds and starts every service, and installs the automatic-deployment timer. The first build takes about 5–10 minutes. It prints the server's public IP and the dashboard address when done.

### Check it

Open https://robotrack.annemariehorn.com. The HTTPS certificate is issued automatically once the DNS record resolves, which can take a few minutes after adding it. The dashboard shows **LIVE** within about a minute of the pipeline starting, and https://robotrack.annemariehorn.com/api/health reports `"status":"ok"`.

## Day-to-day

- **Deploying changes:** push to `main`. After GitHub Actions passes, the server picks up the commit within 5 minutes. Nothing else to do. If the HTTPS proxy's config (`deploy/vps/Caddyfile`) changed, the deploy script restarts just the proxy, since Caddy only reads its config at startup.
- **Force a redeploy:** on the server, `sudo /opt/robotrack/deploy/vps/update.sh --force` (restarts every service; normal deploys restart only what changed)
- **See what is running:** `cd /opt/robotrack && sudo docker compose -f docker-compose.yml -f deploy/vps/compose.vps.yml ps`
- **Read logs:** add `logs --tail=100 producer` (or `storage`, `analytics`, `maintenance`, `retention`, `api`, `dashboard`, `real-producer`, `real-consumer`, `flows`, `prefect-server`, `caddy`) to the same command.
- **Real robot data:** on first start, `real-producer` downloads the 1.1 GB voraus-AD file into the `voraus-data` volume (resuming if interrupted) and prepares it, which takes a few minutes; the dashboard's Real robot panel says so until the first cycles arrive. If the download fails it retries every 10 minutes. `REAL_DATA_SOURCE=off` in `.env` turns the replay off.
- **Open Prefect's UI** (nightly runs, their logs and retries): it only listens on the server itself. From your computer, run `ssh -i <your-key> -L 4200:localhost:4200 ubuntu@<server-ip>`, keep that session open, and browse to http://localhost:4200. Sign in with the `PREFECT_API_AUTH_STRING` value from the server's `.env`, which you can print with `sudo grep PREFECT_API_AUTH_STRING /opt/robotrack/.env`. The setup and deploy scripts generate it.
- **Score a day again:** `sudo docker compose -f docker-compose.yml -f deploy/vps/compose.vps.yml exec flows prefect deployment run robotrack-nightly/nightly --param day=2026-12-19`
- **When the site goes down:** a free [UptimeRobot](https://uptimerobot.com) account checks the site from outside every 5 minutes and emails you when something is wrong, and again when it recovers. Set up two monitors:
  - a **Keyword** monitor on `https://robotrack.annemariehorn.com/api/health?max_age=180` that alerts when the keyword `"status":"ok"` does not exist. This catches the server, the HTTPS proxy or the API going down, and the pipeline stopping. `max_age=180` allows 3 minutes without a new reading, so the minute a deploy pauses the data doesn't send an alert (without it, the endpoint reports `stale` after 15 seconds).
  - an **HTTP(s)** monitor on `https://robotrack.annemariehorn.com/_stcore/health`, the dashboard's own health check.

  To check by hand, for example after a deploy, run the [uptime workflow](../.github/workflows/uptime.yml) from the Actions tab (*Uptime check*, then *Run workflow*). It checks the same things, and if any fails for over a minute it opens a GitHub issue labelled `site-down` that mentions you; a later run that passes closes it. To check a different address, set a repository variable `SITE_URL`. It isn't on a schedule because GitHub ran its 5-minute schedule only about once a day.
- **Deployment history:** `sudo journalctl -u robotrack-update --since today`
- **Updates to Ubuntu:** every month or two, run `sudo apt update && sudo apt upgrade -y && sudo reboot`. The site is down for 2–3 minutes and every service restarts by itself.

## Storage

At the default rate the pipeline produces about 1 million events per day. The retention service deletes raw and derived rows older than `RETENTION_DAYS` (14 by default, set in `.env`) and records them in the `pipeline_totals` table, so the dashboard's **Events, last 14 days** figure stays exact and levels off once two weeks of data are stored. Kafka keeps 24 hours of messages, and each container's logs are capped at 30 MB. Two weeks of data takes about 25 GB including the operating system: the live server's 45 GB Oracle disk sits near 55% once full (a 40 GB Hetzner disk also fits), and usage stays flat after that because PostgreSQL reuses the space of pruned rows.

## Moving to another host

Any Ubuntu server with about 4 GB of RAM works: run the same setup command there, then change the Wix A record to the new IP. The public URL stays the same. Data restarts from zero on the new server. Delete the old server afterwards (on Hetzner this stops the charges).
