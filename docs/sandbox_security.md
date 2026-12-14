# Sandbox boundaries

The only executable operation is a page quota experiment in a new in-memory SQLite database. A non-root disposable Docker container receives a bounded integer. Application code reconstructs the expected plan and compares its digest. OPA is mandatory outside demo. The policy cannot enable alternate commands, package installation or production access. Preview runs locally and cannot be approved.

The runner uses a read-only root filesystem, a bounded temporary filesystem, no networking, no Linux capabilities, no privilege escalation, a PID limit, memory and CPU limits, and a 40-second host timeout. It mounts no host path or daemon socket. It records the runner identity, baseline, after metrics, test status, duration and execution output. Failure of cleanup stops processing. Unknown prior execution requires reconciliation. There is no general user script interface.

The experiment requires SQLITE_FULL reproduction, a successful write and read, preserved data, headroom, a matching limit and an in-memory database. These seven checks do not establish resistance to container escape. Docker shares the host kernel. The mutable local image tag, local daemon authority and lack of signed attestations prevent an enterprise isolation claim. Use a dedicated worker pool with a validated Kata microVM or gVisor runtime, pinned signed images, disposable disks, explicit host egress denial, independent logging and a cleanup reconciler. The stronger runtimes have not been tested here.

Every newly approved package includes the configuration patch and hashes. It is a record of synthetic validation. There is no deployment or production resolution claim.
