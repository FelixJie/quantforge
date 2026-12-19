# QuantForge production releases

This branch distributes deployment tools and explicitly approved application releases. A manifest with sequence 0 installs no application. Changes on master are never deployed by the receiver on their own.

## Trust model

Restrict pushes to qf-production to trusted production maintainers. Anyone who can update this branch can deploy application code with the service account's privileges. Never push .env files, credentials, user data, database files or development caches. This repository is public. The receiver uses HTTPS and a digest to check the downloaded payload. Branch access controls enforce publisher trust. A checksum is not a publisher signature.

## One-time server setup

Use an existing systemd installation at /opt/quantforge, with a non-root quantforge.service running from its editable Python 3.12+ virtualenv, Nginx on port 80 and the API on loopback port 8000. Check database backups before changing production. The system Python at /usr/bin/python3 must be 3.6 or newer. Outbound HTTPS to api.github.com and raw.githubusercontent.com is required. Obtain receiver.py from a reviewed commit and check its SHA-256 against the independently supplied digest before running it as root.

    sudo /usr/bin/python3 -I -S receiver.py check SITE_IPV4
    sudo /usr/bin/python3 -I -S receiver.py install SITE_IPV4

Installation creates a root-owned local receiver and quantforge-release.timer. It checks for an approved release immediately and roughly every three minutes. The receiver never self-updates. Pending sequence 0 leaves the production app unchanged. A new release stops and starts the application briefly. This updater replaces src/quantforge and web/dist, and adds missing default config, strategies and plugins. It preserves existing custom settings, data, environment and virtualenv. Dependency changes require separate maintenance if the preflight check fails.

## Test first, then release

Use Python 3.12+, Git, npm and a working tree of FelixJie/quantforge. Keep these tools in a separate directory. Build only from a verified master tip. Run tests and smoke-test the isolated preview. Review release.json and its digest. Get explicit user approval for this exact candidate before pushing. If the source, candidate digest or release sequence changes, repeat staging and approval.

    python3 /path/to/tools/publish.py build --source FULL_MASTER_SHA
    python3 /path/to/tools/publish.py push --source FULL_MASTER_SHA --approved-sha256 APPROVED_DIGEST

The push command creates a fast-forward release commit independently of the current checkout. The preview host and production host must use separate data and credentials. Check the target's /qf-release.json, /api/system/health, homepage and frontend assets before reporting production success. A branch push alone does not verify production.

## Operations

    sudo systemctl status quantforge-release.timer
    sudo journalctl -u quantforge-release.service -n 40 --no-pager
    sudo systemctl disable --now quantforge-release.timer
    sudo /usr/bin/python3 -I -S /opt/.quantforge-releases/receiver.py rollback

On a failed activation the receiver attempts to restore the previous application files, then checks the previous site. Failed sequence numbers are not retried automatically. Backups are kept under /opt/.quantforge-releases by sequence number. Monitor disk usage and retain known good backups. Manual rollback of the latest successful release pauses the timer. A code rollback does not restore database contents. Inspect the failed release before issuing a new sequence. After manual rollback, enable the timer again only when ready.
