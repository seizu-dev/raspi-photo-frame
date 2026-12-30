# Dev Container

階層1（`SPECIFICATION.md` 10.3）。x86 / X11 / VNC 上で UI レイアウトとロジック層を
確認するための環境。ARM 挙動・KMSDRM・メモリ実態は確認できない
（`docker compose build` の既定ターゲット `runtime` はこの構成に一切依存しない）。

## 起動

1. VS Code で「Dev Containers: Reopen in Container」（初回は Rebuild）。
2. `postStartCommand` が VNC 一式（Xvfb + fluxbox + x11vnc + noVNC）を自動起動する。
3. ブラウザで `http://localhost:6080/vnc.html?show_dot=true` を開くと 1024x600 のデスクトップが見える。
4. コンテナ内で `python main.py` を実行して確認する。

## 実行ユーザー

ホストの Docker に合わせて、`.env` の `DEV_USER` で切り替える
（`docker-compose.dev.yml` の `user: "${DEV_USER:-root}"`。`devcontainer.json` は
`remoteUser` を書かず、このユーザーをそのまま使う）。変更後は「Rebuild Container」する。

| ホストの Docker | `DEV_USER` | 理由 |
| --- | --- | --- |
| rootless Docker | 未設定（root） | コンテナの root がホストの実行ユーザーに対応付くため、ワークスペースに書き込め、作成ファイルの所有者もホストユーザーになる。`app`（uid 1000）だとホスト側では subuid（例: 100999）扱いになり書き込めない |
| rootful Docker（Linux） | `app` | VS Code が `app` の UID をホストユーザーに合わせる（`updateRemoteUserUID`）。root のままだと作成ファイルがホスト側で root 所有になる |
| Docker Desktop（Windows / macOS） | どちらでもよい | ファイル共有側で所有者の差を吸収する |

- dev 専用の設定であり、本番（`docker-compose.yml` の `user: "1000:1000"`）とは無関係。
- root で動かすと、権限まわりの不具合（例: `/cache` に書き込めない）は本番と違って再現しない。
- `docker exec` 経由のプロセスは dockerd の umask 0000 を引き継ぐ。シェル（`/etc/bash.bashrc`・
  `/etc/profile`）と `start-vnc.sh` では 022 に戻しているが、VS Code のエディタ・拡張機能が
  直接作るファイルは 0666 になりうる。

## Sharing your host Claude Code config (optional)

The container mounts a Claude Code config directory at `/claude-config` and sets
`CLAUDE_CONFIG_DIR=/claude-config`, so it works whether the dev container runs as
`root` or `app` (see the section above).

- **Default:** an isolated, writable Docker **named volume** (`claude-config`).
  Nothing on your host is read or modified. The in-container config persists
  across rebuilds.
- **Opt in to your host config:** point the mount at your host `~/.claude` so the
  container reuses your login, settings, agents, commands, skills, and MCP auth.

### How to opt in

1. Copy `.env.sample` to `.env` (if you haven't already) and set the path to your
   host `~/.claude`:

   | Host                     | Example value                  |
   | ------------------------ | ------------------------------ |
   | Linux / macOS / WSL      | `/home/you/.claude`            |
   | Windows (Docker Desktop) | `C:\Users\you\.claude`         |

2. Run **Dev Containers: Rebuild Container**.

This works identically on macOS, Linux, WSL, and Windows — it relies only on
Docker Compose variable interpolation (`${HOST_CLAUDE_DIR:-claude-config}`) and
runs **no host-side shell scripts**, so the host shell (cmd / PowerShell / sh)
does not matter.

### Notes

- Login credentials live in `~/.claude/.credentials.json` (inside `~/.claude`),
  so sharing this directory alone carries your login into the container.
  Logging out inside the container also logs you out on the host.
- `~/.claude.json` (history, user-scoped MCP servers) is **not** mounted. Add a
  second mount in `docker-compose.claude.yml` if you need it.
- Conversation history is keyed by filesystem path; the in-container project path
  differs from the host path, so past history won't fully line up.
