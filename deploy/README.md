# Local read-only development deployment

**Linux Docker Engine on a single-user trusted machine only.** This is not an autonomous engine, a remotely accessible deployment, or a security boundary against other local users. The API has no authentication. Do not use on shared machines, publish either port, add a proxy, or expose the Docker daemon/socket. Containers share the host network namespace, can access host-network services, and receive no network isolation. Use only trusted images, source, dependencies and a trusted local database. Docker Desktop (including Windows/macOS and Linux Desktop's VM), rootless networking, remote daemons, and alternate runtimes are not supported by these instructions: host networking may not share the browser's loopback. Do not infer protection against local malware or other local processes.

The existing API binds `127.0.0.1` internally and rejects non-loopback Host headers; ordinary Compose bridge port publishing cannot reach that listener. A forwarding proxy would violate `backend/README.md`. On native Linux, host networking allows the unmodified API and browser to share loopback without a proxy. The web server is also explicitly bound to IPv4 loopback. There are no Compose published ports. Verify actual listeners and firewall behavior on your own system; do not run if either binds a non-loopback address or if your environment forwards loopback remotely.

## Start

1. Create a **consistent, standalone SQLite snapshot** of an existing Store database outside the repository, for example using SQLite's backup API. Do not copy an actively changing database file. The snapshot must be readable by numeric UID/GID `10001:10001` (including traversal permissions on its containing directories). Protect the snapshot from other users; it can contain sensitive data. Only that file is mounted, read-only. Live WAL databases/sidecars are not mounted or supported. An unavailable/incompatible database returns 503; the deployment does not create it.
2. From the repository root in a Linux shell:

   ```sh
   export EVOLVE_DATABASE=/absolute/path/to/snapshot.db
   docker compose -f deploy/compose.yaml up --build
   ```

   Open **http://127.0.0.1:3000** and enter an existing run ID. The browser calls **http://127.0.0.1:8000** directly. These exact addresses matter: the API permits only the configured browser origin and validates Host. Port conflicts prevent startup; stop the conflicting process rather than exposing other interfaces. `docker compose -f deploy/compose.yaml down` stops the services (the environment variable is also required for this command). Refresh the snapshot and recreate the API container to use newer data; never replace it while it is being read.

3. Check listeners (for example `ss -ltn`) and confirm both ports bind only to `127.0.0.1`. Check a known run's `/runs/<id>` response without recording sensitive IDs in shared logs. The server intentionally does not log request URLs. This is a manual validation, not a claim that a deployment was tested here.

The containers run as an unprivileged numeric user, with read-only root filesystems, all capabilities dropped, no-new-privileges, bounded tmpfs, process/memory/CPU limits, and no socket mount. Build-time npm installation uses network access and third-party packages pinned by the web lockfile. Base image tags can change; pin trusted image digests and review dependencies before relying on the build. No credentials are needed. The web build embeds its public API URL; changing an environment variable at runtime does not change it. Fixed ports and origin are intentional; changing them requires a coordinated rebuild and Compose edit.

Only the backend's limited read endpoints are connected. The UI does not create runs, provide complete reports, execute evolution, or implement time-machine replay. See `backend/README.md` and `apps/web/PROGRESS.md` for behavior and omissions. This deployment has not been end-to-end verified on native Linux.
