# Security Policy

## Reporting a Vulnerability

- **Public Open-Source Repositories:** Please use GitHub's **Private Vulnerability Reporting** in the repository's Security tab or email **security@nexartis.com** with reproduction steps, affected versions/commits, and any relevant proof. Do not disclose unpatched vulnerabilities in public issues or pull requests.
- **Private / Proprietary Repositories:** Report suspected vulnerabilities or confidential-information exposure privately to **security@nexartis.com**. Do not open a public issue and do not disclose outside authorized personnel.

## Hardware &amp; Media Safety Boundaries

- For bare-metal Apple Silicon tooling (`aurora-omarchy-bringup`), never bypass `speakerguardd` protection gates or publish unsanitized hardware receipts containing personal identifiers.
- For desktop studios (`open-creator-studio`, `showrunner-media-studio`, `aimvc-omarchy`), local loopback bridges enforce `0600` permissions, per-launch nonces, and root path containment.
