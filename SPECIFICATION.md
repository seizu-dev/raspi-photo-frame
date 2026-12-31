# pi-photo-frame 仕様書

## 1. プロジェクト概要

Raspberry Pi Zero 2 W とタッチディスプレイを使用し、セルフホスト型フォト管理ツール Immich と連携するデジタルフォトフレームを構築する。
人感センサーにより、人がいる時のみ画面を点灯させる省電力機能を搭載する。

本プロジェクトは先行プロジェクト `photo-frame`（Raspberry Pi 3 Model B / Kivy）の機能仕様を踏襲した作り直しであり、
**Zero 2 W (RAM 512MB) で動作させるための軽量化**を最大の目的とする。

### 1.1. photo-frame からの主な変更点

| 項目 | photo-frame | pi-photo-frame |
|---|---|---|
| ターゲット機 | Pi 3 Model B (1GB RAM) | **Pi Zero 2 W (512MB RAM)** |
| GUI フレームワーク | Kivy 2.3.1 | **pygame-ce** |
| ディスプレイ接続 | HDMI タッチパネル（バックライトは GPIO 26 で制御）+ USB タッチ | **mini HDMI + USB タッチ** |
| 画像リサイズ | 実行時にリサイズ | **キャッシュ時に解像度確定、実行時リサイズ廃止** |
| 実行形態 | systemd で直接起動 | **Docker コンテナ**（リモート管理 UI でリモート運用） |
| OS のビット数 | — | **ARM64 (64bit) で確定** |

---

## 2. ハードウェア構成

### 2.1. 主要機材

*   **メインボード**: Raspberry Pi Zero 2 W
    *   SoC: BCM2710A1 (Cortex-A53 quad core @ 1GHz)
    *   RAM: **512MB LPDDR2**（GPU と共有）
    *   GPU: VideoCore IV (OpenGL ES 2.0 / V3D)
    *   Wi-Fi: **2.4GHz 802.11 b/g/n のみ**（5GHz 非対応）
*   **ディスプレイ**: mini HDMI 接続ディスプレイ + USB タッチパネル
*   **センサー**: AM312 (PIR 人感センサー)
*   **その他**: microSD カード (16GB 以上推奨), 電源アダプタ

### 2.2. ディスプレイ接続に関する制約（重要）

**Raspberry Pi Zero 2 W には DSI コネクタが存在しない。**
Zero 2 W のポート構成は mini HDMI / micro USB OTG / micro USB 電源 / CSI-2 カメラ / microSD / 40pin GPIO であり、
DSI 接続のディスプレイ（Raspberry Pi 公式タッチディスプレイ等）は使えない。
（なお photo-frame が使っていたのは DSI ではなく HDMI パネルで、バックライトを GPIO 26 で制御していた。
2号機のパネルにはその配線が無い。）

このため本プロジェクトでは **mini HDMI 映像出力 + USB 接続タッチパネル** を前提とする。
タッチ入力は USB HID として認識されるため、`evdev` 経由で読み取り可能である。

### 2.2.1. ピクセルクロックの制約（実測・重要）

実機の構成は Pi の mini HDMI 端子に**変換アダプタ**を介してパネルを接続している。
このアダプタが高いピクセルクロックを通せず、**36.36MHz は通るが 40MHz は通らない**。

パネル自体は PC から 1024x600@60 (51.5MHz) / @75.8 (65MHz) で正常動作するため無罪であり、
**制約はアダプタ側にある**。詳細な切り分けは第9章 9-9 を参照。

このため `/boot/firmware/cmdline.txt` に以下の指定が**必須**である。

```
video=HDMI-A-1:1024x600MR@50e
```

結果として **1024x600 @ 49.61Hz / 36.36MHz** で動作する。
アダプタを交換できれば標準の 1024x600@60 に戻せる可能性がある。

### 2.3. 配線・接続 (GPIO)

GPIO ピン配置は Pi 3 Model B と同一の 40pin であり、photo-frame の配線をそのまま流用できる。
ただし AM312 の OUT は photo-frame のコードでは GPIO 17 だったが、本プロジェクトは GPIO 18 を使う。
環境変数 `PF_MOTION_SENSOR_GPIO`（既定 18）で変えられる（1号機は旧コードの 17 に合わせられる）。

*   **AM312 接続**（2026-09-03、実機に実配線して確認済み）:
    *   VCC -> 物理17番ピン (3V3)
    *   OUT -> 物理12番ピン (GPIO 18)
    *   GND -> 物理14番ピン
    *   VCC を 5V ではなく 3.3V にしたのは、**OUT の High が電源電圧を超えないため
        GPIO へ 5V がかかる心配が無い**から。AM312 の OUT High が VCC 追従か 3.3V 固定か
        確証が取れなかったため、確証の要らない側に倒した。
    *   AM312 のピン並び順はロットで異なる。配線前に基板のシルク印刷で確認すること。
    *   階層2（実機ホスト直実行）・階層3（実機コンテナ）の双方でエッジ検知の実動作を確認済み。

### 2.4. ネットワーク帯域の制約

Zero 2 W は 2.4GHz 帯のみの Wi-Fi であり、Pi 3 Model B（5GHz 対応）より実効帯域が劣る。
Immich からの画像取得は帯域制約を前提とし、**原寸画像を取得しない**設計とする（第6章参照）。

---

## 3. ソフトウェア構成

### 3.1. OS・環境

*   **OS**: Raspberry Pi OS Lite **64bit (ARM64 / aarch64)**
    *   実機が既に ARM64 で稼働しているため確定。当初検討していた 32bit との比較は行わない。
*   **デスクトップ環境**: なし（X11 / Wayland を導入しない）
*   **Graphics Backend**: SDL2 の **KMSDRM** ドライバ（`SDL_VIDEODRIVER=kmsdrm`）
    *   コンソールから直接 DRM/KMS 経由で描画し、ウィンドウシステムを介さない
    *   `config.txt` で Full KMS ドライバ（`dtoverlay=vc4-kms-v3d`）が有効であることが前提
        （現行の Raspberry Pi OS では既定で有効）
*   **レンダードライバ**: **`SDL_RENDER_DRIVER=opengles2` の指定が必須**
    *   既定の `opengl` では**テクスチャ描画が黙って無視され、画面に何も出ない**（第9章 9-10）
    *   VideoCore IV が対応するのは OpenGL ES 2.0 のみ
*   **表示モード**: **1024x600 @ 49.61Hz**（`cmdline.txt` の `video=HDMI-A-1:1024x600MR@50e` による）
    *   標準の 1024x600@60 は変換アダプタのクロック上限を超えるため使えない（第2.2.1節）
    *   垂直同期が 49.61Hz のため、アニメーションの視覚的上限は約 50fps
*   **実行形態**: **Docker コンテナ**（第3.4節参照）
    *   実機には既に Docker とリモート管理 UI のエージェントが導入済みで、リモート運用されている。

### 3.2. アプリケーションフレームワーク

**pygame-ce** を採用する。

#### 採用理由

1.  Kivy と同じ **SDL2** 上に構築されているため、KMSDRM・タッチ入力まわりの知見と実機設定を流用できる。
2.  Kivy が持つ重量物 —— Kv 言語パーサ、プロパティ/バインディングシステム、独自イベントループ、グラフィックス命令ツリー ——
    を丸ごと排除でき、常駐メモリと起動時間の双方に効く。
3.  CPython 上で動作するため、`requests` / `Pillow` および photo-frame のロジック層資産をそのまま活用できる。

#### 不採用とした候補

*   **Kivy 継続**: 移植コストは最小だが、フレームワーク本体の重量に削減の天井がある。
*   **LVGL**: ライブラリ本体は極めて軽量で、v9 系では DRM + EGL/GLES によるハードウェアアクセラレーションにも対応する。
    しかし **CPython バインディングが beta 段階**（PyPI `lvgl` 0.1.1b0）であり、成熟しているのは MicroPython バインディングの方である。
    MicroPython を採用すると `requests` / `Pillow` および既存ロジック層（約 1,300行）が使用できなくなる。
    また LVGL の footprint 優位（数百KB）は、CPython インタプリタと画像バッファが支配的な本構成では誤差の範囲に収まる。
*   **DRM/framebuffer 直描画**: 最軽量だが UI 実装コストが過大で、クロスフェードが CPU 合成となり性能面のリスクが高い。
*   **Slint**: 組み込み向けで有望だが、Python バインディングで Pi の KMS 上に載せる実績情報が乏しい。

**S3 互換ストレージ連携**（GCS の XML API で検証。MinIO・R2 等は未検証）

*   **有効化**: `PF_PHOTO_PROVIDER=s3`。`S3_ENDPOINT_URL` / `S3_BUCKET` /
    `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` が必須、`S3_PREFIX`（ルート。末尾 `/`）と
    `S3_REGION`（既定 `auto`）は任意。**追加依存は無い**（SigV4 署名は `hmac` / `hashlib`、
    通信は `requests`）。**GET のみ・path-style（`<endpoint>/<bucket>/<key>`）のみ**で、
    仮想ホスト形式は実装しない。
*   **フォルダ構成**: `ListObjectsV2`（`delimiter=/`）の共通プレフィックスをアルバムとして扱う
    （名前順）。ルート直下に画像が直接あれば「未分類」（`album.s3_root`）を先頭に置く。
    再帰しない。`/` で終わるサイズ0のフォルダ用オブジェクト（コンソールで作ったフォルダ）
    と `.` 始まりの名前は除外する。
*   **写真ソース**: 指定アルバム / デイリーピックアップのみ（`supports_favorites = False`）。
*   **対応形式・画像の取得**: ローカルと同じ（JPEG / PNG / WebP / HEIC / HEIF。HEIC/HEIF は
    タイル単位デコード〈9-12〉。libheif が使えない環境ではスキップ。
    原本モードで、形式別の画素上限・EXIF の向き補正・quality 95 / 4:4:4）。原本は
    ストリーミングで取得し 40MB を超えたら中断する。
    40MB 超で弾いたキーはプロセス内で記憶し再取得しない。**画素上限で弾かれた原本は
    一巡ごとに再取得される（既知の制約。判定が `photo_cache` 側で取得元から見えないため）。**
*   **アセット ID**: ローカルと同じ形式（ETag 由来8文字 + キーの base64、長いキーはハッシュ +
    プロセス内の対応表）。オブジェクトを差し替えると ETag が変わりキャッシュキーも変わる。
    符号化は `src/provider_util.py` に共用部品として置く。
*   **署名とクエリ**: requests の `params=` は使わず、署名の正規化と同じ符号化（空白は `%20`）で
    URL を自前で組む（`params=` だと空白が `+` で送られ、空白を含むキーで署名が合わない）。
    アクセスキー・署名・Authorization ヘッダ・バケット名はログに出さない
    （エラー応答は `<Code>` だけ拾う）。
*   **更新の反映**: `rescan_on_load = False`（通信が高価なため Immich / Drive と同じ）。
    写真リストは `cache_lifetime_hours` の間キャッシュされ、追加した写真は失効後に反映される。
    通信エラーは `ProviderError` で、失効キャッシュへフォールバックする。
*   **撮影日時**: 一覧では分からない（原本を開かないと読めない）ため、**キャッシュ作成時に
    原本の EXIF `DateTimeOriginal` を読み、`<asset_id>.date`（ISO 文字列）という補助ファイルを
    写真本体と同じディレクトリへ残す**。`PhotoCache.get_cached_date()` で読み、
    スライドショーの先読みワーカーが写真リストの `date` が空のときだけ引いて補う
    （リスト JSON は書き換えない）。`originals=False`（Immich）では作らない。
    `.date` は容量計算・LRU の対象外で、上限削除で写真が消えたときに孤児を掃除する。
    PNG は `info['exif']` だけを読み、`getexif()` による全画素デコードを避ける。
    先読みが間に合わない初回は日付が出ないことがある。
*   **表紙**: 名前順の先頭画像（JPEG 優先）。`cache_lifetime_hours` 超過で取り直す。
*   **外向き通信の課金**: クラウド側のダウンロードには egress 料金がかかりうる。
    写真は原本を一度取得してキャッシュするが、利用前に料金表を確認すること。

### 3.3. 主要ライブラリ

**写真取得元は `src/photo_provider.py` の `PhotoProvider` Protocol で抽象化している。**
実装済みは Immich（`src/immich_api.py`）・Google Drive（`src/gdrive_api.py`）・
ローカルフォルダ（`src/local_api.py`）・S3 互換ストレージ（`src/s3_api.py`）の4つで、環境変数 `PF_PHOTO_PROVIDER`（既定 `immich`）で選択する
（`.claude/plans/abundant-weaving-kernighan.md`）。Immich 単体での挙動・
キャッシュのファイルパスは抽象化前と一切変わらない。

*   `pygame-ce` — GUI / 描画
*   `requests` — Immich API / Google Drive REST API 通信
*   `Pillow` — 画像デコード・リサイズ（キャッシュ生成時）
*   `gpiod` — 人感センサー（libgpiod v2 の公式バインディング）。
    `lgpio` は cp313 aarch64 の wheel が無く、Dockerfile に builder ステージが
    必要になるため採用しない。`gpiod` の wheel は libgpiod を static link しており、
    apt の追加パッケージも要らない。
*   `evdev` — タッチ入力（SDL2 で取得できない場合のフォールバック）
*   `google-auth` — Google Drive のサービスアカウントのトークン取得のみに使う
    （`PF_PHOTO_PROVIDER=gdrive` のときだけ。`google-api-python-client` は使わず
    REST 呼び出し自体は `requests` で直接行う）。`src/gdrive_api.py` はこのモジュール
    自体を遅延 import するため、Immich のみを使う環境（実機の既定構成）の
    常駐メモリ・起動コストには影響しない。

### 3.4. コンテナ実行構成

アプリケーションは **Raspberry Pi Zero 2 W 上の Docker コンテナ**として稼働させる。
実機には既に Docker とリモート管理 UI のエージェントが導入されており、リモート運用されている。

#### 採用の利点

*   リモート管理 UI 経由でリモートから再デプロイ・ログ確認・再起動ができる。
*   **正規のビルド経路は GitHub Actions。** `v*` タグを push すると
    `ubuntu-24.04-arm`（公開リポジトリで無料・GA の arm64 ホストランナー）が
    実機と同じ arm64 でネイティブビルドし、GHCR（`ghcr.io/seizu-dev/raspi-photo-frame`）
    へ push する。実機は `docker compose pull` で取得するだけでよく、
    **QEMU によるクロスビルドは引き続き不要**（ホストランナー自体が arm64 のため）。
    実機（Zero 2 W）上でのネイティブビルドは apt/pip で 10 分以上かかり CPU 飽和で
    SSH（Cloudflare Tunnel）が落ちる（ビルド中のハングも観測している）ため、
    `docker compose build` は GHCR に届かないときのフォールバックとして残す
    （第10.4節参照）。
*   開発 Dev Container と実行コンテナで同じベースイメージ定義を共有できる。

#### 採用に伴うコスト（設計上の前提）

*   **Docker デーモン（`dockerd` + `containerd`）自体が約 75MB の常駐メモリを消費する**（実測）。
    この分はアプリの利用可能メモリから差し引かれる。
*   **`mem_limit` は現状使用できない。** 実機は `cgroup_disable=memory` で起動しており、
    メモリ cgroup が無効である（第5.4節参照）。当初 Docker 採用の利点として想定していたが成立しない。
*   ハードウェアへ直接アクセスするため、デバイスのパススルー設定が必要になる（下記）。

#### 実証済みのコンテナ起動条件

以下の構成で、**非 root・非特権のまま描画とタッチ入力の両方が成立する**ことを実機で確認済み。

```
--device /dev/dri              # KMSDRM 描画
--device /dev/input            # USB タッチ入力
--device /dev/gpiochip0        # AM312 人感センサー（GPIO。2026-09-03 検証済み）
--group-add 44                 # video  -> /dev/dri/card0
--group-add 992                # render -> /dev/dri/renderD128
--group-add 996                # input  -> /dev/input/*
--group-add 986                # gpio   -> /dev/gpiochip0（2026-09-03 検証済み）
--user 1000:1000               # 非 root で実行
-v /run/udev:/run/udev:ro      # 必須。無いと SDL2 が入力デバイスを列挙できない
-e SDL_VIDEODRIVER=kmsdrm
-e SDL_RENDER_DRIVER=opengles2 # 必須。既定の opengl では描画が無視される
```

GID はホスト側の実測値（第9章 9-8）。`getent group video input gpio render` で確認できる。

**`--privileged` は不要。** 上記で成立することが実証されているため、特権コンテナにしない。

`/dev/gpiochip0` と `gpio` グループは、2026-09-03 に AM312 を実機へ配線して検証済み。
実機コンテナ（階層3）の起動ログで `人感センサーの監視を開始しました
（chip=/dev/gpiochip0 pin=18）` を確認し、以降の検知ログとそれに伴う消灯からの復帰も
動作した。fps は 49.2 で低下していない。ホスト側の `gpioinfo` でも
`line 18: "GPIO18" input bias=pull-down edges=rising debounce-period=50ms
consumer="pi-photo-frame"` と、コンテナがラインを掴んでいることを確認できる。

#### ベースイメージ

`python:3.13-slim` (arm64) を基点とし、SDL2 のランタイムライブラリ
（`libsdl2-2.0-0` / `libsdl2-image` / `libsdl2-ttf`）と KMSDRM に必要な `libdrm` / `libgbm`、
および日本語フォントを追加する。ビルド専用の依存はマルチステージで最終イメージに残さない。

**実装済み（2026-09-02、実機でビルド・起動を確認）。**

*   apt 依存: `libsdl2-2.0-0` / `libsdl2-image-2.0-0` / `libsdl2-ttf-2.0-0` /
    `libdrm2` / `libgbm1` / `libegl1` / `libgles2` / `fonts-noto-cjk`
*   Python 依存はすべて cp313 aarch64 wheel が存在し、**ソースビルドは発生しない**
    （`pygame-ce==2.5.8` / `Pillow==10.4.0` / `requests==2.32.5`）。
    `pip install` には **`--only-binary=:all:` を必ず付ける**。Zero 2 W 上で
    ソースビルドが始まると詰まるため、wheel が無ければその場で失敗させる。
*   このためビルド専用ステージは現時点で不要。ただし `motion_sensor.py` 実装時に
    `lgpio` を入れる際は、**cp313 aarch64 wheel が存在しない**ためビルドステージが要る。
*   日本語フォントの実ファイルは `/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc`。
*   イメージサイズ実測: content 225MB / disk usage 789MB。

#### 永続化ボリューム

*   **画像キャッシュディレクトリ** — コンテナ再作成のたびに再ダウンロードすると
    2.4GHz Wi-Fi の帯域を浪費するため、必ずボリュームとして永続化する。
*   **設定ファイル**（`settings.json` / `config.py`）— 秘匿情報を含むためイメージに焼き込まない。

---

## 4. アーキテクチャ

Python によるシングルアプリケーション構成。**ロジック層と描画層を明確に分離**し、
ロジック層は photo-frame から移植、描画層は新規実装とする。

```
main.py                     アプリケーションループ / 画面遷移
src/
  immich_api.py             Immich API クライアント（移植・改修）
  photo_cache.py            表示解像度確定済み画像のディスクキャッシュ（再設計）
  daily_pickup_manager.py   デイリーピックアップ（移植）
  config_manager.py         設定の読み書き（移植）
  motion_sensor.py          AM312 人感センサー（移植）
  display_manager.py        ディスプレイ電源制御（再実装）
  gui/
    renderer.py             Renderer/Texture のラッパ
    transitions.py          遷移効果（crossfade / fade_black / slide / wipe）の描画と random の抽選
    widgets.py              ボタン・トグル・スライダー等の自作ウィジェット
    screens/                スライドショー / メニュー / 設定 / アルバム選択
```

### 4.1. photo-frame からの移植方針

| モジュール | 扱い | 備考 |
|---|---|---|
| `immich_api.py` (276行) | 改修して流用 | 原寸取得を廃し、サイズ指定取得へ変更 |
| `cache_manager.py` / `thumbnail_cache_manager.py` | 統合して再設計 | `photo_cache.py` に一本化 |
| `daily_pickup_manager.py` (67行) | ほぼそのまま | フレームワーク非依存 |
| `config_manager.py` (61行) | ほぼそのまま | フレームワーク非依存 |
| `motion_sensor.py` (98行) | そのまま | GPIO 配置は Zero 2 W も同一 |
| `display_manager.py` (101行) | 再実装 | 2号機のパネルには GPIO バックライトの配線が無いため DPMS へ変わる |
| `gui/` 一式 + `kv/*` (約780行) | 全面書き直し | Kivy 依存のため |
| `main.py` (689行) | 再構成 | Kivy の App / Clock 依存を剥がす |

---

## 5. 描画設計

**本プロジェクトで最も重要な設計判断であり、ここを誤ると Zero 2 W で成立しない。**

### 5.1. GPU 合成の徹底

*   描画は **`pygame._sdl2.video` の `Renderer` / `Texture`** を使用する。
*   素の `pygame.Surface.blit`（CPU ブリット）に依存してはならない。
    フルスクリーンのアルファ合成を毎フレーム CPU で行うと処理が破綻する。
*   スライド遷移は **`Texture.alpha` の変更・配置矩形のオフセット・切り出し矩形による
    等倍の部分描画・`fill_rect`** の組み合わせで表現し、合成を GPU に委ねる
    （種類は 7.3 を参照）。

### 5.2. テクスチャ常駐数の上限

*   同時に保持するテクスチャは **最大3枚**（現在の写真 / 次の写真 / UI オーバーレイ）とする。
*   設定項目 `max_slides_in_memory` で調整可能とする（photo-frame から引き継ぎ）。
*   **実機の表示解像度は 1024x600**（実測）。ARGB8888 のテクスチャ 1枚あたり
    1024 x 600 x 4 = **約 2.34MB**。3枚常駐で約 7MB。

### 5.3. オーバーレイの再描画抑制

*   時計・写真カウンタ・説明文などのテキストは**毎フレーム再描画しない**。
*   内容が変化したときのみ `Surface` に描画して `Texture` を再生成し、以降は使い回す。
*   時計は秒を表示しない場合、更新は毎分1回で足りる。

### 5.4. メモリ収支の見積り

**以下はすべて実機での実測値である**（第9章 9-5 / 9-7 参照）。

RAM は次の順に消費される。アプリが使えるのは**残り**である。

| 段階 | 実測値 |
|---|---|
| 物理搭載 | 512 MB |
| **CMA 予約**（`dtoverlay=vc4-kms-v3d` の既定） | **256 MB** |
| **OS が認識する総メモリ** | **416 MB** |
| Docker 基盤（`dockerd` 32MB + `containerd` 17MB + shim × 6 で 26MB） | 約 75 MB |
| 他の常駐コンテナ（監視・トンネル・計算処理など） | 実測時 available 157〜224 MB |
| **本アプリ（pygame-ce + SDL2 + テクスチャ2枚）の maxrss** | **75〜83 MB** |

**「RAM 512MB」という表現は誤解を招く。OS から見えるのは 416MB であり、
そこから Docker 基盤と他コンテナを引いた残りがアプリの取り分になる。**

CMA 256MB は `vc4-kms-v3d` の既定値であり、512MB 機には過大な配分である。
`dtoverlay=vc4-kms-v3d,cma-128` 等で削減できる可能性があるが、
描画に必要な連続領域を確保できなくなるリスクがあるため未検証。

### 5.5. UI の解像度スケーリング

**GUI の寸法は 1024x600 を基準解像度とし、それ以上の解像度では等倍スケールする。**
実行時の画面サイズ（`pg.display.Info()` → `Renderer.size`）は解像度に依存しないが、
`HEADER_HEIGHT` / `UI_FONT_SIZE` / `MIN_HIT_SIZE` 等の GUI 寸法定数は絶対ピクセルの
ままでは高解像度パネルで相対的に小さくなり、文字が読みにくく・タッチターゲットが
押しにくくなるため。

*   倍率は **`max(1.0, min(width / 1024, height / 600))`**（下限 1.0。
    1024x600 未満への縮小は対象外）。`Renderer.create()` で画面サイズ確定直後に
    一度だけ算出し、`Renderer.ui_scale` として `size` と同じ寿命で保持する
*   `widgets.py` / `gui/screens/` / `gui/overlay.py` のレイアウト定数は
    「基準解像度 1024x600 における**論理px**」として定義し、値そのものは変更しない。
    描画・配置の直前に `Renderer.px(value) -> int` を通して**物理px**へ変換する
    （丸めは `int()` に統一。1024x600 では倍率が 1.0 になり恒等変換になる）
*   **オーバーレイの文字サイズだけはスケール対象外**（`comment_font_size` と
    そこから派生する時計・コメント・カウンタ・日付の文字サイズ。ユーザーが
    基本設定画面のスライダーで決める値のため）。`overlay.py` の寸法
    （`GEAR_SIZE` / `GEAR_MARGIN` / `PAD` / `COUNTDOWN_HEIGHT`）はスケール対象
*   ただし下部帯（カウンタ・説明文・日付の帯）の高さ（`overlay.py` の
    `_bottom_bar_height()`）はスケール対象外に置く。中に入る文字が
    `comment_font_size` 由来でスケール対象外である以上、帯の高さも文字サイズに
    連動させたままにするのが一貫しており、`px()` を通すと帯だけが厚くなって
    文字が中央から浮く。左右の余白 `PAD` は `px()` でスケールするため、
    この帯は「左右は解像度に追従し、上下は文字サイズに追従する」非対称な
    扱いになるが、既知の不整合として受け入れている
*   `Renderer.font(size)` は物理pxを受け取る契約のまま変えない。ここで一律に
    スケールを掛けると対象外の `comment_font_size` にも掛かってしまうため

#### `mem_limit` は現状使用できない

カーネル起動パラメータに **`cgroup_disable=memory`** が設定されているため、
メモリ cgroup が無効であり、**`docker-compose.yml` の `mem_limit` は機能しない**。
`docker stats` が全コンテナで `0B / 0B` を返すのはこのためである。

有効化するには `cmdline.txt` に `cgroup_enable=memory` を追加して再起動する必要があるが、
メモリ cgroup 自体がカーネルメモリを消費するため、416MB の環境ではトレードオフになる。

---

## 6. 画像パイプライン

フレームワーク変更以上に軽量化へ寄与する部分であり、重点的に設計する。

1.  **サイズ指定取得**: Immich API から画面解像度に見合ったサイズの画像を取得し、原寸をダウンロードしない。
    転送量とデコード負荷を同時に削減する。
    **取得元は `size=preview` 一択**（`size=thumbnail` は 333x250 と小さすぎる）。
    ただし preview の解像度は一定ではなく、実測で 1920x1440 と 2560x1440 の両方を観測した。
    **例外として、表示寸法に対して preview が小さい（拡大が必要な）ときだけ `size=fullsize`
    を取り直す**（画面が大きい環境・小さい原本向け。`ImmichAPI.set_display_size()` で表示寸法を
    受け取る）。採用しない条件: 画素数が preview 以下（JXL 原本は同一）・取得失敗・
    EXIF Orientation が 1 と未設定以外・向きが preview と不一致・画素上限（`original_pixel_limit()`）超過。
    いずれも preview を使う。
2.  **解像度確定キャッシュ**: ダウンロード時点で画面にフィットさせた JPEG をディスクへ保存し、
    **実行時のリサイズ処理を完全に排除する**。表示方法は `photo_fit` で選択する
    3種類（`contain` / `cover` / `smart`。7.4 参照）があり、いずれも実行時リサイズを
    行わず表示解像度で確定済みの画像をキャッシュする方針は共通である。
    -   `contain`（既定）: アスペクト比を保ったまま 1024x600 に**収め**、余白は
        焼き込まない（背景の見せ方を描画層が決められるようにするため）。
        元が表示寸法の縦横どちらにも収まる小さい写真は、比率を保って拡大する
        （画面が写真より大きい環境で小さく表示されないため。画面より大きい写真は
        従来どおり縮小のみで、出力は変わらない）。
    -   `cover`: 1024x600 を隙間なく**埋める**よう切り抜き済みの画像を
        1024x600 ちょうどで焼いて保存する。元が小さい場合は拡大する。
    -   `smart`: 写真と画面の縦横比の大小関係が一致するときだけ `cover`、
        一致しない（正方形を含む）ときは `contain` として保存する。
    **方式ごとに別のファイル名で共存させる**（`contain` は現行のファイル名のまま、
    `cover` / `smart` は別名）。これにより既存キャッシュを温存したまま新方式を
    追加でき、`photo_fit` を切り替えるとその方式ぶんの写真を再ダウンロードする
    （余った方式のファイルは `enforce_limit()` の LRU で自然に消える）。
3.  **draft デコード**: Pillow の `draft()` を併用し、JPEG を 1/2・1/4 スケールで直接デコードする。
    **`draft()` は JPEG 専用**であり、Immich の preview は WebP で返ることがある
    （実測で JPEG と WebP の両方を観測）。WebP では通常デコードにフォールバックするため、
    この最適化は常に効くわけではない。**フォーマットを JPEG と決め打ちしないこと。**
4.  **先読み**: 次の1枚のみバックグラウンドスレッドで先行取得し、2.4GHz Wi-Fi の転送遅延を隠蔽する。
    先読み枚数を増やさないことでメモリ上限を保つ。
    描画ループは `present()` の直前に 4ms の sleep を挟む（`gui/renderer.py` の
    `PRESENT_YIELD_SEC`）。垂直同期待ちの間 GIL が手放されず、ワーカースレッドの
    受信が進まないため（実機実測: sleep なし 約2.8秒/枚 → 4ms で約0.5〜0.6秒/枚。fps は不変）。
5.  **オフライン動作**: ネットワーク切断時は直近のディスクキャッシュで動作を継続する。

---

## 7. 機能要件

photo-frame の機能仕様を踏襲する。

### 7.1. 起動・画面表示

*   OS 起動後、Docker の `restart: unless-stopped` によりコンテナが自動起動する。
    systemd ユニットは作成しない（Docker デーモンの起動に委ねる）。
*   X サーバーを介さず、KMSDRM 経由で全画面描画される。
*   起動後、即座にスライドショー画面へ遷移する。

### 7.2. 写真取得元との連携

写真取得元は `PF_PHOTO_PROVIDER` で選択する（`immich`（既定）/ `gdrive` / `local` / `s3`）。
ハードウェア関連の環境変数（`.env`）: `PF_DISPLAY_POWER`（`drm_dpms` 既定 / `gpio_backlight`）、
`PF_BACKLIGHT_GPIO`（既定 26。`gpio_backlight` のときだけ）、`PF_MOTION_SENSOR_GPIO`（既定 18）。
詳細は 2.3 と 8章の消灯方式を参照。1号機（Pi 3B + HDMI パネル）向け。ホスト直接操作・コンテナ（bind mount 構成）経由とも確認済み（2026-11-14。9章・8章参照）。

**Immich 連携**

*   **認証**: 事前に生成した API キーを設定ファイルまたは環境変数で与える。
*   **写真ソース**: お気に入り / 指定アルバム / デイリーピックアップ から選択。
*   **表示**: 写真に説明文がある場合、画面下部にテキスト表示する。日本語フォントの同梱が必要。
*   **対応バージョン（2.x / 3.x / 4.x）**: アルバム・お気に入りの写真一覧の取得方式をサーバーの版で
    切り替える。`GET /api/server/version` を最初に必要になったときに1回だけ問い合わせ、
    **3.2.0 以上は新方式、未満は旧方式**を使う（通信失敗は覚えず次回問い合わせ直す。
    応答の形が異常なら旧方式扱いで記憶する）。旧方式で `GET /api/albums/{id}` の応答に
    `assets` が無かったときは判定を捨てて次回問い合わせ直す（稼働中に 2.x から 3.x へ
    上がった場合に、1回空振りしたあと新方式へ移るため）。
    *   **新方式**: `POST /api/search/metadata` に `filter.albumIds.any`（お気に入りは
        `filter.isFavorite.eq`）と `filter.trashedAt.eq = null`（ゴミ箱の除外。指定しないと
        ゴミ箱の写真も返る）・`withExif`・`orderBy`（`fileCreatedAt` 降順）・`size=1000` を渡し、
        `nextCursor` を `cursor` に渡してページ送りする。アルバムの `order` は
        `GET /api/albums/{id}` から読み、`asc` のとき反転する（デイリーピックアップは反転しない）。
        **Immich 3.x 以降では `GET /api/albums/{id}` のレスポンスに `assets` 配列が無い**
        （`assetCount` のみ）ため、この方式でないとアルバムが0件になる。
    *   **旧方式（廃止予定）**: `GET /api/albums/{id}` の `assets` 配列と、トップレベルの
        `isFavorite` + `nextPage` による検索。3.2.0 で旧形式（トップレベルの `albumIds` /
        `isFavorite` / `order`、レスポンスの `nextPage` / `total`）は deprecated。
    *   必要な API キー権限は変わらない（新方式の検索は `asset.read`）。
    *   Immich 側のプレビューとサムネイルの形式は JPEG か WebP にする（4.x で追加された
        JPEG XL は Pillow が読めない）。

**Google Drive 連携**

*   **認証**: サービスアカウント（SA）の JSON 鍵を `GDRIVE_SA_KEY_FILE`
    （既定は config ディレクトリ直下の `gdrive-service-account.json`）で与える。
    共有フォルダを SA のメールアドレスへ「閲覧者」で共有しておく必要がある。
*   **フォルダ構成**: `GDRIVE_ROOT_FOLDER_ID` で指定したフォルダの直下のサブフォルダを
    アルバムとして扱う。ルート直下に写真が直接あれば「未分類」の仮想アルバムとして
    まとめる。孫フォルダ・ショートカットは対象外（直下だけを見る）。
*   **写真ソース**: 指定アルバム / デイリーピックアップのみ（**お気に入りには対応しない**。
    `supports_favorites = False`）。
*   **画像の取得**: サーバー側の縮小（`thumbnailLink`）を優先し、EXIF/HEIF の回転を
    適用した状態で表示解像度へ近い画像を取得する。これが使えない場合に限り、
    JPEG/PNG/WebP の原本へフォールバックする（**HEIC/HEIF の原本はデコードしない**。
    Drive 側の変換に依存するため、変換できない場合は表示されない）。
*   **撮影日時**: `imageMediaMetadata.time` が無い場合は表示しない（Immich と違い
    ファイルの作成日時にはフォールバックしない）。

**ローカルフォルダ連携**

*   **有効化**: `PF_PHOTO_PROVIDER=local`。写真ルートは `LOCAL_PHOTO_ROOT`
    （コンテナ内パス。未設定なら `/photos` があればそれ、無ければ `./photos`）。
    `docker-compose.yml` が `${PF_LOCAL_PHOTO_DIR:-./photos}` を `/photos` へ
    **読み取り専用**で bind mount する。追加依存は無く、書き込み・削除はしない。
*   **フォルダ構成**: ルート直下のサブフォルダをアルバムとして扱う（名前順）。
    ルート直下に画像が直接あれば「未分類」の仮想アルバム（`album.local_root`）を
    先頭に置く。再帰しない。隠しエントリ（`.` 始まり）とルート外を指す
    シンボリックリンクは無視する。
*   **写真ソース**: 指定アルバム / デイリーピックアップのみ（**お気に入りには対応しない**。
    `supports_favorites = False`）。
*   **対応形式**: JPEG / PNG / WebP / HEIC / HEIF。**HEIC/HEIF は libheif のタイル単位
    デコードで扱う**（全体デコードは 48MP でピーク約602MB になり実機 RAM で成り立たないが、
    grid の各タイルをデコード→即縮小→キャンバスへ貼れば階層1で maxrss 約49MB。9-12 参照。
    **実機での測定は未実施**）。brand（`ftyp`）で判定し拡張子には依存しない（`.heic` /
    `.heif` を一覧に載せる）。向きは `irot` / `imir`、撮影日は HEIF の Exif ブロック。
    libheif（`libheif1` + HEVC プラグイン `libheif-plugin-libde265`）が無い環境では
    従来どおりスキップする。AVIF は対象外。Drive は従来どおり `thumbnailLink` 経由で、
    原本の HEIC はデコードしない。
*   **画像の取得**: 原本モード（`delivers_originals = True`）。EXIF の向き補正・
    画素上限・quality 95 / 4:4:4 は Drive の原本経路と同じ。
*   **撮影日時**: EXIF `DateTimeOriginal` のみ。無ければ表示しない（HEIC は Exif ブロックから）。
*   **画素上限**: 形式別（JPEG 40MP / PNG 12MP〈非インターレースかつ幅・高さ 30000 以下で libspng が使えるときは行単位デコードで 52MP。縮小後キャンバス 12MP 超はスキップ。9-11〉/ WebP 8MP。HEIC はこの表の対象外で、
    タイル1枚 12MP / 全体 100MP / キャンバス 16MP を超えるとサムネイルへ倒す〈仮置き。9-12〉。ただしアニメーション WebP と `WebPDecode` が使えない場合は 4MP。9-11 参照）
    を超える PNG/WebP はデコード前にスキップする（撮影日の読み取りも同じ上限で抑止。経路別の上限は `original_pixel_limit_for()`）。
*   **更新の反映**: `rescan_on_load = True` のため、写真リストは読み込みのたびに
    走査し直す（キャッシュが有効期間内でも使わない。失敗・空なら失効キャッシュへ
    フォールバック）。追加・削除は次の取得（起動・アルバム変更・日付変化）で反映される。
*   **表紙**: 名前順の先頭画像（JPEG 優先）。`cache_lifetime_hours` 超過で取り直す。
*   **更新日時を保たないコピー**: 写真のキャッシュキーに mtime とサイズを含むため、
    更新日時を保たないコピー（`-t` なしの `rsync` 等）はキャッシュの作り直しになる。

### 7.3. 画面構成

| 画面 | 内容 |
|---|---|
| スライドショー | 写真表示、時計、写真カウンタ、説明文オーバーレイ、ステータス帯、カウントダウンゲージ |
| メニュー | 各画面への遷移、アプリ終了 |
| 基本設定 | 表示順、遷移効果、表示間隔、省電力設定などのトグル/スライダー |
| アルバム選択 | サムネイルグリッド + スクロール、デイリーピックアップ選択 |

※ 設定画面とアルバム選択画面のウィジェット（トグル・スライダー・グリッド）は自作が必要。

**遷移効果は `transition` で選択する**（`transition_duration` で時間を共有する）。
値は以下の5種類。

| 値 | 内容 | 進行 |
|---|---|---|
| `crossfade`（既定） | 現在の写真をフェードアウトしながら次の写真をフェードインする | 線形 |
| `fade_black` | 前半は現在の写真に全画面の黒を重ねてフェードアウトし、後半は黒から次の写真をフェードインする | 線形（黒を挟むぶん、写真が見えない時間がある） |
| `slide` | 現在の写真を左へ押し出しながら、次の写真を右から入れる | ease-in-out |
| `wipe` | 右から左へ動く境界線を境に、右側から次の写真へ切り替える | ease-in-out |
| `random` | 自動送りのたびに `crossfade` / `fade_black` / `slide` / `wipe` から抽選する（直前と同じ種類は避ける） |  |

**自動送りだけが遷移し、タッチによる手動送りは前後とも瞬間表示にする。**
逆方向は先読みしていないため必ず瞬間表示になり、順方向だけ遷移させると
挙動が非対称になるためである。逆方向も先読みして遷移させる案は
「先読みを次の1枚より増やさない」（禁止パターン）に抵触するので採らない。
遷移の種類は遷移開始時に決め、途中で変えない。不明な値は警告ログを出して
`crossfade` 扱いにする。

**いずれの遷移も、現在の写真テクスチャと次の写真テクスチャの2枚のまま実装し、
テクスチャを追加で確保したり、描画パスで拡縮したりしない。**
`Texture.alpha` の変更・配置矩形（dstrect）のオフセット・切り出し矩形（srcrect）
による等倍の部分描画・`fill_rect` の組み合わせのみで表現する。

**`crossfade` はアスペクト比が変わるとき、次の写真に覆われない領域も
同じ進行度で黒へ落とす。** 画像は余白を焼き込まずアスペクト比を保って
保存する（10.1）ため、写真ごとにテクスチャの大きさが違う。現在の写真だけを
不透明で描くと、はみ出した帯がフェード中ずっと残り、入れ替えの1フレームで
唐突に消える。実装は `fill_rect` 最大4枚で行い、テクスチャは増やさない。

メニューを開く導線は photo-frame と同じ2段階にする。
中央 60% をタップするとオーバーレイと3本線ボタンが5秒間表示され、
その間にボタンを押すとメニューへ遷移する。誤操作を防ぐためである。

### 7.4. 設定項目

photo-frame の `settings.json` を踏襲する。

`config_manager.py` の `defaults` が実体で、`settings.sample.json` はそこから生成する。

```json
{
    "language": "ja",
    "time_format": "24h",
    "date_format": "ymd_slash",
    "interval": 10,
    "transition": "crossfade",
    "transition_duration": 1.0,
    "show_comment": true,
    "show_clock": true,
    "show_countdown": true,
    "display_mode": "sequential",
    "photo_fit": "contain",
    "source": "favorites",
    "album_id": "",
    "album_name": "",
    "max_slides_in_memory": 3,
    "show_memory_usage": false,
    "cache_lifetime_hours": 24,
    "photo_cache_max_mb": 512,
    "power_saving_enabled": true,
    "power_saving_timeout": 300,
    "display_wakeup_delay": 3.0,
    "motion_sensor_enabled": true,
    "power_schedule_enabled": false,
    "power_schedule_start": 540,
    "power_schedule_end": 1080,
    "power_schedule_off_hours": "normal",
    "comment_font_size": 24,
    "daily_pickup_count": 3,
    "daily_pickup_date": "",
    "daily_pickup_selected_ids": [],
    "daily_pickup_remaining_ids": []
}
```

**写真の表示方法は `photo_fit` で選択する**（既定 `contain`）。値は以下の3種類。

| 値 | 内容 |
|---|---|
| `contain`（既定） | 写真全体が収まるよう縮小する（小さい写真は拡大する）。余った辺には黒帯が出る |
| `cover` | 画面を隙間なく埋めるよう切り抜く。はみ出した部分は切り落とす |
| `smart` | 写真と画面の縦横比の大小関係が一致するときだけ `cover`、それ以外は `contain` |

方式ごとにキャッシュのファイル名が変わるため、設定を変更すると
（`main.py` が現在の写真を `SlideshowScreen.reload_current()` で取り直す）
その方式ぶんの写真の再ダウンロードが発生する。詳細は6章を参照。

末尾3つ（`daily_pickup_date` / `daily_pickup_selected_ids` / `daily_pickup_remaining_ids`）は
設定ではなく**永続化された実行時状態**であり、設定画面には出さない。

**UI は日本語 / 英語を切り替えられる**（`language`、既定 `ja`）。当初の機能仕様の
範囲外で、ユーザーの要望から追加した。文言は `src/i18n.py` の辞書に埋め込み、
`t(key)` で引く。基本設定画面で切り替えると即時反映され（SDL の世代と同じ
「作り直す」機構に相乗りする）、`menu` / `settings` / `album` の3画面と
オーバーレイ（時計・撮影日・ステータス）が新しい言語で描き直される。
Immich のアルバム名・写真の説明文は元データのため翻訳しない。

**日時の書式も言語とは独立して選べる。** `time_format`（`24h`（既定）/ `12h`）は
画面右上の時計に、`date_format`（`ymd_slash`（既定）/ `mdy_slash` / `dmy_slash` / `long`）は
写真の撮影日表示に使う。いずれも既定値は現行の表示（`%H:%M` / `2024/03/12`）と
一字一句同じ結果になるよう選んである（実機の既存 `settings.json` に自動補完で
このキーが追加されても見た目が変わらないようにするため）。`12h` の日本語表記は
0〜11時をそのまま使う（`午前0:05` / `午後0:30`）。英語の12時制のように 0時・12時を
「12」に丸める慣習は日本語には無いため、この点だけ言語で規則が異なる
（`src/i18n.py` の `format_time()` 参照）。

photo-frame では `transition` と `max_slides_in_memory` がどこからも参照されない
死んだキーになっていた。本実装では `max_slides_in_memory` を実際に使い、
`transition` は本実装で5種類の遷移効果の選択キーとして使う（既定値 `crossfade`）。

**時間帯による省電力の切り替え**（`power_schedule_*` 4キー、既定は無効）は
デジタルサイネージ運用を想定した追加機能で、当初の機能仕様の範囲外。
`power_schedule_enabled` が既定の `false` である限り、他の3キーの値に関わらず
現行どおり `power_saving_enabled` / `power_saving_timeout` による無操作消灯のみが
働く。詳細は8章を参照。

---

## 8. 省電力・人感センサー制御

*   **常時監視**: センサーが動きを検知したらタイマーをリセットし、画面を点灯する。
*   **自動消灯**: 動きが検知されなくなってから `power_saving_timeout` 秒経過後、画面を消灯する。
*   **人感センサーの無効化**: `motion_sensor_enabled`（既定 true）を false にすると
    `MotionSensor.stop()` で GPIO を解放する。true に戻すと再取得する。
    2026-09-03 の実機検証では検知範囲が想定より広く、`power_saving_timeout` を
    短くしても人がいる限り消灯しないことを確認した（仕様どおりの動作）。
*   **消灯方式**: **ctypes 経由の DRM DPMS で確定**（第9章 9-1）。`display_manager.py` が実装する。
    photo-frame は HDMI パネルのバックライトを GPIO 26 で切っていた（2号機のパネルにはその配線が無い）。
    `vcgencmd display_power` は photo-frame の仕様書に案として挙がっていただけで実装されておらず、
    HDMI + Full KMS では終了コード 0 を返すだけで何も起きない。
    `fb0/blank` は SDL が DRM master を取ると無効になり、CEC はパネルが応答しない。

    **DRM master は1プロセスしか保持できない。** そのため消灯・復帰は SDL の
    ライフサイクルと不可分であり、`DisplayManager` が順序を保証する。

    ```
    消灯: on_release_display() -> drmSetMaster() -> DPMS=Off
    復帰: DPMS=On -> drmDropMaster() -> on_recreate_display()
    ```

    消灯中は fd と master を保持し続ける。省電力のタイマー判定は `DisplayManager` に
    含めず、`motion_sensor.py` との組み合わせとともに `main.py` が担う。

*   **GPIO バックライト方式（任意。1号機向け。ホスト直接操作・コンテナ経由とも確認済み）**: 環境変数 `PF_DISPLAY_POWER` で
    `drm_dpms`（既定。未設定時は2号機の現行動作と同じ）/ `gpio_backlight` を選ぶ。`gpio_backlight` は
    `PF_BACKLIGHT_GPIO`（既定 26。1号機は config.txt に `gpio=26=op,dh`）を
    High=点灯 / Low=消灯で操作し、DRM master は触らない。SDL の破棄→再生成の流れは
    DPMS と同じで、復帰は「SDL 再生成 → 数フレーム（3回の `present()`）描画 →
    バックライト High」の順（先に点けるとコンソールが一瞬見えるため）。
    **この順序は1号機の実機コンテナで確認済み**（2026-12-31、階層3、v1.8.2-rc.1。
    `pf-fbcon-off.service` は未導入）。消灯・復帰のどちらでもコンソールが見えないことを目視で
    確認し、検知から点灯までは 0.77 / 0.84 秒（2回。どちらも人感センサーで、タッチ復帰は
    この版では未確認）。下記 2026-11-14 の確認は、再生成の直後（最初の `present()` より前）に
    High にする変更前の実装のもの。変更前は復帰時にコンソールが一瞬見え、最初の描画が
    反映される前に点灯していたことが原因と推定している。GPIO は起動時に確保して消灯中も保持し、終了時は
    High にしてから解放する。不正値は警告ログを出して既定値へ戻る。
    **1号機の実機（Pi 3B、HDMI パネル EM101 1920x1200 + USB タッチ）での確認状況**
    （2026-11-14、実機ホストへ SSH して直接操作。**本アプリは動かしていない**ため階層2相当の確認）:
    -   確認済み: Full KMS（`dtoverlay=vc4-kms-v3d`）、`config.txt` に `gpio=26=op,dh`、
        ホストで `gpioset`（libgpiod v2.2.1）により GPIO 26 の Low→High を2回行い、
        目視で「Low で真っ暗、High ですぐ戻る」ことを確認（GPIO 26 だけで点け消しできる）。
        release 後も出力値が保たれる（`pinctrl get 26` が `op lo` / `op hi` のまま。Low・High 双方）
        ため、「終了時に High にしてから解放」で点灯したまま残る。GID は2号機と同じ
        （gpio 986 / video 44 / input 996 / render 992）
    -   **コンテナでの確認（2026-11-14、1号機の実機コンテナ＝階層3）**。方法: GHCR の
        `ghcr.io/seizu-dev/raspi-photo-frame:latest` に未コミットの `main.py` / `src/` を
        bind mount で重ねて起動。`.env` は `PF_DISPLAY_POWER=gpio_backlight` /
        `PF_BACKLIGHT_GPIO=26` / `PF_MOTION_SENSOR_GPIO=17`。GID の変更は不要（2号機と同じ）
        -   描画: KMSDRM / 1920x1200 / opengles2 / `ui_scale=1.88` / fps 55〜60
        -   VmRSS: 起動時 約107MB、定常 約146MB（写真読み込み直後に一時 199MB）
        -   バックライト（GPIO 26）とセンサー（GPIO 17）を同じ `/dev/gpiochip0` から確保できた
        -   無操作消灯（GPIO 26 が Low）、タッチ復帰、人感センサー復帰のいずれも動作
        -   復帰時の SDL 再生成は 0.34〜0.40 秒。目視で「点いてすぐ写真が映る」。
            **1号機では `display_wakeup_delay` を設定画面から 3.0 秒より下げてよい**
            （コードの既定 3.0 秒は変えない方針のまま）
        -   終了時: 点灯中・消灯中のどちらで SIGTERM しても、終了後 GPIO 26 は High（点灯）で
            残る（`pinctrl get 26` で確認）
        -   運用上の注意: 1号機の Wi-Fi は不安定で、イメージ pull 中に Cloudflare Tunnel 経由の
            SSH が10分以上つながらなくなった（環境固有）
    -   未検証: DPMS でこのパネルが消えるか（試していない。gpio_backlight を選ぶ理由は
        バックライト制御の方が復帰の反応が速いため。確認は不要）、
        正式なイメージ（タグ付きリリース）での動作（今回は bind mount）

*   **復帰後のウォームアップ**: **DPMS=On を送ってもパネルが映るまで約 2.0〜2.4 秒かかる**
    （実機実測）。この間に省電力タイマーを再開したりスライドを送ると、見えない時間が
    消費されてしまう。`display_wakeup_delay`（既定 3.0 秒）だけ待ってから処理を再開する。

    `turn_on()` はブロックせず即座に戻る。`DisplayManager.is_ready` が
    「点灯していて、かつ実際に見える状態か」を返すので、`main.py` はこれを見て
    タイマーとスライド送りを再開する。ウォームアップ中もメインループは回り続けるため、
    タッチ入力は取りこぼさない。

    SDL の再生成は 0.4〜2.0 秒と変動が大きく、パネル応答と並行して進む。
    実際に見えるのは遅い方であり、実測ではパネル応答が支配的だった。

*   **時間帯による省電力モードの切り替え**: デジタルサイネージとしての運用
    （営業時間内は常時点灯したい等）を想定した追加機能。当初の機能仕様の範囲外で、
    ユーザーの要望から追加した。無効（既定）のときは上記の無操作消灯のみが働く。

    `power_schedule_enabled` を有効にすると、`power_schedule_start` 〜
    `power_schedule_end`（いずれも0時からの分。0〜1410、30分刻み。上限が1439ではなく
    1410なのは、基本設定画面の Slider が `max_value=1410`＝23:30 までしか作れないため。
    `src/power_schedule.py` の `MAX_MINUTE` が範囲を持つ）の時間帯と、
    `power_schedule_off_hours` によって実効モードが決まる（`src/power_schedule.py`
    が判定し、`main.py` の `_update_power_saving()` が毎ループ反映する）。

    | 実効モード | 条件 | 挙動 |
    |---|---|---|
    | 常時点灯 | 有効かつ時間帯内 | 消灯していたら点灯する。無操作タイマーでは消灯しない。人感センサー・タッチは従来どおり活動として扱う |
    | 通常 | 無効、または時間帯外で `power_schedule_off_hours=normal` | 現行の無操作消灯（`power_saving_enabled` / `power_saving_timeout`）のみが働く |
    | 強制消灯 | 時間帯外で `power_schedule_off_hours=force_off` | 点灯中なら（境界に達した瞬間に）消灯する。ただし基本設定画面でユーザー自身が `power_schedule_off_hours` を強制消灯へ切り替えた「その操作」による遷移では消灯しない（その操作のタップ入力で消灯直後に再点灯する往復を避けるため。見分け方は後述）。人感センサーの検知は消費するが復帰には使わない。タッチでは一時的に点灯し、`power_saving_timeout` 経過後（`power_saving_enabled` の値に関わらず）再び消灯する |

    `power_schedule_start == power_schedule_end` は「時間帯なし（常に時間帯外）」を
    意味する。`start < end` は同日内の時間帯（例 `09:00〜18:00`）、`start > end` は
    日跨ぎの時間帯（例 `22:00〜06:00`）として扱う。

    時刻は分（int）で持つ。基本設定画面の Slider にそのまま渡せる数値にするためで、
    `"09:30"` のような文字列だと min/max/step で扱えない。画面上の表示は
    `time_format` 設定に従って `09:30` のように整形する（`src/i18n.py` の
    `format_minutes()`）。

    設定値そのものの反映は `main.py` の `_on_setting_changed()` への配線を要しない
    （`power_saving_timeout` と同じく、`_update_power_saving()` が毎ループ
    `config.get()` で読むため）。**ただし上表の「強制消灯」の除外条件のためだけに
    配線が要る。** `_on_setting_changed()` が `power_schedule_*` 4キーのいずれかを
    受けたら一回限りの印（`App._schedule_changed_by_user`）を立て、
    `_update_power_saving()` が同じループ反復でそれを読んでから下ろす。
    最初はこの印の代わりに `TouchWatcher.consume_input()`（タッチ入力）で見分けよう
    としたが、Dev Container には入力デバイスが無く常に偽になり、実機でも
    `TouchWatcher` は別スレッドで動くため同じ反復で読める保証が無く、
    どちらの環境でも意図どおりに動かなかった。印を `_on_setting_changed()`
    （`SettingsScreen.handle_input()` の TAP_UP から同期的に呼ばれる）で
    直接立てる方式に置き換え、この問題を解消した。

---

## 9. 検証結果と残課題

**実機は SSH で利用できる。** Raspberry Pi Zero 2 W (ARM64) が LAN 内で稼働しており、
Docker とリモート管理 UI のエージェントが導入済み。本章の項目は机上で推測せず、実機で測って確定させること。
実測コマンドは `.claude/workflows.md` の「要検証事項の実測コマンド」を参照。

### 9-1. ディスプレイ消灯方式 — 【解決済み】

**`ctypes` で libdrm を呼び、DRM の DPMS プロパティを操作する方式を採用する。**
バックライトごと消灯することを目視で確認済み（3回の実行で同一結果）。

#### 手順

```
消灯: SDL の Renderer/Window を破棄 → drmSetMaster() → DPMS=3 (Off)
復帰: DPMS=0 (On) → drmDropMaster() → SDL を再生成
```

**`--privileged` も `sudo` も追加のデバイスパススルーも不要。**
既存の `/dev/dri` + `video` グループ + 非 root (uid 1000) のままで成立する。

#### なぜ SDL を破棄する必要があるか

**DRM master は1プロセスしか保持できない。**
SDL が master を握っている間、別 fd からの `drmSetMaster()` は
`EACCES (errno=13)` で拒否され、DPMS の変更も通らない。

| 状態 | `drmSetMaster` | `SetProperty` | 結果 |
|---|---|---|---|
| SDL なし | `rc=0` | `rc=0` | ✅ 消灯する |
| **SDL が master 保持中** | **`rc=-1 errno=13`** | **`rc=-13`** | ❌ 変化なし |
| SDL 破棄後 | `rc=0` | `rc=0` | ✅ 消灯する |

#### 副次的な利点

消灯時に SDL を破棄するため、**テクスチャとレンダラのメモリが解放される**。
416MB という制約下では、消灯中にメモリが空くことは利点になる。
人感センサーによる消灯・復帰は数分単位の頻度であり、再生成コストは問題にならない。

#### 不採用とした方式

| 方式 | アプリ非稼働時 | アプリ稼働中 | 備考 |
|---|---|---|---|
| `vcgencmd display_power 0` | ❌ 無効 | ❌ 無効 | **photo-frame の仕様書に案として挙がっていた方式（実装は GPIO 26 のバックライト制御）。Full KMS では機能しない。**<br>終了コードは 0 を返すが値が変化せず、`dpms` も `pixel` も変わらない |
| `/sys/class/graphics/fb0/blank` | ✅ 消灯する | ❌ 無効 | fbcon 経由の制御であり、SDL が DRM master を取ると<br>fbcon が非アクティブになるため切り離される。root 権限も必要 |
| `cec-ctl --standby` | ❌ | ❌ | パネルが CEC に応答しない（`Tx, Not Acknowledged, Max Retries`）。<br>`/dev/cec0` は存在するがパネル側が非対応 |

#### 実装上の注意

`pygame-ce` は DPMS 操作の API を公開していないため、`ctypes` で `libdrm.so.2` を
直接呼ぶ必要がある。使用する関数は以下。

*   `drmModeGetResources` / `drmModeGetConnector` / `drmModeGetProperty` — DPMS プロパティ ID の取得
*   `drmModeConnectorSetProperty` — DPMS 値の設定（0=On, 1=Standby, 2=Suspend, 3=Off）
*   `drmSetMaster` / `drmDropMaster` — master の取得と解放

実機での値: connector_id=33, DPMS プロパティ id=2。
ただし**これらの ID は固定値として扱わず、毎回列挙して取得すること。**

### 9-2. KMSDRM 環境でのタッチ入力 — 【解決済み】

**コンテナ内の SDL2 から `FINGERDOWN` / `FINGERUP` として取得できる。**
`evdev` 直読みへのフォールバックは不要。

必要な設定は以下の3点。

*   `--device /dev/input` のパススルー
*   `--group-add 996`（`input` グループ）
*   **`-v /run/udev:/run/udev:ro`** — これが無いと SDL2 がデバイスを列挙できない

検出結果:

```
SDL2 touch devices = 1  (device id=6)
/dev/input/event0〜3 : すべて OPEN_OK
```

#### 座標精度（実測）

正規化座標（0.0〜1.0）で届く。`e.x * 画面幅` で変換する。

| 触った位置 | 正規化 | ピクセル換算 | 期待値 |
|---|---|---|---|
| 左上 | (0.041, 0.033) | (42, 20) | (0, 0) |
| 右上 | (0.994, 0.023) | (1018, 14) | (1024, 0) |
| 右下 | (0.978, 0.947) | (1001, 568) | (1024, 600) |
| 左下 | (0.027, 0.998) | (28, 599) | (0, 600) |
| 中央 | (0.511, 0.533) | (523, 320) | (512, 300) |

**キャリブレーション補正は不要。**

`MOUSEBUTTONDOWN` は発生しない。同じ物理デバイスが `event1` / `mouse1` として
マウス互換でも露出しているが、**二重発火はしない**。

（2号機の記述。1号機のパネル TSTP MTouch は絶対座標マウスとして認識され MOUSE 系のみが届く。
SDL は押下を移動より先に届けるため、`normalize_events()` が DOWN の座標を直後の MOUSEMOTION で補正する。）

### 9-3. OS のビット数 — 【解決済み】

**ARM64 (64bit) で確定。** 実測値は以下。

```
Debian GNU/Linux 13 (trixie) / kernel 6.12.75+rpt-rpi-v8 / aarch64
Raspberry Pi Zero 2 W Rev 1.0
```

### 9-4. クロスフェードの実効フレームレート — 【解決済み】

`SDL_RENDER_DRIVER=opengles2` を指定した状態で、**294.9 fps**
（1024x600 フルスクリーン、単色テクスチャ2枚の `Texture.alpha` によるアルファ合成、10秒間で 2949 フレーム）。

ディスプレイの垂直同期は 49.61Hz であるため、**必要性能に対して約6倍の余裕がある**。
`transition_duration` に実用上の制約はない。

#### 過去の誤測定について（再発防止のため記録）

当初 **920 fps** という値を記録したが、これは **`SDL_RENDER_DRIVER` 未指定で
テクスチャが一切描画されていない状態**のループ速度であり、無効な測定値だった（9-10 参照）。

正しく描画されるようになった結果 295 fps へ落ちた。
**異常に高い fps は「描画されていない」ことの兆候である**という判断材料になる。

#### この測定値の限界

*   単色テクスチャ2枚の合成のみを測った値であり、**写真表示では JPEG デコードと
    テクスチャ生成が別途かかる**。
*   **CPU 負荷の高い常駐コンテナを停止した状態**での測定値である。通常運用ではそのコンテナが全コアを使うため競合する。

### 9-5. 常駐メモリの実測 — 【解決済み】

pygame-ce + SDL2 + テクスチャ2枚のプロセスで **maxrss 84MB**
（`opengles2` で実際に描画している状態での測定値）。第5.4節の収支と整合する。

### 9-6. コンテナから DRM master を取得し描画できるか — 【解決済み・目視確認済み】

**`--privileged` なしで成立する。** 非 root（uid 1000）でも成功。`/dev/tty0` の追加も不要。

**ただし `SDL_RENDER_DRIVER=opengles2` の指定が必須**（9-10 参照）。
これが無いとテクスチャ描画が無視され、画面に何も出ない。

`group_add` の効果は対照試験で確認済み。

| 試験 | 実行ユーザー | group_add | 結果 |
|---|---|---|---|
| B | root | あり | OPEN_OK（root は権限を迂回するため判定に使えない） |
| C | 非 root | **なし** | **Permission denied** |
| D | 非 root | **あり** | **OPEN_OK** |

#### 目視で確認した描画（すべて成功）

*   全画面テクスチャ描画（`Texture.draw()`）
*   部分描画（`Texture.draw(dstrect=...)`）— 四隅のマーカーと動くバー
*   `Texture.alpha` によるクロスフェード

#### 検証時の反省

当初この項目を「成功」と記録したが、その時点で確認できていたのは
**`ren.clear()` による全画面塗りつぶしのみ**であり、テクスチャ描画は目視確認していなかった。
SDL2 が `RESULT: OK` を返したことを根拠にしてしまった。
**描画の成否は必ず目視で確認すること。**

### 9-10. SDL の描画が反映されない（レンダードライバの選択） — 【解決済み】

#### 症状

`ren.clear()` による全画面塗りつぶしだけが画面に反映され、
`Texture.draw()` も `Renderer.fill_rect()` も**例外を出さずに無視される**。

#### 原因

SDL2 が既定で選択するレンダードライバが `opengl` であるため。
実機で列挙されるドライバは以下の順である。

```
[0] opengl   [1] opengles2   [2] opengles   [3] software
```

**VideoCore IV / V3D が対応するのは OpenGL ES 2.0 であり、デスクトップ版 OpenGL ではない。**
それにもかかわらず `opengl` レンダラの生成自体は成功してしまい、
描画命令だけが黙って無視される状態になる。
`clear()` が効いていたのは、GL コンテキストが不完全でも通る操作だったためと考えられる。

#### 解決策（必須設定）

```
SDL_RENDER_DRIVER=opengles2
```

#### 対照実験の結果

各ドライバで全画面テクスチャを描画し、目視で判定した。

| `SDL_RENDER_DRIVER` | 結果 |
|---|---|
| `software` | ❌ 描画されない |
| **`opengles2`** | ✅ **描画される** |
| `opengl`（既定） | ❌ 描画されない |
| 従来 API（`display.set_mode` + `Surface.fill`） | ❌ 描画されない |

| 試験 | 実行ユーザー | group_add | 結果 |
|---|---|---|---|
| B | root | あり | OPEN_OK（root は権限を迂回するため判定に使えない） |
| C | 非 root | **なし** | **Permission denied** |
| D | 非 root | **あり** | **OPEN_OK** |

### 9-7. Docker デーモンの常駐メモリ — 【解決済み】

| 項目 | 実測値 |
|---|---|
| OS が認識する総メモリ | **416 MB**（512MB ではない） |
| うち CMA 予約 | **256 MB**（`dtoverlay=vc4-kms-v3d` の既定値） |
| `dockerd` | 32.2 MB |
| `containerd` | 16.9 MB |
| `containerd-shim` × 6 | 約 26 MB |
| **Docker 基盤 合計** | **約 75 MB** |
| CPU 負荷の高い常駐コンテナ稼働時の available | 約 157 MB |
| CPU 負荷の高い常駐コンテナ停止時の available | 約 200〜224 MB |

### 9-8. デバイスの GID — 【解決済み】

| グループ | GID | 対象デバイス |
|---|---|---|
| `video` | **44** | `/dev/dri/card0` |
| `render` | **992** | `/dev/dri/renderD128` |
| `input` | **996** | `/dev/input/*` |
| `gpio` | **986** | `/dev/gpiochip0` |

ログインユーザーは上記すべてと `docker`(985) に所属済み。

### 9-9. ディスプレイが 1024x600 で表示されない — 【解決済み】

**当初の仕様書に存在しなかった問題。実機検証で発覚した。**

#### 症状

OS 起動の初期段階では表示されるが、約21秒後に vc4-drm がフレームバッファを引き取ると
画面が消灯し、以降まったく表示されない。

#### 切り分けの経過

| 検証 | 結果 | 結論 |
|---|---|---|
| 720x400@70 (28.3MHz) | ✅ 表示 | — |
| 640x480@75 (31.5MHz) | ✅ 表示 | — |
| 800x600@60 (40.0MHz) | ❌ | — |
| 1024x600@60 (51.5MHz) | ❌ | パネルの EDID 推奨モードなのに失敗 |
| 832x624@74 (57.3MHz, 同期極性が負) | ❌ | **同期極性は無関係と判明** |
| `config_hdmi_boost` 5 → 11 | 効果なし | 送信側の駆動強度では解決しない |
| 電源・スロットリング (`get_throttled`) | `0x0` | **電源不足ではない**（5V 2.4A、低電圧履歴なし） |
| **PC に接続して 1024x600@60 / @75.8** | **✅ 表示** | **パネルは 65MHz まで動作可能** |

#### 原因

**Pi の mini HDMI 変換アダプタが高いピクセルクロックを通せない。**
アダプタの限界は **36.36MHz は通り、40MHz は通らない**範囲にある。
高周波ほど先に失敗するという、接続経路が限界的なときの典型的な症状。

パネル自体は PC から 65MHz で正常動作するため無罪。EDID の
「max dotclock 150 MHz」「preferred 1024x600@60」の申告は正しいが、
**経路がそれを通せない**。

#### 解決策（必須設定）

2つの制約の狭い両立点を突く必要がある。

| 制約 | 範囲 |
|---|---|
| アダプタが通せるクロック | 36.36MHz 可 / 40MHz 不可 |
| パネルが要求する垂直周波数 | 約 50Hz 以上（EDID 申告 50-76Hz） |
| 1024x600@50 の最小クロック（低ブランキング） | 36.36MHz |

`/boot/firmware/cmdline.txt` に以下を追加する（**必須**）。

```
video=HDMI-A-1:1024x600MR@50e
```

結果として得られるモードは以下。

```
1024x600  49.61Hz  htotal=1184 vtotal=619  clock=36356 kHz  type: userdef
```

#### 検証済みの動作

*   Linux コンソールが 1024x600 で表示される
*   **pygame-ce (KMSDRM) からも同モードで描画できる**
*   アプリ実行中もピクセルクロックは 36,356,000 Hz を維持し、
    SDL2 は preferred (51.5MHz) ではなく userdef モードを選択する

#### 注意事項

*   モード一覧上の `preferred` は依然 #0 (51.5MHz) である。`userdef` が選ばれることは
    実測で確認したが、SDL やライブラリの版が変わった場合は再確認すること。
*   **垂直同期が 49.61Hz** であるため、アニメーションの視覚的上限は約 50fps。
*   `config_hdmi_boost` は**既定値 5 のままでよい**。切り分けの過程で 11 に上げたが、
    除去して再起動しても 1024x600 の表示は維持されることを確認済み。効果は無かった。

#### 失敗した試み（再試行しないための記録）

*   `video=HDMI-A-1:1024x600MR@40e`（28.9MHz / 39.5Hz）
    → バックライトは点灯するが映像は出ない。**垂直 39.5Hz がパネルの下限 50Hz を下回るため。**
    クロックを下げれば良いという判断は誤りで、垂直周波数の下限も同時に満たす必要がある。

### 9-11. Google Drive を写真取得元にする（PoC / 階層1） — 【解決済み】

`.claude/plans/abundant-weaving-kernighan.md` PR0（`tools/verification/gdrive_probe.py`、
ブランチ `feat/gdrive-poc`）で実機・実 Drive フォルダに対して確認した。

| 項目 | 結果 |
|---|---|
| サービスアカウント（SA）で共有フォルダを読めるか | **読める。** `google.oauth2.service_account.Credentials.from_service_account_file()` でトークンを取得し、Drive REST v3 を `requests` で直接呼ぶだけで一覧・原本取得まで通った |
| fileId の文字集合 | `[A-Za-z0-9_-]` のみ（`.` を含まない）。`<fileId>.<md5先頭8文字>` をアセット ID に使える |
| md5Checksum | 確認した全ファイルに存在 |
| `imageMediaMetadata.width/height` | **EXIF/HEIF の回転を適用する前の値**（回転後ではない） |
| `imageMediaMetadata.rotation` | 90° 単位の回転回数（0〜3。度数ではない） |
| `imageMediaMetadata.time` | 書式は `YYYY:MM:DD HH:MM:SS`。無いことがある（その場合は撮影日を表示しない） |
| HEIC の原本を Pillow でデコードした場合のピークメモリ | **48MP で約602MB、20MP で約211MB**（実機 RAM 416MB では成り立たない）。ローカル / S3 のタイル単位デコードは 9-12 |
| `thumbnailLink` に `=wW-hH` を付けた場合 | Drive 側で **EXIF/HEIF の回転を適用したうえで、アスペクト比を保って W×H に収まる寸法**へ縮小して返す。HEIC も JPEG/PNG へ変換される。**認可ヘッダ無しでも取得できる署名付き URL**（有効期限は数時間） |
| JPEG の原本を `draft('RGB',(1024,600))` した場合 | 縦長の写真では縮小されなかった（`draft()` は「要求サイズ以上になる最小の縮小率」を選ぶため、回転前の軸のまま要求すると取り違える） |
| `exif_transpose()` の副作用 | 回転が無くても画像を複製し、ピークメモリが約20MB増える |

これらの実測から、**サーバー側の縮小（`thumbnailLink`）を優先し、原本は
JPEG/PNG/WebP に限った例外経路として扱う方針**（PR2）を採った。詳細な実装は
7.2節・`.claude/architecture.md`「対で更新が必要な箇所」を参照。

**追加検証（階層1）**: `thumbnailLink` に表示サイズちょうどで `=wW-hH` を
付けた場合、Drive 側の縮小アルゴリズムの画質が低い。原本を手元で LANCZOS
縮小した基準に対する PSNR は 28.3dB（イラスト）/ 36.7dB（写真）にとどまる。
**表示サイズの2倍（`=w2048-h1200` 相当）で要求し、手元の LANCZOS で
最終寸法へ縮小すると 34.5dB / 41.4dB に改善する**（転送量は約2.9倍。
イラストで 93KB→266KB。原本 2.4〜3.9MB よりは十分小さい）。`-l100` 等の
画質パラメータはほぼ効果が無かった。この結果を受け、`gdrive_api.py` の
`THUMBNAIL_OVERSAMPLE = 2` で常に2倍要求するようにした。

**形式別の画素上限と実測**:
縮小デコード（`draft()`）を持たない PNG/WebP は全画素をデコードするため、原本の
画素上限を形式別にした（`photo_cache.py` の `original_pixel_limit()`）。
JPEG 40MP / PNG・その他 12MP / WebP 8MP（直接デコード経路の静止画のみ）。アニメーション
WebP と、`PIL._webp.WebPDecode` が使えない場合（読み込み時の判定、または実行時に API
異常を検知してフラグが False になった場合）は通常経路なので
`MAX_ORIGINAL_PIXELS_WEBP_FALLBACK` = 4MP。

**PNG の行単位デコード（原本モード。ローカル / S3。Drive の原本経路にも掛かる）**:
非インターレースの PNG は libspng（`libspng.so.0`。ctypes。`src/png_decode.py`）で数行ずつ
デコードし、帯ごとに `Image.reduce` で整数分の1へ縮めてキャンバスへ貼る。画素数の上限は
`MAX_ORIGINAL_PIXELS_PNG_STREAM` = 52MP（50MP 級カメラの 50.3MP 等を通すため）（`photo_cache.py` の `original_pixel_limit_for()`）。
インターレース PNG・幅または高さが `png_decode.MAX_DIMENSION`（30000）を超える PNG・libspng が読めない場合は従来の Pillow 全体デコードで 12MP 上限のまま（帯バッファが幅の2乗に比例するため。仮置き）。縮小後キャンバスが `MAX_CANVAS_PIXELS`（12MP）を超えるとき（cover / smart で縦横比が極端な画像は N=1 となり原寸になる）はデコード前にスキップする（階層1の実測: 60000x866 cover で maxrss 244MB）。
Immich（`originals=False`）は変えない。**階層1（x86）の PoC 値**（8660x5774 = 50MP の RGB PNG、
1024x600 contain、N=9）: Pillow 全体デコード maxrss 約400MB / 1.0秒、libspng 行単位 約20MB /
0.96秒。`PhotoCache.store_photo()` 経由（階層1）では新経路 maxrss 28MB（Path）/ 60MB
（bytes。原本 32MB を読み込む分を含む）・約0.95秒に対し、旧経路（上限を外した Pillow）は
231MB / 263MB。RGBA・L・P・LA の RGB 出力は Pillow の `convert('RGB').reduce()` と画素単位で一致
（アルファは捨てる）。16bit グレーは旧経路が白く飽和するのに対し新経路は正しく出る。
**実機（階層3、2号機、v1.8.0-rc.1、2026-12-20）**: 同じ 50MP の RGB PNG（8660x5774・96MB）で測定した。
使い捨てコンテナ（BOINC 停止、アプリは並行稼働、ケースごとに fork して `os.wait4` で maxrss）では
fork 直後 21MB に対し contain 15.2秒・25MB（900x600）/ cover 13.8秒・23MB / smart 13.6秒・23MB /
表紙 18.6秒・21MB（374x250）。アプリ本体（local 取得元・同じ PNG 2枚）では取得からキャッシュ書き込みまで
**約40〜51秒**かかり（使い捨てコンテナの約3倍）、描画 fps はデコード中も 49.6 を維持（落ち込みは
表示切り替え時の 28〜39 のみ）、アプリの **VmHWM は 72MB**（従来のアプリ本体の実測 75〜83MB の範囲内）。
52MP の上限はこの結果で維持する。

**アプリ本体で約3倍遅かった原因は GIL**（階層3、使い捨てコンテナでの切り分け、50MP・120MB の PNG、contain、各2回）。
ctypes の CDLL 呼び出しは行ごとに GIL を手放して取り直し、描画ループ（present の垂直同期待ちで GIL を握る）に
毎回待たされる。描画ループを模擬するスレッド（C の中で GIL を握って 16ms 待ち、4ms 手放す。約49周/秒）と並走させると
単独 12.5〜16.3秒 → **56.1〜57.9秒**（CPU 時間は同じで、自発的コンテキストスイッチが約1,500 → 約22,000）。
`sys.setswitchinterval(0.0005)` は効かない（55.9〜58.2秒）。150MB を触り続けるメモリ圧迫でも 45.8〜46.6秒に
なるが、メジャーフォルトが11〜13万に達する極端な条件でのこと。
対策として行デコードを **2行に1回（と最終行）だけ GIL を手放す**ようにした（`png_decode.GIL_YIELD_EVERY_ROWS` = 2。
残りの行は `ctypes.PyDLL` で呼び、GIL は CPython の切り替え間隔ごとに譲る）。模擬との並走での比較
（デコード時間 / 描画スレッドの周回）: 毎行 56〜58秒・49 / 2行ごと 41〜44秒・41〜43 / 4行ごと 31〜34秒・37〜39 /
手放さない 30〜33秒・32〜34。HEIC のデコード中（nice あり・平均約 40.5 fps。9-12）と同じ水準になる 2 を採用した。
**アプリ本体（階層3、latest v1.7.0 に `src/` と libspng を bind mount、local 取得元、同じ PNG 3枚、ページキャッシュを
落としてから起動）で 50MP が 31.7〜33.8秒**（変更前 40〜51秒）、デコード中の fps は 5 秒平均でほぼ 49.6、
最低 41.8（表示切り替え時は 40.0〜46.8）。模擬より描画の落ち込みは小さかった。この測定では VmHWM を取っていない。
**v1.8.0-rc.2 のイメージそのもの**（階層3、2026-12-21〜28、local 取得元、同じ PNG）でも 31.4〜33.4秒、
デコード中の fps 49.2〜49.6 で同じ結果だった。
**VmHWM はデコードの指標にならない**（同、1秒ごとに `/proc/<pid>/status` と `smaps` を採取）。rc.2 の VmHWM は
94〜115MB と rc.1 の 72MB より大きく出たが、ピークは**起動直後の数秒**（デコード開始前後）で、デコード中は一度も
増えていない。ピーク時（VmHWM 106.9MB）の内訳は RssFile 約56MB（うち `libLLVM.so.19.1` 約40MB、
`libgallium` 約10MB。Mesa が読み込む共有ライブラリのファイルページで、圧迫されると捨てられ約30秒で 4MB まで減った）
と RssAnon 47.5MB。起動時 VmRSS が回ごとに 13〜102MB とばらつくのもこのファイルページの残り方の違い。
アプリ自身のメモリ（RssAnon + VmSwap）はデコード開始直前 47.5MB → **デコード中 51.2MB で一定** → 表示後 52.3MB。
行単位デコードは匿名メモリをほぼ増やさない。メモリの比較には VmHWM ではなく RssAnon（+ VmSwap）を使うこと。
`MAX_DIMENSION`（30000）と `MAX_CANVAS_PIXELS`（12MP）は実機では測っておらず、階層1の値による仮置きのまま。

階層1（x86・maxrss）の初期見積もり（30MP の画像）:

| 30MP の画像に対する処理 | maxrss の増加（階層1・x86） |
|---|---|
| 表紙（JPEG 原本）を `draft()` なしでデコード | +123MB |
| 同・`draft('RGB',(250,250))` あり | +5MB |
| PNG の撮影日読み取り（全デコード相当まで進む場合） | +117MB |
| 同・上限で抑止 | +1MB |
| PNG 本体 | +129MB（上限超過のためスキップ） |
| WebP 本体 | +463MB（上限超過のためスキップ） |

**実機（階層3、arm64、v1.3.0）の実測**（アプリと別プロセスで稼働中、ホストの
MemAvailable 約190MB。デコード処理のピーク増加量）。WebP は標準経路（従来経路）の値:

| 処理 | 画素数 | ピーク増加 |
|---|---|---|
| 写真本体 PNG | 8MP | +41MB |
| 同 | 12MP | +61MB |
| 写真本体 WebP（標準経路） | 4MP | +65MB |
| 同 | 8MP | +121MB |
| 写真本体 JPEG（`draft` あり） | 24MP | +12MB |
| 同 | 40MP | +17MB |
| 表紙 JPEG | 40MP | +5MB |
| 表紙 PNG | 12MP | +51MB |
| 表紙 WebP（標準経路） | 8MP | +125MB |

走査（ローカル取得元）は 300枚・3アルバムで 1回目 1.47秒 / 2回目 0.66秒。
1MP あたりでは PNG が約5MB、WebP（標準経路）が約15MB と、WebP が3倍重い。

**WebP が重い理由と直接デコード**: Pillow 10.4.0 の WebP プラグインは静止画でも
WebPAnimDecoder 経由でデコードする。libwebp のキャンバス -> `get_next()` の bytes ->
Pillow のバッファと、同じ画像が複数回複製されるため約15MB/MP になる。原本モードの
静止画 WebP だけ、非公開 API `PIL._webp.WebPDecode` + `Image.frombuffer` で1回の
デコードに済ませる（`_decode_webp_direct()`）。Immich（`originals=False`）は変えない。

-   **処理順**: 元画像（`Image.open`）は形式・画素上限・Orientation を確定したら閉じてから
    デコードする。直接経路は「縮小 -> 回転」の順（原寸の transpose コピーを避けるため）。
    **Orientation 5〜8 の WebP は従来（回転 -> 縮小）と画素が完全一致しない**（寸法は一致）。
    実写の写真3枚（3000x2000 に拡大、RGB/RGBA、Orientation 5/6/8）で旧出力との PSNR は
    43〜51dB（階層1）。合成ノイズ画像では 24〜48dB と差が大きく出る。回転なし WebP・JPEG・
    PNG・Immich の出力はバイト一致。
-   **失敗の扱い**: `WebPDecode` が None（破損）・MemoryError はその1枚をスキップ
    （フォールバックしない）。API 異常だけ警告1回＋通常経路へ戻り、以後は使わず上限も 4MP。
    このとき `_DECODE_LOCK`（`threading.RLock`）を同じスレッドが再入する。
-   **階層1（x86）の maxrss 増加**（8MP。旧 -> 新。新は bytes 入力 / Path 入力）:

| 画像（8MP） | 旧 | 新（bytes / Path） |
|---|---|---|
| 静止 RGB | +127MB | +65MB / +65MB |
| RGBA + Orientation 6 | +177MB | +78MB / +91MB |
| lossless（ノイズ画像。最悪値寄り） | +150MB | +80MB / +103MB |
| アニメーション | +137MB | 上限 4MP によりスキップ |

    4MP の静止 RGB（Path）は +66MB -> +43MB。標準経路の実機実測（4MP で +65MB）に
    合わせ、標準経路になる場合の WebP 上限を 4MP にしている。Pillow は
    `requirements.txt` で 10.4.0 に固定しており、更新時は `WebPDecode` の存続を確認する。

-   **新経路の実機（階層3、arm64）の実測**（2026-10-01、v1.3.1 のイメージ〔ghcr の
    1.3.1〕。アプリと CPU を占有する別プロセスは停止、1ケース1プロセス、入力は Path
    〔ローカル取得元の実経路〕、ホストの MemAvailable 186〜224MB。maxrss 増分）:

| 処理 | 画像 | 増分 |
|---|---|---|
| 写真本体 静止 RGB | 4MP | +41MB |
| 同 | 8MP | +64MB |
| 写真本体 RGBA + Orientation 6 | 8MP | +90MB |
| 写真本体 lossless（ノイズ画像。最悪値寄り） | 8MP | +102MB |
| 写真本体 アニメーション | 8MP | 上限 4MP によりスキップ（+23MB） |
| 表紙 静止 RGB | 8MP | +64MB |
| 表紙 RGBA + Orientation 6 | 8MP | +90MB |

    比較として、同日の v1.3.0 旧経路（アプリ稼働中に測定）は 4MP +64MB / 8MP +125MB
    （上表の +121MB とは測定日・条件が異なる別測定）。

-   **最悪ケースの評価**: RGBA + 回転・lossless は +90〜102MB で、PNG 12MP（+61MB）より
    重い。アプリ稼働中の空き約170〜190MB に対して余裕は約70〜90MB。**8MP の上限は
    ユーザー判断で維持した。**

-   **上限と新経路を設けた根拠（実機の停止）**: v1.3.0 の旧経路で 8MP の WebP（+125MB）
    を処理した直後に、RGBA + 回転の 8MP（階層1で +177MB）を処理させたところ、
    アプリと別プロセスが稼働中の実機が応答しなくなり、systemd のハードウェア
    watchdog（1分）によるリセットと思われる再起動が起きた。journal には
    `systemd-shutdown` も OOM の記録も無く、直前に Wi-Fi ドライバ・dockerd・DNS の
    タイムアウトが並んでいた。**メモリ枯渇による停止という筋書きは推測であり、
    確定していない。** ただし重い WebP のデコードが実機で危険域に入りうることの
    根拠として、画素上限と直接デコード経路を設けた。

**キャッシュ再エンコード時の色差間引き（階層1）**: `photo_cache.py` の JPEG 保存を
既定（quality=90・4:2:0）のままにすると、イラストの線まわりに色にじみが出る。
原本から LANCZOS 縮小した基準との PSNR は、取得 `=w2048-h1200` の場合
30.7dB（イラスト）/ 34.2dB（写真）にとどまるが、**quality=95・4:4:4
（subsampling=0）に上げると 33.9dB / 38.6dB に改善する**（キャッシュ1枚は
約1.75倍、88KB→155KB）。原本モード（`originals=True`）の写真本体だけこの設定を
使う（Immich 側は変えない。`.claude/architecture.md`「対で更新が必要な箇所」参照）。

### 9-12. HEIC/HEIF のタイル単位デコード（ローカル / S3 取得元） — 【階層1で確認済み・実機（階層3）で並行化の所要時間・maxrss・描画 fps（`DECODE_NICE` 込み）まで測定済み】

2026-11-23、ブランチ `feat/heic-tiled-decode`。`src/heif_decode.py`（libheif を ctypes で
叩く）の検証。**各表の見出しに階層を明記する**（階層1 = x86 Dev Container、階層3 = 実機コンテナ。
階層2は未測定）。**上限値（タイル1枚 12MP / 全体 100MP / キャンバス 16MP）は仮置きのまま**
（実機で測ったサンプルはどの上限にも掛からなかったため、上限付近の挙動は未確認）。
サンプルは iPhone の HEIC（8064x6048 の grid 9x6、タイル 896x1024、`irot` = 270 で
見た目は 6048x8064 の縦長、ほかに HDR のゲインマップ等の補助画像あり）。libheif は
Debian trixie の 1.23.6（`libheif.so.1`）。

| 項目 | 結果（階層1） |
|---|---|
| 全体デコード（`heif_decode_image`、RGB 8bit、48MP）の maxrss | **約238MB**（先行 PoC の記録は約412MB。測定方法が異なる）。実機 RAM 416MB では他と合わせて成り立たない |
| タイル単位デコード＋整数倍縮小の maxrss（`PhotoCache.store_photo()`、別プロセス） | **約49MB**（`photo_cache` の import だけで約21MB。コピー済み bytes 入力で約56MB、cover で約61〜68MB）。写真本体・表紙とも同程度 |
| 所要時間（x86） | 写真本体 約2.8〜5.1秒、表紙 約2.4〜3.0秒。**Zero 2 W の実測は下記「並行化後の実機（階層3）の実測」を参照（48MP で 1 スレッド 27〜28秒）** |
| 向き補正の正しさ | 全体デコード（libheif 自身が `irot` / `imir` を適用）に対し、縮小率 1/2・1/4・1/16 で**画素差 0**。`irot` の 0/90/180/270 と `imir` の縦・横を、サンプルの `irot` ボックスをバイト置換した派生ファイルで確認（6通りとも差 0） |
| `process_image_transformations=1` のタイル座標 | サンプルで実際に正しく並ぶ位置と一致しなかった（返るオフセットは `(0, 928)`、正しくは x=96, y=0 相当。原因不明）。変換なしの座標＋`ignore_transformations=1` でデコードして自前で向きを補正する方針とした |
| タイルごとに任意倍率で LANCZOS 縮小した場合 | 倍率 0.2 で全体を一括で縮めた結果と**平均 2.3/255 食い違い**、タイル内で境界から離れるほど増えた（境界の位相ずれ）。整数分の1（`Image.reduce`。N はタイルの縦横の最大公約数の約数）にすると一致する |
| キャッシュ出力（1024x600 contain、JPEG q95 4:4:4）と、全体デコード→縮小の基準との差 | 平均 1.2〜1.6/255（JPEG の往復誤差 1.0〜1.5 とフィルタの差 0.3 で説明できる範囲）。見た目の確認でも継ぎ目は無い |
| 単一タイル経路（grid でない画像） | 全体を1回でデコードする経路が grid 経路と画素差 0（実在する単一画像のサンプルが無く、同じファイルでタイル数を1に偽装して確認。埋め込みサムネイル（thmb）は単独でデコードできた） |
| 上限・異常系 | タイル上限・全体上限・キャンバス上限の超過はいずれも thmb へ（全体上限超過はスキップ）。壊れたデータ・途中で切れたファイルは None を返しスキップ。libheif が使えない環境では一覧から外れる（ローカル / S3 とも確認） |
| EXIF（撮影日） | HEIF の Exif ブロック（先頭4バイトのオフセットを除去）を `parse_exif_date()` へ渡して読めた。`heif_image_handle_get_list_of_metadata_block_IDs()` は **NULL による個数問い合わせができず**（0 を返す）、`..._get_number_of_metadata_blocks()` で個数を先に取る必要がある |
| 既存経路の出力 | JPEG（EXIF 回転あり）/ PNG / WebP の写真本体・表紙を、`originals` の True / False と contain / cover / smart の全組み合わせ（バイト列・Path 入力）で**変更前（HEAD）とバイト単位で一致**（48通り） |

**構造体の根拠**: libheif v1.23.6 の公式ヘッダ（`libheif/api/libheif/heif_tiling.h` /
`heif_decoding.h` / `heif_properties.h` / `heif_metadata.h` / `heif_image.h`）。
`heif_image_tiling` は `top_offset` / `left_offset` の順（変換なしでは常に 0）、
`heif_decoding_options` は先頭が `uint8 version` / `uint8 ignore_transformations`
（以降は版ごとに成長するため `heif_decoding_options_alloc()` で確保する）。

**実機（階層3）の実測（2026-11-24、rc イメージ 1.7.0-rc.1、`IMG_8316.HEIC`＝48MP の iPhone
grid 9x6、タイル 896x1024、1スレッド＝並行化前）**

| 項目 | 結果（階層3、1スレッド） |
|---|---|
| 所要時間 | 写真本体 **26〜30秒**、表紙（短辺250px）も **26〜27秒**。別コンテナの boinc を止めても変わらない（1コアの HEVC デコードが律速と推測。実機は4コア） |
| maxrss（別プロセス） | 1024x600 contain **45〜49MB** / cover 55〜58MB / bytes 入力 49〜55MB / 1920x1200 contain 53〜55MB / 1920x1200 cover **103〜104MB** / 表紙 41〜45MB。`photo_cache` の import だけで約21MB |
| boinc 稼働中 | 上記とほぼ同値（contain 27〜29秒・43〜45MB 等）。boinc 停止中との差は誤差の範囲 |
| 送りの間隔との関係 | 既定の送り間隔は 10 秒。1枚 26〜30秒では**先読みが間に合わない**ため並行化（`DECODE_THREADS`）と thmb 利用（下記）を入れた |
| 並行化後の描画 fps への影響 | rc.2 実測は下記（3スレッドで約45 -> 約40、混ざりものあり）。rc.3 で `DECODE_NICE` = 10 により平均約40.5（nice 0 は約35.5）へ改善（下記）。採用値は `DECODE_THREADS` = **3**（1 コアを描画に残すため） |

**並行化後の実機（階層3）の実測**（2026-11-24、イメージ 1.7.0-rc.2、boinc 停止、単発 `docker run` で `PhotoCache(originals=True)` を直接呼ぶ。各3回の範囲、別プロセス。import のみで約21〜22MB。OOM なし。1920x1200 は2号機上で `display_size` を変えた計算で、1号機実機では未測定）。表は 時間 / maxrss。

| スレッド数 | 1024x600 contain | 1024x600 cover | bytes 入力 contain | 1920x1200 cover |
|---|---|---|---|---|
| 1 | 26.6〜28.4秒 / 45.6〜48.8MB | 27.4〜28.6秒 / 53.7〜54.5MB | 26.2〜28.1秒 / 52.1〜53.9MB | 29.5〜29.8秒 / 104.0〜106.3MB |
| 2 | 13.7〜16.3秒 / 58.8〜59.2MB | 14.1〜14.9秒 / 66.3〜68.1MB | 13.8〜14.2秒 / 65.3〜65.6MB | 17.2〜17.8秒 / 104.7〜109.9MB |
| **3（採用）** | 10.1〜11.4秒 / 70.6〜71.5MB | 10.0〜12.0秒 / 75.2〜80.5MB | 9.5〜11.3秒 / 76.1〜76.9MB | 13.3〜16.6秒 / 112.7〜116.0MB |
| 4 | 7.9〜8.7秒 / 68.9〜79.2MB | 8.0〜9.3秒 / 74.2〜89.9MB | 8.1〜9.1秒 / 75.7〜80.1MB | 12.0〜13.9秒 / 115.6〜121.3MB |

表紙（thmb 経路）: **0.37〜0.43秒 / 28.7〜28.9MB**（並行化前のタイル経路は 25.9〜27.3秒 / 41.2〜44.5MB）。
既定の送り間隔 10 秒に対し、3 スレッドで 10〜11秒と先読みがほぼ間に合う水準になる。

**並行化（`DECODE_THREADS`）と thmb 利用の階層1の値**（x86 4コア、2026-11-24、
同サンプル。並行化後の実機値ではない）:

| 項目 | 結果（階層1） |
|---|---|
| 画素 | `DECODE_THREADS` = 1〜4 の `decode()` 結果が変更前（HEAD）と**画素差 0**（縮小率 1/2・1/4・1/8・約1/13.4、Path / bytes 入力の両方）。`PhotoCache` 経由の写真本体（contain / cover / 1920x1200 cover）も出力が**バイト単位で一致** |
| 所要時間（1024x600 contain 相当、タイル経路） | 1 スレッド 2.7秒 → 2: 1.5秒 → 3: 1.1秒 → 4: 0.9秒 |
| maxrss（同上） | 1: 41MB → 2: 54MB → 3: 61MB → 4: 65MB（縮小率 1/4 では 53 → 74 → 86 → 98MB）。**スレッドごとに libheif の context とデコーダの作業領域を持つため、増分は「タイル1枚」より大きい** |
| thmb 利用（表紙） | サンプルの thmb（432x576）が表紙の必要寸法（短辺 250px）を満たすため、タイルをデコードせず thmb だけを使う。表紙 `store_thumbnail()` が約 2.8秒 → **0.1秒**、maxrss 44MB → 30MB。**出力は thmb 由来になるため従来のタイル経由の表紙とは画素が変わる**（写真本体は thmb の高さ 576 が 1024x600 contain の必要寸法 600 に届かずタイル経路のまま） |
| 異常系 | 途中で切れたファイル・壊れたタイルは None を返し、スレッド数・fd が元に戻る（スレッド 1・2・4、Path / bytes） |

**並行デコード中の描画 fps の実機（階層3）実測**（2026-11-28 15:12〜15:18 JST、イメージ
1.7.0-rc.2、画面点灯中、運用中アプリの平均 fps。各値はフレーム数の差÷経過時間）:

| 状況 | fps |
|---|---|
| 測定前 | 45.3 |
| コンテナ起動中（デコード無し） | 34.8 |
| `DECODE_THREADS` = 3 のデコード中 | **40.4**（5秒窓で 9.8〜49.6。1枚あたり 14〜20秒） |
| `DECODE_THREADS` = 4 のデコード中 | 37.1 |
| 測定後 | 44.8 |

**混ざりもの**: コンテナ起動が重なった区間があり、アプリの VmRSS が 6〜15MB（swap への
追い出し）の状態で測っているため、純粋なデコードの影響とは言い切れない。

**`DECODE_NICE`（デコードのワーカースレッドの nice = 10）を導入した**（2026-11-28）。
描画のメインループへ CPU を優先させる狙い。

**`DECODE_NICE` の効果の実機（階層3）実測**（2026-11-28 16:09〜16:15 JST、イメージ 1.7.0-rc.3、
2号機 Zero 2 W、画面点灯・省電力オフ、boinc 停止、単発 `docker run` で
`PhotoCache(originals=True)` を直接呼ぶ。1024x600 contain、`DECODE_THREADS` = 3。コンテナ起動後
30 秒待ってから nice 10 と 0 を交互に各3回。平均 fps は運用アプリの fps ログのフレーム数の差÷
経過時間、最小は 5 秒窓の最小値）:

| 状況 | 平均 fps（3回） | 5秒窓の最小 | 1枚あたり | maxrss |
|---|---|---|---|---|
| コンテナ起動後の待ち（デコード無し、30秒） | 45.4 | 33.5 | - | - |
| `DECODE_NICE` = 10 | 41.0 / 42.2 / 38.4（平均 **40.5**） | 30.2 | 14.1〜16.6秒 | 60.9〜65.9MB |
| `DECODE_NICE` = 0 | 38.6 / 32.6 / 35.3（平均 **35.5**） | 10.2 | 14.7〜17.6秒 | 66.4〜70.3MB |
| 測定後 | 45.7 | - | - | - |

**結論**: nice 10 で平均 fps が約5改善し、大きな落ち込み（10 台）が無くなった。デコード時間は
遅くならない。**`DECODE_NICE` = 10 を採用（確定）。**

**注意**: アプリ本体の VmRSS は 6〜17MB で swap に追い出されている状態での測定（HEIC とは別の
既存の状態。別途調査）。rc.2 の測定より1枚の時間が長い（14〜17秒 vs 10〜11秒）のは、画面点灯で
アプリが CPU を使うため。

**残課題**: ①3つの上限の妥当性、②10bit・HDR・アルファ付きの HEIC の挙動
（階層1でも未確認。RGB 8bit interleaved を要求して libheif に変換させる想定）、
③Android（Samsung 等）の HEIC のタイル寸法、
④並行デコードが階層1で1回だけ `Decoder plugin generated an error` で失敗し、その後 1/3/4
スレッド各25回（計75回）では再現しなかった（原因未確定。再発したら再現条件を記録する）。

---

## 10. システム構成・デプロイ

### 10.1. 実機

Raspberry Pi Zero 2 W (ARM64) が LAN 内で稼働しており、**SSH でアクセスできる**。
Docker とリモート管理 UI のエージェントが導入済みで、リモート運用されている。

*   **Full KMS**: `config.txt` の `dtoverlay=vc4-kms-v3d`。OS の既定で有効（ホスト側。確認のみ）。
*   **zram swap**: OS の既定（`rpi-swap` パッケージ）で有効。512MB の保険になる（ホスト側。作業不要）。
*   **自動起動**: `docker-compose.yml` の `restart: unless-stopped` による。

### 10.2. 開発環境

photo-frame の Dev Container + VNC 構成（Xvfb + fluxbox + x11vnc + noVNC）を移植した。
pygame-ce も SDL2 ベースであるため、`SDL_VIDEODRIVER=x11` に切り替えるだけで
Windows 側の VNC（`http://localhost:6080/vnc.html?show_dot=true`）で UI レイアウトとロジック層を確認できる。
Kivy 由来の依存（GStreamer 一式 / `libmtdev` / wayland / `npm`）は持ち込んでいない。

*   **Dockerfile は `base` → `dev` → `runtime` の3ステージ構成。** `runtime` を最終ステージに
    置くことで、本番の `docker compose build`（`target` 未指定）は従来どおり `runtime` を生成する。
    `dev` は `docker-compose.dev.yml`（`target: dev`）からのみ使う。
*   **開発用の Immich は立てない。** 既存のセルフホスト Immich を `.env` の
    `IMMICH_BASE_URL` / `IMMICH_API_KEY` で指す。写真取得元は `.env` の
    `PF_PHOTO_PROVIDER`（既定 `immich`）で選ぶ（3.3節参照）。
*   **Python 依存はイメージに焼く（venv 無し）。** `base` ステージで pip install 済みのため、
    階層1と階層3で同一バージョンを保証する。
*   **解像度は実機と同じ 1024x600。** `.devcontainer/start-vnc.sh` の Xvfb / x11vnc も
    1024x600 で起動する。
*   **`SDL_RENDER_DRIVER` は階層1と階層3で異なる値になる。** `dev` は x86 / llvmpipe
    向けの `opengl`、`runtime` は VideoCore IV 向けの `opengles2`。混同して本番の値を
    書き換えないこと（`.claude/architecture.md`「対で更新が必要な箇所」参照）。
*   **ホストの `~/.claude` を任意でマウントできる。** `docker-compose.claude.yml`
    （リポジトリルート）が `.env` の `HOST_CLAUDE_DIR` 未設定時は名前付きボリューム
    `claude-config` に、設定時はそのパスを `/home/app/.claude` へ bind mount する。
*   関連ファイル: `Dockerfile`（3ステージ） / `docker-compose.dev.yml`（階層1用サービス。
    デバイスパススルー無し） / `docker-compose.claude.yml`（Claude 設定マウント） /
    `.devcontainer/devcontainer.json` / `.devcontainer/start-vnc.sh` / `.devcontainer/README.md`。
    いずれも本番用の `docker-compose.yml` には手を入れていない。

### 10.3. 検証環境の3階層

**どの階層で確認したかを常に明示すること。上位で動いても下位で動く保証はない。**

| 階層 | 環境 | 検証できること | 検証できないこと |
|---|---|---|---|
| 1. Dev Container | x86 / x11 / VNC | UI レイアウト、ロジック層、Immich 疎通 | ARM 挙動、KMSDRM、メモリ実態 |
| 2. 実機ホスト直実行 | ARM64 / kmsdrm | KMSDRM 描画、タッチ、GPIO、消灯、fps | コンテナ特有の制約（9-6 / 9-8） |
| 3. 実機コンテナ | ARM64 / Docker | **最終的な運用形態のすべて** | — |

**最終的な性能・メモリの数値は階層3で測ったものを正とする。**

### 10.4. デプロイ手順

1.  リポジトリを実機へ配置し、`.env.sample` → `.env`、
    `config/settings.sample.json` → `config/settings.json` をコピーする。
    `env_file` は必須指定のため、`.env` が無いと起動しない。
2.  イメージを用意する。**正規の経路は GHCR から pull すること**
    （`docker compose pull`）。`v*` タグを push すると `.github/workflows/release.yml`
    が `ubuntu-24.04-arm` ホストランナーで arm64 イメージをビルドし
    `ghcr.io/seizu-dev/raspi-photo-frame` へ push する。**GHCR パッケージは
    初回は非公開で作られるため、GitHub の Package settings で Public にしておく**
    （非公開のままだと実機で `docker login` が必要になる）。
    GHCR に届いていないタグや手元の修正を試すときは、実機ネイティブビルド
    （`docker compose build`。QEMU 不要）へフォールバックできる。
    **ビルド中は CPU 飽和で SSH（Cloudflare Tunnel）が落ちるため、
    `setsid nohup` で切り離してログをポーリングで回収する。**
3.  `docker compose up -d` で起動する。デバイスパススルーと `group_add` は
    `docker-compose.yml` に記述済み。**`mem_limit` は指定しない**（第5.4節。
    `cgroup_disable=memory` のため機能しない）。
4.  `docker compose logs -f` で確認する。**fps が垂直同期 49.61Hz 付近に収まっていること**が
    実際に表示されている根拠になる。`docker stats` は `0B / 0B` を返すため、
    メモリはアプリが出力する `VmRSS` を見る。
5.  リモート管理 UI 経由でログ確認・再デプロイ・再起動を行う。

自動起動は `restart: unless-stopped` による。GID（`video` 44 / `render` 992 /
`input` 996 / `gpio` 986）はホスト固有のため、別機ではまず
`getent group video render input gpio` で確認し、`.env` で上書きする。

**通常の更新**は `docker compose pull && docker compose up -d`。
**新しいバージョンをリリースするとき**は `git tag vX.Y.Z && git push origin vX.Y.Z`
で GitHub Actions を起動する。
