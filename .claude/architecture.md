# アーキテクチャ方針

完全な仕様は `SPECIFICATION.md` を参照する。このファイルには**エージェントが常に守るべき決定事項と禁止パターン**だけを置く。

## 全体構成

Raspberry Pi Zero 2 W (ARM64) 上の **Docker コンテナ**で動作する Python シングルアプリケーション。
Immich から取得した写真をスライドショー表示し、人感センサーで省電力制御を行う。
デスクトップ環境を持たず、SDL2 の KMSDRM ドライバで直接描画する。

**実機は SSH でアクセスできる。** Docker とリモート管理 UI のエージェントが導入済みで、
リモート運用されている。仕様上の未確定事項は机上で推測せず、実機で測って確定させること。

**ロジック層と描画層を明確に分離する。** ロジック層は先行プロジェクト photo-frame
（非公開）から移植し、描画層は新規実装する。

## 最大の制約

**RAM 512MB。** 設計・実装のあらゆる判断でこれを最優先に考慮する。
削減効果はフレームワーク選択よりも「画像バッファの枚数」と「画像パイプライン」の方が大きい。

**OS が認識するのは 416MB**（CMA に 256MB 予約されるため）。そこから
Docker 基盤 約75MB と他コンテナを引いた残りがアプリの取り分。
アプリ本体の実測は maxrss 75〜83MB。`mem_limit` による強制はできない。

## 確定した技術的決定事項

1.  **GUI フレームワークは pygame-ce。**
    Kivy / LVGL / DRM直描画 / Slint を比較して決定した。
    -   Kivy が持つ Kv パーサ、プロパティ/バインディングシステム、独自イベントループ、
        グラフィックス命令ツリーを排除するのが狙い。
    -   LVGL は本体こそ軽量で v9 系は DRM+EGL のハードウェアアクセラレーションにも対応するが、
        **CPython バインディングが beta**（PyPI `lvgl` 0.1.1b0）。MicroPython 採用は
        `requests` / `Pillow` / 既存ロジック層の放棄を意味するため見送った。
    -   CPython インタプリタと画像バッファが支配的なため、LVGL の footprint 優位
        （数百KB）は誤差の範囲に収まると判断した。
2.  **描画は `pygame._sdl2.video` の `Renderer` / `Texture` を使う。**
    クロスフェードは `Texture.alpha` の変更で表現し、合成を GPU に委ねる。
    **`SDL_RENDER_DRIVER=opengles2` の指定が必須。**既定の `opengl` では
    テクスチャ描画が例外も出さずに無視され、画面に何も出ない（VideoCore IV は GLES2 のみ対応）。
    実測 294.9 fps（1024x600 フルスクリーンのアルファ合成）。
3.  **ディスプレイは mini HDMI + USB タッチ。1024x600 @ 49.61Hz。**
    Zero 2 W に DSI コネクタは存在しない。タッチは USB HID として `evdev` で読める。
    **`cmdline.txt` の `video=HDMI-A-1:1024x600MR@50e` が必須**（変換アダプタのクロック上限のため。
    消すと画面が映らない）。テクスチャ1枚は 1024 x 600 x 4 = 約 2.34MB。
4.  **画像は「表示解像度で確定済み」の状態でディスクキャッシュする。**
    実行時リサイズを行わない。
5.  **ロジック層は photo-frame から移植し、GUI 層のみ新規実装する。**
7.  **ディスプレイ消灯は ctypes 経由の DRM DPMS で行う。**
    既定は DRM DPMS。1号機（Pi 3B + HDMI パネル）向けに `PF_DISPLAY_POWER=gpio_backlight` を
    選べる（1号機のホストで GPIO 26 だけでバックライトを点け消しできることは確認済み
    〈2026-11-14、階層2相当の直接操作〉。**アプリ（コンテナ）経由の動作も確認済み**
    〈2026-11-14、1号機の実機コンテナ＝階層3。ただし GHCR の latest に未コミットの
    `main.py` / `src/` を bind mount で重ねた構成で、タグ付きリリースのイメージでは未確認〉）。
    -   `vcgencmd display_power` は Full KMS では無効（photo-frame は HDMI パネルの
        バックライトを GPIO 26 で切っていた。2号機のパネルにはその配線が無い）
    -   `/sys/class/graphics/fb0/blank` は SDL が DRM master を握ると無効になる
    -   CEC はパネルが非対応
    -   **DRM master は1プロセスのみ。** 消灯時は SDL を破棄して master を解放し、
        `drmSetMaster` -> `DPMS=3` を行う。復帰は `DPMS=0` -> `drmDropMaster` -> SDL 再生成
    -   `--privileged` / `sudo` / 追加デバイスはいずれも不要
6.  **Docker コンテナとして実機上で稼働させる。**
    -   OS は Raspberry Pi OS Lite **ARM64 (64bit) で確定**。32bit との比較は行わない。
    -   自動起動は `restart: unless-stopped` による。systemd ユニットは作らない。
    -   **`mem_limit` は使用できない**（実機は `cgroup_disable=memory` で起動）。
    -   **正規のビルド経路は GitHub Actions。** `v*` タグを push すると
        `ubuntu-24.04-arm`（公開リポジトリで無料・GA の arm64 ホストランナー）が
        実機と同じ arm64 でネイティブビルドし、GHCR（`ghcr.io/seizu-dev/raspi-photo-frame`）
        へ push する。実機は `docker compose pull` で取得するだけでよい。
        **QEMU クロスビルドは引き続き不要**（ホストランナー自体が arm64 のため）。
        Zero 2 W 上でのネイティブビルドは apt/pip で 10 分以上かかり CPU 飽和で
        SSH（Cloudflare Tunnel）が落ちる（2026-09-19 にはビルド中のハングも発生した）ため、
        実機ビルド（`docker compose build`）は GHCR に届かないときのフォールバックとして残す。
    -   デバイスは `/dev/dri`（描画）、`/dev/input/*`（タッチ）、`/dev/gpiochip*`（センサー）を
        パススルーし、`group_add` で `video` / `input` / `gpio` の GID を与える。

## 禁止パターン

以下は方針であり、実装の都合で崩してはならない。破ると Zero 2 W で成立しない。

-   **フルスクリーンのアルファ合成を CPU 側（`pygame.Surface.blit`）で行わない。**
    1024x600 の毎フレーム合成が CPU に来ると破綻する。
-   **テクスチャを 3枚を超えて常駐させない**（現在の写真 / 次の写真 / UI オーバーレイ）。
    設定値 `max_slides_in_memory` を無視して増やさない。解放漏れにも注意する。
-   **描画パスで画像をリサイズしない。** リサイズはキャッシュ生成時に済ませる。
-   **オーバーレイ（時計・写真カウンタ・説明文）を毎フレーム再描画しない。**
    内容が変化したときのみ Surface に描いて Texture を再生成し、以降は使い回す。
-   **先読みを次の1枚より増やさない。** メモリ上限を保つため。
-   **写真リスト全体を展開してメモリに持たない。**
-   **photo-frame のコードを無検証でコピーしない。** Pi 3 Model B + GPIO バックライト + Kivy 前提の
    記述が含まれる。`vcgencmd display_power` のようなレガシー前提の手法は
    Zero 2 W + Full KMS でそのまま通用するとは限らない。
-   **`--privileged` に安易に倒さない。** 必要最小限のデバイスと capability で成立させる。
    どうしても不可能な場合のみ、理由を記録した上で緩和する。
-   **画像キャッシュを永続ボリュームに置かずコンテナ内に置かない。** 再作成のたびに
    再ダウンロードすると 2.4GHz Wi-Fi の帯域を浪費する。
-   **秘匿情報（`config.py` / `settings.json`）をイメージに焼き込まない。** ボリュームで渡す。
-   **HEIC/HEIF の原本を Pillow・libheif の全体デコードで開かない。** ローカル / S3 取得元
    に限り、`heif_decode.py` の**タイル単位デコード**（grid の各タイルをデコード→即縮小→
    キャンバスへ貼る。階層1の実測で 48MP が maxrss 約49MB）だけを許可する。
    **Google Drive は従来どおり**サーバー側の縮小（`thumbnailLink`）が使えない場合は
    スキップし、JPEG/PNG/WebP に限って原本へフォールバックする（Drive の原本 HEIC は
    デコードしない）。**Immich 経路（`originals=False`）には掛けない。**
-   **画素上限なしで原本をデコードしない。** `PhotoCache`（`originals=True`）は
    **形式別の上限 `original_pixel_limit()`**（JPEG 40MP = `MAX_ORIGINAL_PIXELS`、
    PNG・その他 12MP（**非インターレースかつ幅・高さが `png_decode.MAX_DIMENSION`（30000）以下の PNG で `png_decode.available()` のときは行単位
    デコードのため `original_pixel_limit_for()` が 52MP = `MAX_ORIGINAL_PIXELS_PNG_STREAM` を返す。
    実機（階層3、v1.8.0-rc.1）の実測で維持。50MP でアプリ本体の VmHWM 72MB、所要時間は GIL の手放し方の
    改善後で約32〜34秒**）、WebP は直接デコード経路の静止画のみ 8MP。アニメーション WebP と
    `WebPDecode` が使えない場合は通常経路なので 4MP = `MAX_ORIGINAL_PIXELS_WEBP_FALLBACK`）
    を超える画像をデコード前にスキップする。
    JPEG は `draft()` の縮小デコードが効くが PNG/WebP には無いため厳しくしてある。
    **HEIC/HEIF はこの表の対象外で `heif_decode.py` が別の上限（タイル1枚 / 全体 / キャンバス）を持つ。**
    **PNG/WebP の値は実機（階層3、v1.3.0）の実測に基づく**（SPECIFICATION.md 9-11）。
    WebP の直接デコード経路（8MP）の実機値（v1.3.1、階層3）は静止 RGB +64MB、
    RGBA+回転 +90MB、lossless +102MB（旧経路は 8MP で +125MB）。
-   **EXIF 補正（`exif_transpose`）を Immich 経路に掛けない。** `delivers_originals`
    が True の取得元（Drive）だけに適用する。
    そのため `immich_api.py` の `fetch_photo()` は、Orientation 付き・向き不一致の
    fullsize を採用せず preview を使う（fullsize は原本で向きが未補正のため）。
-   **署名付き URL（Drive の `thumbnailLink` 等）とアクセストークンをログに出さない。**

## ディレクトリ構成

```
.github/workflows/release.yml  タグ push で arm64 イメージをビルドし GHCR へ push・Release 作成
Dockerfile                  実行イメージ（arm64 / python:3.13-slim ベース）
docker-compose.yml          デバイスパススルー・非root・ボリューム定義
main.py                     アプリケーションループ / 画面遷移
src/
  photo_provider.py         写真取得元（provider）の抽象化層（新規。Protocol / 工場関数 /
                            起動時の設定整合。PR1/PR2: .claude/plans/abundant-weaving-kernighan.md）
  immich_api.py             Immich API クライアント（photo-frame から移植・改修。
                            PhotoProvider Protocol を満たす）
  gdrive_api.py             Google Drive の共有フォルダを写真取得元にする
                            PhotoProvider 実装（新規。PR2）。サーバー側の縮小
                            （thumbnailLink）を優先し、原本は例外経路として扱う
  local_api.py              ローカルフォルダを写真取得元にする PhotoProvider 実装
                            （新規。サブフォルダ＝アルバム。原本モード。HEIC は libheif が
                            使えるときだけ一覧に載せる）
  s3_api.py                 S3 互換ストレージ（GCS の XML API 等）を写真取得元にする
                            PhotoProvider 実装（新規。path-style・GET のみ。SigV4 署名は
                            hmac/hashlib で自前。local と同じ ID 形式・原本モード）
  provider_util.py          local_api / s3_api / photo_cache が共用する部品（ID の
                            base64・ハッシュ、EXIF の撮影日の解析。他の自作モジュールを
                            import しない）
  heif_decode.py            HEIC/HEIF のタイル単位デコード（新規。libheif.so.1 を ctypes で
                            遅延ロードして使う。ローカル / S3 の原本モード専用。photo_cache の
                            _encode_heif() だけが呼ぶ。pillow-heif は使わない）
  png_decode.py             PNG の行単位デコード（新規。libspng.so.0 を ctypes で遅延ロード。
                            原本モード（ローカル / S3 / Drive 原本）の非インターレース PNG 専用。
                            photo_cache の _encode_png_stream() だけが呼ぶ）
  photo_cache.py            表示解像度確定済み画像のディスクキャッシュ（再設計。
                            取得元ごとに namespace でサブディレクトリを分ける）
  photo_source.py           provider とキャッシュを繋ぐ層（新規。フォールバックと表示順。
                            favorites/album/daily_pickup の振り分けもここで持つ）
  daily_pickup_manager.py   デイリーピックアップ（移植）
  config_manager.py         設定の読み書き（移植）
  motion_sensor.py          AM312 人感センサー（gpiod で再実装）
  touch_watcher.py          /dev/input の直読み（新規。消灯中の復帰に必須）
  display_manager.py        ディスプレイ電源制御（再実装。DRM DPMS / GPIO バックライトの切り替え）
  power_schedule.py         時間帯による省電力モードの判定（新規）
  gui/
    renderer.py             SDL のライフサイクル / テクスチャ / フォント / 入力正規化
    overlay.py              時計・カウンタ・説明文・ステータス・メモリ表示 / カウントダウンゲージ
    text.py                 文字テクスチャの生成と折り返し（overlay の _Text を切り出した共用部品）
    transitions.py          遷移効果の描画（crossfade / fade_black / slide / wipe）と random の抽選
    widgets.py              Label / Button / Toggle / Slider / Spinner / ScrollView
    screens/                slideshow.py / menu.py / settings.py / album.py
```

## 対で更新が必要な箇所

片方だけ直すと壊れる組み合わせ。変更時は必ず両方を確認する。

-   `settings.json` / `settings.sample.json` のキー ↔ `config_manager.py` のデフォルト値
    ↔ 基本設定画面のウィジェット（**3点セット**。1つでも欠けると設定が反映されない）
-   `PhotoProvider.album_thumbnail_expires` ↔ `gui/screens/album.py` の
    `_request_stale_refresh()` ↔ 設定キー `cache_lifetime_hours` ↔ `PhotoCache` の
    サムネイルが `_touch()` されない前提（mtime = 最後に `store_thumbnail()` した時刻）。
    Immich は表紙を差し替えると `albumThumbnailAssetId` 自体が変わり
    `PhotoCache` のキャッシュキーが変わって自然に作り直されるため `False`。
    Drive はフォルダの表紙を固定キー（`albumThumbnailAssetId='cover'`）で表すため
    キーが変わらず、`True` にして `album.py` 側が `cache_lifetime_hours` 超過を
    `is_thumbnail_stale()` で判定し取り直しを依頼する。**`get_photo_path()` と違い
    `get_thumbnail_path()` は `_touch()` を呼ばない**契約を崩すと、閲覧するだけで
    mtime が更新され続け「古いのに古いと判定されない」状態になる
-   `settings.json` の `motion_sensor_enabled` ↔ `config_manager.py` の既定値 ↔
    基本設定画面のウィジェット ↔ **`main.py` の `_apply_motion_sensor_setting()`**。
    設定キーと画面だけ足して `main.py` の配線を忘れると、**トグルは動くのに GPIO が
    解放されない**（表示上は無効なのにセンサーが生きたままになる）。`main.py` 側は
    `MotionSensor.start()` の戻り値ではなく「意図した状態」を別フラグで持つ契約である
    ことにも注意する（開発環境では `start()` が常に False を返すため、戻り値だけで
    判定すると常に無効扱いになってしまう）
-   `settings.json` の `power_schedule_enabled` / `_start` / `_end` / `_off_hours`
    （4キー）↔ `config_manager.py` の既定値 ↔ 基本設定画面のウィジェット ↔
    `main.py` の `_update_power_saving()` の分岐 ↔ `power_schedule.py` の
    `normalize()` の既定値。**設定値そのものの反映には `_on_setting_changed()` への
    配線を持たない**（`power_saving_timeout` と同じく、`_update_power_saving()` が
    毎ループ `config.get()` で読むため）。**ただし `_schedule_changed_by_user` の
    印を立てるためだけに配線が要る**（次の bullet を参照。3点セットだけ足して
    満足しないこと）。
    `power_schedule_start` / `_end` は「0時からの分」（int）で持ち、Slider に
    そのまま渡す契約（`"09:30"` のような文字列は min/max/step で扱えない）。
    表示は `src/i18n.py` の `format_minutes()` が `time_format` に従って整形する
    （`gui/widgets.py` の `Slider.format_value` フックを `settings.py` が
    描画時にクロージャで渡す。ビルド時に `time_format` の値を束縛すると
    `time_format` を変えても表示が古い書式のまま残る）。
    **`power_schedule.py` の `MAX_MINUTE`（1410）↔ `settings.py` の `_ROWS` にある
    `power_schedule_start` / `_end` の Slider の `max_value`（1410）も対。** Slider は
    30分刻みで 23:30（1410分）までしか作れない（24:00 は選べない）ため、
    `normalize()` の範囲チェックもこれに合わせてある。ここを
    `MINUTES_PER_DAY - 1`（1439）のままにすると、Slider では絶対に作れない
    1411〜1439 の値（`settings.json` を手編集した場合）を正規化が「有効」として
    通してしまい、画面の表示可能範囲と設定ファイルの許容範囲がずれる
-   `main.py` の `_update_power_saving()` が `power_schedule.MODE_FORCE_OFF` へ
    遷移した瞬間に行う即消灯 ↔ **`_on_setting_changed()` が立てる
    `self._schedule_changed_by_user` の印**。基本設定画面で `power_schedule_off_hours`
    を強制消灯へタップで切り替えると、その操作自体で force_off への遷移が起きる。
    ここで無条件に消灯すると、直後の force_off 本体の分岐がタッチ入力を見て
    即座に再点灯してしまう（DPMS Off→On の連続 + `display_wakeup_delay` ぶんの
    入力無効）。**最初は `TouchWatcher.consume_input()`（タッチ入力）で見分けようと
    したが不十分だった**: Dev Container には入力デバイスが無く常に False、実機でも
    `TouchWatcher` は別スレッドのため `_update_power_saving()` と同じループ反復で
    同じ入力を読める保証が無い。`_on_setting_changed()` は
    `SettingsScreen.handle_input()` の TAP_UP から同期的に呼ばれ、run() は
    `_handle_events(now)` の直後に `_update_power_saving(now)` を呼ぶため、
    ここで印を立てれば TouchWatcher の有無やスレッドのタイミングに依存せず
    開発環境と実機で同じ挙動になる。印は `_update_power_saving()` の呼び出しごとに
    必ず1回だけ下ろす（モード遷移が起きなかった回でも下ろす。次に本当に時刻境界で
    遷移したときへ誤って持ち越さないため）。遷移時の即消灯は
    **`not schedule_changed`（印が立っていないとき）に限る**契約にしてあるので、
    この条件を外して「遷移したら常に消灯」に戻さないこと
-   `gui/renderer.py` の `ui_scale` / `px()` ↔ レイアウト定数を使う側
    （`gui/widgets.py` / `gui/screens/menu.py` / `settings.py` / `album.py` /
    `gui/overlay.py`）。これらのモジュールの寸法定数は「基準解像度 1024x600 に
    おける論理px」であり、`Widget.rect` を組み立てる時点や `Renderer.fill_rect()` /
    `draw_rect()` を直接呼ぶ箇所で `px()` を通す契約になっている
    （SPECIFICATION.md 5.5）。**新しい寸法定数を足したときに `px()` を通し忘れると、
    その要素だけ高解像度で小さいまま残る**（1024x600 では倍率が 1.0 になり誤りが
    表面化しないため、高解像度での目視でしか気づけない）。逆に `Label`/`Button` の
    `font_size` のように「渡す側は論理px、ウィジェット内部で1回だけ `px()` する」
    契約のものに呼び出し側で `px()` した値を渡すと二重適用になる。
    **オーバーレイの文字サイズ（`comment_font_size` とそこから派生する
    `RATIO_*`）だけはスケール対象外**なので、`overlay.py` に新しい文字要素を
    足すときは寸法（スケール対象）と文字サイズ（対象外）を混同しないこと。
    **`overlay.py` の `_bottom_bar_height()` も同じ理由でスケール対象外**
    （中に入る文字が `comment_font_size` 由来のため、帯の高さも文字サイズに
    連動させたままにしてある。見た目は寸法定数だが `px()` を通さない例外）。
    見た目に釣られて `px()` を足すと、文字は元のサイズのまま帯だけ厚くなり
    中央からずれる
-   `SPECIFICATION.md` の決定事項 ↔ `.claude/architecture.md` の確定事項
-   要検証事項を潰したとき: `SPECIFICATION.md` 第9章 ↔ `.claude/context/known-issues.md`
-   `PF_DISPLAY_POWER` / `PF_BACKLIGHT_GPIO` / `PF_MOTION_SENSOR_GPIO` ↔ `main.py` の
    環境変数の解析 ↔ `display_manager.py` のバックエンド分岐 ↔ `.env.sample` ↔
    README 2本。**既定値は `drm_dpms` / 26 / 18。未設定時は2号機の現行動作と同じになる契約**
    （未設定の既存環境の挙動を変えない）。`gpio_backlight` でも SDL 破棄→再生成の
    流れを DPMS と共通にしているため、**`main.py` の消灯まわりと `generation` 追従を
    方式ごとに分岐させない**。復帰の順序は「SDL 再生成 → 数フレーム描画 → バックライト High」
    （先に点けるとコンソールが一瞬見える。`main.py` が `present()` の直後に
    `DisplayManager.notify_frame_presented()` を呼び、3回目で点灯する。**この呼び出しを消すと
    1号機は復帰後も消灯したままになる。** 1号機の実機コンテナ〈階層3、v1.8.2-rc.1〉で
    コンソールが見えないことを目視で確認済み。2026-12-31）。DRM master は触らず、GPIO は起動時に確保して
    消灯中も保持し、終了時は High にしてから解放する（解放後も出力値が保たれることは
    1号機のホストで確認済み。2026-11-14、`gpioset` で release 後に `pinctrl get 26` が
    `op lo` / `op hi` のままであることを Low・High 双方で確認。階層2相当でアプリ未使用）。
    **`docker-compose.yml` の `devices`（`/dev/gpiochip0`）と `group_add`（`GID_GPIO`）も対**。
    外すと gpio_backlight の確保が失敗し、警告1行で消灯が黙って無効になる。コンテナ経由の動作は
    1号機で確認済み（2026-11-14、階層3。GID は2号機と同じで変更不要。bind mount 構成）
-   `display_manager.py` の消灯方式 ↔ SPECIFICATION.md 9-1 の検証結果
    ↔ `docker-compose.yml` のデバイスパススルー（消灯にデバイスが要る方式を選んだ場合）
-   `requirements.txt` ↔ `Dockerfile` の apt 依存（pygame-ce は SDL2 のランタイムを必要とする）
-   `max_slides_in_memory` ↔ テクスチャ実サイズ（1024x600x4 = 2.34MB/枚）↔ 9-5 の実測値
-   `photo_cache_max_mb` ↔ `photo_cache.py` の `enforce_limit()` ↔ 基本設定画面のウィジェット
    （`gui/screens/settings.py` の `_ROWS`。**3点セットは揃っている**）。
    **`0` は「無制限」を意味する特別値**で、`enforce_limit()` は `limit_mb <= 0` で
    何もせず戻る。スライダーは数値をそのまま表示するため、意味は表示名の側に
    埋め込んである（`（0で無制限）`）。片方だけ変えると 0 の解釈がずれる。
    **保存経路（`store_photo()`）は `ENFORCE_EVERY_N_STORES` 回ごとに
    `_schedule_enforce()` で走査を背景のデーモンスレッド1本（実行中なら起動しない）へ
    任せ、保存したワーカーはすぐ戻る。** 先読みワーカー
    （`slideshow.py` の `_request_load` → `photo_source.ensure_photo` → `store_photo`）の
    戻り道で同期走査すると、走査中は先読み結果が届かず自動送りが見送られ続ける
    （実機で保存20回目・40回目の直後に 74〜92 秒停止。キャッシュ 3,082 ファイル、
    メモリ圧迫下）。**`store_photo()` の中で `enforce_limit()` を同期で呼ぶ形に
    戻さないこと。** `enforce_limit(force=True)`（起動時・`photo_cache_max_mb` 変更時・
    `warm_cache.py`）は同期のまま。カウンタは `_count_lock`、走査と削除は `_lock` と
    分けてある（同じロックだと、走査中ずっと `_lock` が保持されるため保存ワーカーが
    カウンタを触るだけで走査完了を待たされる）。「写真をキャッシュしました」のログは
    走査より前に出るので、走査が遅いとログ上は「キャッシュ済みなのに送られない」
    ように見えていた
-   `gui/renderer.py` の `PRESENT_YIELD_SEC` ↔ 先読み（`slideshow.py` の
    `_request_load`）・アルバム画面のサムネイル取得などワーカースレッドの
    ダウンロード速度 ↔ fps。`present()` の直前の `time.sleep` が GIL を手放し、
    垂直同期待ちで止められていたワーカーの受信を進める。**消すと初回一巡で先読みが
    送りの間隔に間に合わず、ゲージが 95% で止まったまま待たされる。** 値を変えるときは実機で fps と
    1枚あたりの取得時間を測る。実測（階層3、CPU を占有する別プロセスを止めた状態、
    preview 8枚）: sleep なし 約2.8秒/枚、1ms 約1.0秒、2ms 約0.66秒、4ms 約0.5〜0.6秒。
    fps は全条件 43〜49 で sleep の長さと相関なし
-   `gui/renderer.py` の `generation` ↔ テクスチャを保持する側
    （`slideshow.py` の `_recreate_if_needed` / `overlay.py` の `_Text`）。
    **消灯で SDL を破棄するとテクスチャは全て無効になる。** 世代の変化を見て
    作り直す実装が片方でも欠けると、復帰後に真っ黒になるか
    `Parameter 'texture' is invalid` で落ちる
-   `gui/renderer.py` の復帰待ちウィンドウ（`open_wake_window` / `poll_wake_window` /
    `close_wake_window`）↔ `main.py` の `_poll_dev_wake_window()` と
    `IS_DEV_ENVIRONMENT` のゲート ↔ `Renderer.create()` / `destroy()` 冒頭の
    `close_wake_window()`。**開発環境（Dev Container / x11）専用**で、実機で開くと
    SDL が DRM master を握ってしまい消灯そのものが壊れるため、判定は
    `main.py` と `gui/renderer.py` の両方で `IS_DEV_ENVIRONMENT` を直接見る
    （`DisplayManager.available` では代用しない。libdrm の読み込み失敗でも
    False になりうるため）。復帰待ちウィンドウは `generation` を変えない
    （進めるのは `destroy()` だけ）。`create()` / `destroy()` 冒頭の
    `close_wake_window()` を外すと、pg.display の二重初期化や終了時の閉じ漏れになる
-   `gui/screens/album.py` の `_sync_visible_cells()` ↔ `_AlbumCell.release_labels()`
    ↔ `THUMBNAIL_MARGIN_ROWS` / `LABEL_MARGIN_ROWS`。
    **アルバム選択画面は「可視範囲の周辺だけテクスチャを持つ」契約**で、
    サムネイル（1枚 333KB。前後1行）とアルバム名（小さい。前後3行）で
    保持する範囲が違う。解放の駆動は `_sync_visible_cells()` の1か所にあり、
    セル側の受け口が `release_labels()`。片方だけ触ると、テクスチャが解放されず
    アルバム数に比例して積み上がるか（600件で1,177本を実測）、逆に可視範囲の
    セルまで解放して毎フレーム作り直しになる。**解放は「前回の範囲との差分」で
    行っている**（`self._label_range`）ため、範囲の求め方を変えるときは
    覚えておく側も必ず合わせること。アルバム名の余白を広く取っているのは
    往復スクロールでの再生成を減らすためで、一方向スクロールでは差が出ない
-   `gui/renderer.py` の `normalize_events()` のマウス DOWN 座標補正（`_mouse_down_pos()`）
    ↔ 絶対座標マウスとして認識されるタッチパネル（1号機 TSTP MTouch）↔ `ScrollView` の
    ドラッグ起点（`handle_down` の座標）。SDL が MOUSEBUTTONDOWN をカーソル移動より先に
    届けるため DOWN.pos は前回離した位置になる。**補正を消すと1号機で設定画面・アルバム
    画面のスクロールが「少し動いて先頭へ戻る」状態に戻る。** FINGER 系（2号機）には関係しない。
    同じ取り込み分に MOUSEMOTION が無いときは補正できない（DOWN と MOTION が同じ
    `pg.event.get()` に入る前提は未確認）
-   `touch_watcher.py` ↔ `docker-compose.yml` の `--device /dev/input` と
    `group_add`（input GID 996）。**消灯中は SDL が無く pygame のイベントを
    取得できない**ため、これが唯一のタッチ復帰手段になる
-   `display_wakeup_delay` ↔ `display_manager.py` の `is_ready` ↔ `main.py` の
    タイマー再開・スライド送り ↔ 基本設定画面のウィジェット
    （`gui/screens/settings.py` の `_ROWS`。**3点セットは揃っている**）。
    **パネル応答の実測は約 2.0〜2.4 秒**なので、既定値 3.0 秒を下げるときは
    `turn_on()` の戻りが「見えるようになった」ことを意味しない点に注意する
-   `photo_cache.py` の「余白を焼き込まない」方針（`_encode_jpeg` の `thumbnail()`）
    ↔ `slideshow.py` の `_dst_rect()` / `gui/transitions.py` の `_draw_crossfade()` /
    `rect_difference()`（`crossfade` のみが使う）。**余白が無い＝写真ごとにテクスチャの大きさが違う**ため、
    `crossfade` 中に次の写真へ覆われない帯を自前で黒へ落としている。余白を焼き込む方式へ
    変えるならこの処理は不要になり、逆に配置の式（`_dst_rect`）を複製するとフェードの
    塗り位置がずれる。**`gui/transitions.py` の各遷移の描画関数は `_dst_rect()` を
    `slideshow.py` から受け取って使う契約**で、`slide` / `wipe` のオフセットや
    切り出し矩形もこの1か所の等倍配置を起点に計算する。式を複製すると
    遷移の種類ごとに配置がずれる
    **contain は元が表示寸法に収まる小さい写真を拡大する**（`_shrink()`。画面が写真より
    大きい環境で小さく出ないため。画面より大きい写真は従来どおり `thumbnail()` で
    出力不変）。拡大後も片辺は表示寸法ぴったりで、もう片辺は超えない。
    **全取得元で、表示寸法より小さい原本は拡大される**（実機 1024x600 でも小さい原本の
    新規キャッシュは出力が変わる。画面より大きい写真の既存キャッシュは無効にならない）。
-   `gui/transitions.py` の遷移名一覧（`crossfade` / `fade_black` / `slide` / `wipe`。
    `random` はこの4種から抽選する側で新しい遷移名そのものではない）↔
    `gui/screens/settings.py` の `_ROWS` にある Spinner の options ↔
    `config_manager.py` の `transition` の既定値 ↔ `SPECIFICATION.md` 7.3 の一覧表。
    遷移を1つ増やすときは、描画関数の追加だけでなく **`random` の抽選対象にも
    加える**（`transitions.py` 側の抽選リストを直さないと新しい種類が設定から選べても
    `random` では出てこない）。3点セットに `SPECIFICATION.md` も含めた4点で揃える
-   `photo_source.py` の `cache_key()`（`daily_pickup` のときだけ日付を含む）
    ↔ `main.py` の `_check_date_rollover()` ↔ `daily_pickup_manager.py` の
    `get_today_album_ids()`。**デイリーピックアップは日付でローテーションするが、
    スライドショーは写真リストを一巡しても再取得しない。** 実機は
    `restart: unless-stopped` の常時稼働なので、日付の変化を見て取得を起こす側が
    欠けると**再起動するまで初日の選択が表示され続ける**（実機で18時間半それが
    起きているのを実測した）。逆に `daily_pickup_date` を空にして呼ぶと
    「同じ日のまま選び直す」挙動になり、ローテーションのキューを余計に消費する。
    検知は消灯中も回す契約（深夜0時は通常消灯しており、そこで**写真リストの取得**を
    済ませておくと復帰時点で新しいリストがすぐ適用される。**写真本体の
    キャッシュ充填は復帰後**になる。先読みは `set_photos()` 起点で、それを呼ぶ
    `_collect_photo_list()` が消灯中は実行されないため）。
    **過去日付の掃除（`photo_cache.py` の `cleanup_list_cache()` を
    `photo_source.load_list()` から呼ぶ）もこの組に含まれる。** キーの作り方を
    変えると掃除の接頭辞（`daily_pickup_`）が合わなくなって空振りし、
    JSON が日付ごとに溜まり続ける
-   `heif_decode.py` の `DECODE_THREADS`（タイルの並行デコード。**実機の実測で 3 に決定**。
    48MP・1024x600 contain が 1→27〜28秒、2→14〜16秒、3→10〜11秒、4→8〜9秒。4 でなく 3 なのは
    1 コアを描画に残すため。**描画 fps は実機（階層3、画面点灯中）で nice なしだと平均約35.5〈最小 10 台〉、`DECODE_NICE` = 10 で約40.5〈最小 30.2〉**。SPECIFICATION.md 9-12）↔ **メモリのピーク**（スレッドごとに libheif の context と
    デコーダの作業領域を持つため、増分は「タイル1枚×スレッド数」より大きい。階層1で
    1 → 4 スレッドが 41 → 65MB、縮小率 1/4 で 53 → 98MB）↔ **描画 fps**（デコードで
    CPU を使い切ると描画が落ちうる。`PRESENT_YIELD_SEC` の項と同じ GIL・CPU の取り合い。
    実機で fps を測ること）↔ `photo_cache.py` の `_DECODE_LOCK`（プロセス全体で1枚ずつ
    は維持する。並行化は「1枚の中のタイル」だけで、複数枚の同時デコードではない）。
    スレッドごとに context を開くのは同一 context の同時デコードの安全性を確認できて
    いないため（共有に戻さない）。`decode()` は毎回この定数を参照する（ベンチは
    モンキーパッチで差し替える。環境変数の口は作らない） ↔ **`DECODE_NICE`**（10。
    デコードのワーカーだけの nice。**スレッド単位**で `os.setpriority(PRIO_PROCESS,
    get_native_id())` を掛ける〈Linux〉。**非 root では戻せないため、掛けるのは decode() ごとに
    作って捨てる専用ワーカー（`ThreadPoolExecutor` の initializer）だけ。呼び出し元スレッド
    〈先読みワーカー等〉や使い回すスレッドには絶対に掛けない**（プールを使い回す形に
    しないこと。nice が他の処理へ漏れる）。そのため `DECODE_THREADS` が 1 でも grid でなくても、
    `DECODE_NICE > 0` ならワーカー1本に回す。0 なら setpriority を呼ばず従来どおり呼び出し元で
    逐次。thmb 経路は小さいので呼び出し元のまま。失敗は警告1回で続行。**fps への効果は
    rc.3 の実機（階層3）で実測済み: 平均 35.5 -> 40.5、大きな落ち込みが消え、デコード時間は変わらない。10 で確定**）
-   `heif_decode.py` の `decode()` の thmb 採用条件（thmb の寸法が `min_scale` × 原寸を
    縦横とも満たす）↔ `photo_cache.py` の `_encode_heif()` が渡す `need` ↔ 表紙の
    `THUMBNAIL_MAX_SHORT_SIDE`（250px）。表紙（短辺 250px）は多くの HEIC で thmb
    （iPhone で 432x576）で足り、タイルをデコードしない（約 2.8秒 → 0.1秒。階層1）。
    **表紙専用の分岐ではなく写真本体にも同じ判定が掛かる**（1024x600 contain は
    thmb の高さが足りずタイル経路）。`THUMBNAIL_MAX_SHORT_SIDE` を上げると thmb で
    足りなくなり表紙が再びタイル経路（実機 26秒）になる。上限超過時に thmb へ倒す
    経路（`_decode_thumbnail_fallback`）とはログで区別する
-   `photo_cache.py` の `display_size` ↔ 実機の表示解像度 1024x600
    （解像度を変えたらキャッシュ済みの画像はすべて作り直しになる）
-   `settings.json` の `photo_fit` ↔ `config_manager.py` の既定値 ↔
    基本設定画面のウィジェット（`gui/screens/settings.py` の `_ROWS`）↔
    `photo_cache.py` の `_photo_path()` の接尾辞と `_encode_jpeg()` の contain/cover
    分岐 ↔ `main.py` の `_on_setting_changed()`。**接尾辞の付け方を変えるとキャッシュが
    総入れ替えになる。** `contain` を接尾辞なしに保つことでのみ既存キャッシュが生きる。
    全方式へ一律で接尾辞を付けると 676枚が丸ごと再ダウンロードになり、
    2.4GHz Wi-Fi の帯域を浪費しないという方針に反する。
    **`cover` のテクスチャは 1024x600 ちょうど**なので `slideshow.py` の `_dst_rect()` が
    全画面を返し、`gui/transitions.py` の `rect_difference()` が空リストになる
    （crossfade の帯塗りが自動的に無効化される）。**smart では contain と cover が
    混在する**ため、この既存の汎用処理を特殊化してはいけない。
    `main.py` の配線を忘れると、**設定を変えても一巡するまで見た目が変わらない**
-   `docker-compose.yml` の `environment` ↔ `SDL_RENDER_DRIVER=opengles2`
    （消すと画面が真っ暗になる。デバッグ時に環境変数を整理して消さないこと）
-   `docker-compose.yml` の `volumes` ↔ `/run/udev:/run/udev:ro`
    （消すと SDL2 がタッチデバイスを列挙できなくなる）
-   `display_manager.py` の消灯実装 ↔ SDL の Window/Renderer のライフサイクル
    （消灯時に破棄し復帰時に再生成するため、テクスチャの保持と再生成も連動する）
-   `PF_CONFIG_DIR` / `PF_CACHE_DIR` ↔ `docker-compose.yml` の `volumes`
    （`./config:/config` の bind mount、`photo-cache:/cache` の named volume）
    ↔ ロジック層のパス解決（未設定時は `./config` / `./cache` にフォールバックし、
    階層1の Dev Container でも相対パスのまま動く契約。`Dockerfile` は `ENV` で
    `/config` / `/cache` を既定値として焼き込む）
-   `Dockerfile` のステージ順（`base` → `dev` → `runtime`。`runtime` が最後）
    ↔ `docker-compose.yml`（本番）の既定ターゲット（`target` 未指定 = 最終ステージ = `runtime`）
    ↔ `docker-compose.dev.yml` の `target: dev`。
    `runtime` を最後に置く前提を崩すと、`target` を指定していない本番の
    `docker compose build` が別のステージ（VNC 入りの `dev` 等）をビルドしてしまう。
-   `.github/workflows/release.yml` の `target: runtime` / `platforms: linux/arm64`
    ↔ `Dockerfile` のステージ名（`runtime`）↔ `docker-compose.yml` の `image:`
    （`ghcr.io/seizu-dev/raspi-photo-frame`）。イメージ名やステージ名を変えると、
    ワークフロー・`docker-compose.yml`・`tools/verification/album_bench_runner.sh`
    の3か所がずれる（後者は `IMAGE` 環境変数で上書きできるが既定値は揃えてある）。
    **ハイフンを含むタグ（`v1.7.0-rc.1` 等）は pre-release 扱い**で、`latest` を更新せず
    GitHub Release も `--prerelease` で作る（実機の compose が `${PF_IMAGE_TAG:-latest}` を
    参照するため、rc が latest を上書きすると未検証イメージが実機に入る）。
-   `dev` ステージの `SDL_RENDER_DRIVER=opengl`（x86 / llvmpipe 用）↔ `runtime` ステージ /
    `docker-compose.yml` の `SDL_RENDER_DRIVER=opengles2`（VideoCore IV 用）。
    階層1と階層3で値が異なるのが正しい。デバッグ中に一方の値をもう一方へ揃えないこと。
-   `settings.json` の `language` / `time_format` / `date_format` ↔ `config_manager.py` の
    既定値 ↔ 基本設定画面のウィジェット（`gui/screens/settings.py` の `_ROWS`）の
    **3点セットが3組** ↔ `SPECIFICATION.md` 7.4。既定値はそれぞれ現行の表示
    （`%H:%M` / `2024/03/12`）と一字一句同じ結果になるよう選んである。ここを崩すと、
    実機の既存 `settings.json` に自動補完でキーが増えたときに見た目が変わってしまう
-   `src/i18n.py` の `generation()` ↔ 3画面（`menu.py` / `settings.py` / `album.py`）の
    `_recreate_if_needed()`。**片方が欠けると言語を切り替えてもその画面だけ古い言語の
    まま残る。** 3画面とも `(renderer.generation, i18n.generation())` の組で世代を持ち、
    どちらかが変わったら作り直す同じ形に揃えてある。`main.py` の `_on_setting_changed()`
    は `language` の変更を受けて `i18n.set_language()` を呼ぶだけで、3画面への反映は
    この世代比較に任せている（`main.py` 側からは画面を直接触らない）。**オーバーレイは
    この機構に乗っていない**ため、`main.py` が `overlay.invalidate()` を別途呼ぶ
    （写真が変わるまで古い言語のテクスチャが残ってしまうため）
-   `gui/screens/settings.py` の `_ROWS` の表示名は**翻訳キー**（`SettingsScreen._build()`
    の中で `t()` を呼んで解決する）↔ 直接文字列を書くとモジュール読み込み時の言語で
    固定され、言語を切り替えても古いままになる。`menu.py` の3ボタンの文言も同じ理由で
    `_build()` の中で解決している
-   `gui/widgets.py` の `Spinner` の `labels` ↔ `options`。**並びがずれると
    別の値を保存する**（`labels[i]` を `options[i]` の表示名として引くため）。
    `Spinner.value` は `labels` を渡しても内部値のまま変わらない契約で、
    `settings.py` の `_process_changes()` が `widget.value` をそのまま
    `ConfigManager.set()` に渡すため、ここが表示名になると**設定ファイルに
    日本語が書き込まれてしまう**。`_display_text()` は `value` が `options` に
    無い場合（壊れた設定ファイル等）に備えて `str(value)` へフォールバックする
    （`draw()` の中で例外を投げるとメインループごと落ち、`restart: unless-stopped`
    の再起動ループになりうるため）
-   `time_format` / `date_format` の取りうる値（`i18n.TIME_FORMATS` /
    `i18n.DATE_FORMATS`）↔ `i18n.format_time()` / `i18n.format_date()` の分岐 ↔
    `gui/screens/settings.py` の `_ROWS` にある Spinner の options（遷移効果の項と
    同じ4点セット。ここでは `SPECIFICATION.md` を含めた4点目は「取りうる値」を
    `SPECIFICATION.md` 7.4 にも書くことを指す）
-   `gui/screens/album.py` の `_VIRTUAL_ENTRIES` の `name_key`
    （`'album.favorites'` / `'album.daily_pickup'`）↔ `_AlbumCell._ensure_wrapped()`
    が `name_key` を見て `t()` で解決する経路 ↔ `_confirm_selection()` が仮想エントリの
    `album_name` に `''` を保存する契約。**仮想エントリに `albumName` の literal を
    直接持たせない**（モジュール読み込み時に固定され、言語を切り替えても
    `_entries` に入ったまま古い言語の名前が残るため）。`album_name` に `''` を
    保存する契約を保つことで、言語を切り替えても設定ファイルに古い言語の
    文字列が残る事故が起きない（Immich の実アルバム名は `name_key` を持たないので
    この経路の対象外のまま。元データなので翻訳しない）。言語が変わったときは
    `AlbumScreen._recreate_if_needed()` が `_build_header()` の呼び直しと
    `_AlbumCell.invalidate_wrapped()`（折り返し文字列側のキャッシュ破棄。
    テクスチャ側だけを破棄する `release_labels()` とは別物）の両方を行う。
    **SDL の世代の変化だけならテクスチャの破棄で足りるが、言語の変化はそれに加えて
    この2つが要る**（アルバム一覧の再取得は言語が変わっても絶対に行わない）。
    **`gdrive_api.py` の `fetch_albums()` が返す「未分類」仮想アルバム
    （ルート直下に画像が直接あるときだけ先頭へ差し込む）も同じ `name_key`
    契約に乗る**（キー `album.gdrive_root`）。既存の `_VIRTUAL_ENTRIES`
    （`favorites`/`daily_pickup`。固定リスト）とは別物で、`is_virtual` は
    **付けない**（`is_virtual` は「サムネイルを要求しない」という別の意味を持ち、
    未分類アルバムはサムネイルを持つため）。`id` に実在のフォルダIDを使うため
    `_confirm_selection()` の `else` 分岐（`source='album'`）へ自然に落ち、
    `entry.get('albumName') or ''` により `album_name=''` が保存される
    （`albumName` を持たせず `name_key` だけ持たせてあるため）。この経路は
    album.py に変更を加えずに動く
-   Google Drive のサービスアカウント鍵ファイル ↔ `.gitignore` の
    `/config/*.json`（`!/config/settings.sample.json` で例外）↔
    `gdrive_api.py` の `DEFAULT_SA_KEY_FILENAME`（`gdrive-service-account.json`）。
    ファイル名を変えるときは3箇所を揃える
-   写真取得元の抽象化（PR1/PR2。`.claude/plans/abundant-weaving-kernighan.md`）で
    生まれた組。取得元をさらに追加するときは
    以下をすべて確認する。
    -   `PF_PHOTO_PROVIDER` 環境変数 ↔ `photo_provider.py` の `create_provider()` の
        分岐 ↔ `.env.sample` のコメント ↔ README の資格情報節（`GDRIVE_SA_KEY_FILE` /
        `GDRIVE_ROOT_FOLDER_ID` を含む）
    -   `PF_PHOTO_PROVIDER=s3` ↔ `photo_provider.py` の `create_provider()` の `'s3'` 分岐
        （遅延 import）↔ `.env.sample` の S3 節（`S3_ENDPOINT_URL` / `S3_BUCKET` /
        `S3_PREFIX` / `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` / `S3_REGION`）↔
        README 2本の「番外: S3 互換ストレージ」↔ SPECIFICATION.md 7.2。
        `rescan_on_load = False`（Drive と同じ。写真リストは `cache_lifetime_hours` に従う）。
        i18n の `album.s3_root` も `name_key` 契約に乗る（`is_virtual` は付けない）
        40MB 超の原本は `_oversized` に記憶して再取得しない（Drive の `_skipped_originals` と同形）。
        **画素上限で弾かれた原本は一巡ごとに再取得される（既知の制約。判定が `photo_cache` 側で
        取得元から見えないため）**
    -   **`requests` の `params=` を使わない**（`s3_api.py` の `_get()`）。requests は空白を
        `+` で送るが SigV4 の正規化は `%20` のため、空白を含むキー
        （例: `photos/my trip/`）で署名が合わなくなる。URL のパスとクエリは
        `canonical_query()` / `quote()` で署名と同じ符号化で自前に組む。
        **コンソールで作ったフォルダのサイズ0の `<prefix>/` オブジェクトは
        `_list()` で除外する**（除外しないとアルバム直下の「画像」として数えられる）
    -   `src/provider_util.py`（`b64e` / `b64d` / `display_name` / `sha_prefix` /
        `parse_exif_date`）↔ `local_api.py` / `s3_api.py` / `photo_cache.py`。
        **アセット ID の形式はキャッシュのファイル名になる**ため、local と s3 で形式が
        ずれないよう共用し複製しない。`parse_exif_date()` は `info['exif']` のバイト列を
        受ける契約（`getexif()` は PNG で全画素をデコードする）
    -   **`.date` 補助ファイル**（撮影日。`originals=True` の取得元で、一覧に日付が無いもの
        =S3 用）: `photo_cache.py` の `store_photo()`（JPEG を書けたあとに
        `<asset_id>.date` を原子的に書く。日付が無ければ作らない）/ `get_cached_date()`
        （mtime を触らない）↔ **`_scan_and_trim()` 内の孤児掃除 `_sweep_orphan_dates()`**
        （写真が削除されたときだけ、対応する `<id>*.jpg` が1つも無い `.date` を消す。
        `.date` は `*.jpg` の走査に入らず容量計算に影響しない）↔
        `photo_source.cached_date()` ↔ `slideshow.py` の `_request_load()` のワーカーでの
        読み取り（メインスレッドでファイルを読まない）と `_collect_preloaded()` での補完
        （`date` が空のときだけ。リスト JSON は書き換えない）。
        **`originals=False`（Immich）では作らず、出力はバイト単位で不変。**
        片方だけ変えると、日付が出ない・孤児が溜まり続ける・Immich の表示が変わる
    -   `PF_PHOTO_PROVIDER=local` ↔ `local_api.py` の `LOCAL_PHOTO_ROOT`
        （未設定なら `/photos`、無ければ `./photos`）↔ `docker-compose.yml` の
        `${PF_LOCAL_PHOTO_DIR:-./photos}:/photos:ro` の bind mount ↔ `.env.sample` の
        `PF_LOCAL_PHOTO_DIR`（ホスト側パス）。マウント先を変えるなら
        `LOCAL_PHOTO_ROOT` の既定（`/photos`）も揃える
    -   `PhotoProvider.rescan_on_load` ↔ `photo_source.load_list()` ↔
        `_fetch_assets_info()` の戻り値。True の取得元（ローカル）は生きたキャッシュを
        使わず毎回取得する。**走査に成功して空なら空を採用し、キャッシュも空へ更新する**
        （消した写真を失効キャッシュから復活させない）。**I/O エラーだけ
        `ProviderError` → 失効キャッシュへフォールバック。** `_fetch_assets_info()` は
        `None` = 失敗（`ProviderError`）/ `[]` = 成功で空、を区別して返す
        （`rescan_on_load` の取得元だけが区別し、それ以外は従来どおり同じ扱い）。
        全アルバムが失敗したときも `ProviderError` を送出して失敗側に倒す。
        アルバムフォルダの消失は空扱い（失敗ではない）。
        **`LocalFolderAPI.fetch_albums()` はルートを読めないとき `ProviderError` を
        送出する**（Immich / Drive は握って空リストを返すので契約が取得元で異なる。
        `album.py` のワーカーは全例外を握るため動くが、取得元を足すときは注意）。
        Immich / Drive は `rescan_on_load = False`（通信が高価なため）
    -   i18n の `album.local_root` も `name_key` 契約に乗る（`album.gdrive_root` と同じ。
        `local_api.py` の「未分類」は `albumName=''` + `name_key`、`is_virtual` は付けない）
    -   **HEIC/HEIF のタイル単位デコード**（ローカル / S3 のみ。2026-11-23 に導入）:
        `heif_decode.py`（`sniff()` / `open_heif()` / `HeifImage.decode()` / `exif()` /
        `available()`）↔ `photo_cache.py` の `_encode_jpeg()` 冒頭の
        `self.originals and heif_decode.sniff(raw)` 分岐と `_encode_heif()`（`_DECODE_LOCK`
        の内側。縮小は他形式と同じ `_shrink()` を共有し、JPEG 保存は
        `_to_jpeg_bytes()` を `_encode_jpeg()` と共有する）↔ `local_api.py` /
        `s3_api.py` の `HEIF_EXTENSIONS`（`IMAGE_EXTENSIONS` に含め、**`heif_decode.available()`
        が False のときだけスキップ**へ戻す）↔ `local_api.py` の `_read_date()`
        （`heif_decode.read_exif()`。Pillow は HEIC を開けない）↔ **`Dockerfile` base の
        apt の `libheif1` / `libheif-plugin-libde265`**（`--no-install-recommends` ではプラグインが
        入らず、無いと開けてもデコードで失敗する）。片方だけ変えると、一覧に載るのに
        デコードできない・apt を消してもコードが libheif 前提のまま、になる。
        -   **向きは `heif_decode` が `irot` / `imir` を自前で補正する。** libheif の
            `process_image_transformations=1` のタイル座標は iPhone のサンプルで実際の位置と
            一致しなかったため、変換なしの座標＋`ignore_transformations=1` でデコードし、
            縮小後のキャンバスへ Pillow の transpose を掛ける。EXIF の Orientation は
            見ない（HEIF では `irot` / `imir` が正）。`clap` は適用しない
        -   **縮小は整数分の1（`Image.reduce`）で、N はタイルの縦横の最大公約数の約数。**
            任意倍率でタイルごとに縮めるとタイル境界の位相がずれて全体縮小と食い違う
            （階層1の実測、平均 2.3/255）。整数倍なら全体を一括で縮めた結果と画素単位で一致する
        -   **`heif_decoding_options` は必ず `heif_decoding_options_alloc()` で確保し、先頭2バイト
            （`version` / `ignore_transformations`）だけ書き換える。** 構造体は版ごとに成長する。
            ヘッダの根拠は libheif v1.23.6。**`plane_readonly2` 等 1.23 の API を前提**とするため、
            apt の libheif を下げる／ベースイメージ（Debian trixie）を変えるときは
            `heif_decode._SIGNATURES` の関数がすべて存在するか確認する
        -   **上限 `MAX_TILE_PIXELS`（12MP）/ `MAX_TOTAL_PIXELS`（100MP）/ `MAX_CANVAS_PIXELS`
            （16MP）は階層1での仮置き。実機（階層3）で測って決める。** タイル1枚が大きい画像は
            埋め込みサムネイル（thmb）へ倒し、無ければスキップ
        -   **Drive は変更なし**（`thumbnailLink` 経路。原本 HEIC はスキップのまま）。AVIF も
            対象外（dav1d プラグインを入れない。brand が avif / avis なら `sniff()` が False）
    -   **PNG の行単位デコード**（原本モード。2026-12 に導入）: `png_decode.py`
        （`available()` / `decode()`）↔ `photo_cache.py` の `_encode_jpeg()` の
        `png_stream_eligible()` 分岐と `_encode_png_stream()` ↔ **`original_pixel_limit_for()`**
        （経路を踏まえた上限。`original_pixel_limit()` は Immich の fullsize 判定が使うため
        変えない）↔ `local_api.py` の `_read_date()`（同じ関数。式を複製しない）↔
        **`Dockerfile` base の apt の `libspng0`**。必要倍率の式は `required_scale()` を
        `_encode_heif()` と共有する。縮小は整数分の1（`Image.reduce`）で、帯の高さを N 行に
        そろえれば全体 `reduce(N)` と画素単位で一致する。**Orientation は `img.getexif()` を呼ばず
        `Image.Exif().load(info['exif'])` で読む**（PNG は eXIf が無いと全画素をデコードする）。
        インターレース PNG と幅・高さ 30000 超（帯バッファが幅の2乗に比例）は判定で弾き（従来の Pillow 経路・12MP）、縮小後キャンバスが `MAX_CANVAS_PIXELS`（12MP）を超えるもの（cover / smart で縦横比が極端な画像は N=1 で原寸になる）は `decode()` が IHDR 直後にスキップし、
        `png_decode.decode()` も `ValueError` にする。libspng が読めないときは警告1回で
        従来経路へ戻る。**Immich（`originals=False`）の出力はバイト単位で不変。**
        上限 52MP は実機（階層3、v1.8.0-rc.1）の実測で維持（50MP がアプリ本体で VmHWM 72MB。
        SPECIFICATION.md 9-11）。**VmHWM は起動直後のライブラリのファイルページ（libLLVM 約40MB 等）で
        決まり回ごとに大きく揺れる**（rc.2 で 94〜115MB）。デコード中の匿名メモリ（RssAnon + VmSwap）は
        約51MB で一定なので、メモリの比較は RssAnon で行う（9-11）。`MAX_DIMENSION` / `MAX_CANVAS_PIXELS` は階層1の値による仮置きのまま。
        **`png_decode.GIL_YIELD_EVERY_ROWS`（2）↔ 描画 fps ↔ デコード時間**（`PRESENT_YIELD_SEC` の項と
        同じ GIL の取り合い）。行デコードを CDLL で毎行呼ぶと GIL の取り直しのたびに描画ループ（present で
        GIL を握る）に待たされ、アプリ本体で単独の約3倍かかる。残りの行は `PyDLL` で GIL を握ったまま呼ぶ。
        **1 に戻すと遅くなり、増やすと fps が落ちる**（階層3の模擬: 1 → 56〜58秒・49 周、2 → 41〜44秒・41〜43、
        4 → 31〜34秒・37〜39）。アプリ本体では 2 で 50MP が約32〜34秒、fps はほぼ 49.6・最低 41.8。
        **最初と最後の行は必ず GIL を手放す側で呼ぶ**（最終行は IDAT の後ろのチャンクを IEND まで読むため）。
        PNG には nice を掛けていない（GIL を握る区間は nice では譲れない。`DECODE_NICE` を流用しない）
    -   `PhotoProvider.cache_namespace` ↔ `PhotoCache.__init__` の `namespace` 引数
        （`photos/<ns>/` 等へのサブディレクトリ分け）↔ `enforce_limit()` /
        `get_total_size()` が見るルート（`self._photos_root` = 常に
        `cache_dir/photos` 直下。**namespace を持つインスタンスでも全取得元ぶんを
        合算する**契約を崩さない）↔ `cleanup_thumbnails()` / `cleanup_list_cache()`
        は逆に**自分の namespace 直下だけ**（非再帰の `glob`）を見る契約。
        **Immich は `cache_namespace = ''` で既存キャッシュのパスと1バイトも
        変わらない**ことが PR1 の通過条件だった
    -   `PhotoProvider.supports_favorites` ↔ `gui/screens/album.py` の
        `_fetch_albums_worker()`（お気に入りの仮想エントリを出すかどうか）↔
        `_restore_selection()`（固定 index ではなく `_find_entry_index()` で探す。
        お気に入りが無い取得元では仮想エントリの並びが1つ繰り上がるため）↔
        `photo_provider.reconcile_settings()`（`source == 'favorites'` なのに
        非対応の取得元へ切り替わったときに `daily_pickup` へ寄せる保険）
    -   `PhotoProvider.delivers_originals` ↔ `PhotoCache.__init__` の `originals`
        引数 ↔ `_encode_jpeg()` 内の EXIF 補正・画素上限（形式別の `original_pixel_limit()`。
        `local_api.py` の `_read_date()` も撮影日の読み取り抑止に同じ関数を使う対の組で、
        式を複製しない）。
        **True の取得元（Drive）にしか掛けない。Immich 経路（False）には
        `exif_transpose` を一切掛けない**（Immich の preview は既に正しい向きで
        返るため、二重回転の恐れがある）。`main.py` / `warm_cache.py` は
        `provider.delivers_originals` を `PhotoCache(..., originals=...)` へ
        そのまま渡す配線を持つ
    -   **WebP の直接デコード**（`photo_cache.py` の `_decode_webp_direct()` /
        `_WEBP_DIRECT_AVAILABLE`）↔ `original_pixel_limit()` の WebP 上限切替 ↔
        `_encode_jpeg()` の上限判定 ↔ `requirements.txt` の `Pillow==10.4.0` 固定。
        原本モード（`originals=True`）の静止画 WebP だけ、Pillow 非公開 API
        `PIL._webp.WebPDecode` + `Image.frombuffer` で読み、標準経路（静止画でも
        WebPAnimDecoder 経由で約15MB/MP）の多重コピーを避ける。
        -   **上限**: 直接経路の静止画は 8MP。アニメーション WebP と、`WebPDecode` が
            使えない場合（読み込み時の判定、または実行時に API 異常を検知して
            モジュールフラグ `_WEBP_DIRECT_AVAILABLE` が False になった場合）は
            通常経路となり 4MP
        -   **失敗の扱い**: `WebPDecode` が None（破損）・MemoryError はその1枚をスキップ
            （フォールバックしない）。API 異常（属性なし・戻り値の形の不一致）だけ
            警告1回＋通常経路へ戻り、以後は直接経路を使わない
        -   **順序**: 直接経路は「縮小 → 回転」（原寸の transpose コピーを避けるため）。
            Orientation 5〜8 の WebP は従来と画素が完全一致しない（寸法は一致）。
            向き補正は EXIF を持たないため自前の対応表（`exif_transpose` と同一）。
            元画像（`Image.open`）は形式・上限・向きを確定したら閉じてからデコードする
        -   Immich（`originals=False`）・JPEG・PNG・回転なし WebP の出力は変えない
        **Pillow を上げるときは `PIL._webp.WebPDecode` の存続と戻り値の形
        （pixels, width, height, mode, icc, exif）を確認すること。**
        消えていてもフォールバックで動くが、WebP の上限が黙って 4MP に下がる
    -   `originals` ↔ `_encode_jpeg()` の JPEG 保存設定（`JPEG_QUALITY` /
        `ORIGINALS_JPEG_QUALITY` + `ORIGINALS_JPEG_SUBSAMPLING`）。**表紙経路
        （`store_thumbnail()`、`max_size=None`）でも `originals=True` の JPEG にだけ
        `draft('RGB', (250, 250))` を掛ける**（全画素デコードを避けるため。正方形で
        要求するのは Orientation 5〜8 の縦横入れ替えで軸を取り違えないため）。
        **`originals=False`（Immich）の出力はバイト単位で不変**という契約を崩さない。**写真本体
        （`max_size` 指定あり）だけ原本モードで quality=95・4:4:4 へ上げる**
        （4:2:0 の色差間引きがイラストの線まわりに色にじみを出すため。
        SPECIFICATION.md 9-11 に PSNR の実測値）。**Immich 側（`originals=False`）
        の保存設定は変えない**（save() の引数を増やすと既存キャッシュとバイト単位で
        変わりうるため）。**アルバム表紙（`store_thumbnail()`、`max_size=None`）は
        `originals=True` でも従来の設定のまま**（表紙は元々小さく、色にじみの実害が
        小さいため対象外にした）。Immich 側の quality を変えるときは、既存キャッシュ
        （接尾辞なしのファイル名を共有）との見た目の混在と容量の増加に注意すること
    -   Drive の `thumbnailLink` の要求寸法（`=wW-hH`）↔ `PhotoCache.display_size`
        （`gdrive_api.py` の `set_display_size()` で伝える。provider は
        `PhotoCache` より前に生成されるため、実際の表示解像度が分かるのは
        `main.py`/`warm_cache.py` が `PhotoCache` を作った後になる）↔
        `photo_cache.py` の `resolve_fit()`（Drive 側も同じ関数を再利用し、
        別の判定式を複製しない）。**`imageMediaMetadata.width/height` は
        回転前の値、`rotation` は 90° 単位の回数**（PoC 実測）なので、
        `gdrive_api.py` はこの2つを組み合わせて「見た目の向き」を求めてから
        `resolve_fit()` に渡す契約になっている。**実際に要求する寸法は表示に
        必要な寸法（`_target_thumbnail_size()`）の `THUMBNAIL_OVERSAMPLE`（2）倍**
        （階層1の実測で Drive 側の縮小アルゴリズムの画質が低いと分かったため。
        SPECIFICATION.md 9-11 に実測値）。**「小さすぎるか」の判定
        （`_looks_large_enough()`）は、この2倍した要求寸法ではなく target（2倍
        する前）を基準にする**（Drive は元画像より大きくは拡大しないため、
        要求寸法を基準にすると通常の写真で常に小さすぎる判定になってしまう）
    -   Immich の `set_display_size()`（`immich_api.py`）↔ `main.py` /
        `warm_cache.py` の `getattr(provider, 'set_display_size')` の配線（Drive と共用。
        `PhotoProvider` Protocol には足さない任意メソッド）↔ `resolve_fit()` の再利用。
        `fetch_photo()` は preview の寸法（ヘッダのみ）から拡大が必要なときだけ
        `size=fullsize` を取り直す（contain: `min(W/w,H/h) > 1`、cover: `max(...) > 1`）。
        **原本が表示寸法より小さい場合を除き、preview の方が大きい実機 1024x600 では
        fullsize へアクセスしない**（小さい原本は実機でも fullsize を1回取りに行く）。
        未設定なら preview のみ（従来どおり）。**採用しない条件**: 画素数が preview 以下
        （JXL 原本は同一）・取得失敗・EXIF Orientation が 1 と未設定以外（fullsize は原本で未補正）・
        向き（横/縦/正方形）が preview と不一致・`original_pixel_limit()` 超過
        （式は再利用し複製しない）
    -   **Drive は HEIC/HEIF の原本をデコードしない。** `gdrive_api.py` の
        `ORIGINAL_MIME_ALLOWED`（JPEG/PNG/WebP のみ）↔ `_skipped_originals`
        （一度スキップしたら `files.get` すら呼ばず即座に諦める）。
        48MP の HEIC を Pillow で全体デコードするとピーク約602MB（PoC 実測）になり、
        実機の RAM 416MB では成り立たないため。ローカル / S3 はタイル単位デコード
        （上の `heif_decode` の項）で対応したが、Drive は縮小済みの `thumbnailLink` が
        使えるので従来どおり変えていない
    -   **署名付き URL（thumbnailLink・原本のダウンロード URL）とアクセストークンを
        ログに出さない。** `gdrive_api.py` の `_redact()`（ホスト名だけを残す）を
        必ず経由する
    -   `PhotoCache.store_thumbnail()` の短辺 `THUMBNAIL_MAX_SHORT_SIDE`（250px）
        への縮小（拡大はしない）↔ `gui/screens/album.py` の `_AlbumCell` が
        描くサムネイル領域（232x232 の正方形セルへ中央クロップして表示するため、
        250px を下回ることは想定していない）。**Immich のサムネイル
        （333x250 / 444x250）は短辺がちょうど 250px なのでこの処理で縮小されない**
        （寸法が変わらないことが PR1 の通過条件だった）
    -   `_DECODE_LOCK`（`photo_cache.py` のモジュールレベルのロック）↔
        Pillow でデコードする全箇所（`_encode_jpeg()` 経由の写真本体・サムネイルの
        両方）。プロセス全体で1本にしてあるのは、原本を扱う取得元（PR2）の
        同時デコードでピークメモリが跳ね上がるのを防ぐため。
        **`threading.RLock`**（`Lock` に戻さないこと）: `WebPDecode` が使えないと
        分かったとき、同じスレッドが `_encode_jpeg()` を通常経路でやり直す（再入する）ため
    -   `active_provider`（`config_manager.py` の既定値 `""`。画面のウィジェットは
        持たない実行時状態） ↔ `photo_provider.reconcile_settings()`（前回と取得元が
        変わったときだけ `album_id` 等を初期化する）。**`""` → `'immich'` の遷移では
        何も初期化しない**（既存の実機の `settings.json` がアップデートのたびに
        消えるのを防ぐため）
    -   `immich_api.py` の `FILTER_SEARCH_MIN_VERSION`（3.2）/ `_use_filter_search()` ↔
        新方式（`_search_album_assets()` / `_search_cursor()`）と旧方式（`_legacy_album_assets()` /
        `_legacy_favorite_assets()`）の2経路 ↔ `tools/verification/album_grid_bench.py` の
        `SyntheticAlbumAPI`。**Immich 3.x 以降は `GET /api/albums/{id}` が `assets` を返さない**ため、
        3.2 以上は検索 API の filter / cursor 方式、未満は従来方式に分岐する（版は
        `GET /api/server/version` を1回だけ問い合わせて記憶。取得の入口は
        `_fetch_album_assets_raw()` / `_fetch_favorite_assets_info()` で、分岐はこの関数だけが
        判断する）。**旧方式の出力（並び・`album_name`・撮影日）は変えない契約**で、新方式は
        それと同じ形の asset info を返す。旧方式を消すときは `_use_filter_search()` と
        `_legacy_*` を消して入口を新方式に固定するだけでよい（呼び出し側は変わらない）。
        `SyntheticAlbumAPI` を変えるときは両経路で動くか確認する。
        **新方式の2か所の filter（`_search_album_assets()` と `_fetch_favorite_assets_info()`）には
        `trashedAt: {eq: null}` が対で必要**（指定しないとゴミ箱の写真も返る。片方を消すと
        その経路でゴミ箱の写真が出る）。
        **`_legacy_album_assets()` が応答に `assets` キーが無いのを見たら `_filter_search` を
        `None` へ戻す**（稼働中に Immich が 2.x → 3.x へ上がっても再起動なしで新方式へ移るため）。
        この戻しを消すと、記憶した旧方式の判定が残って再起動まで0件が続く
    -   `src/immich_api.py` の `fetch_assets_info()` / `_fetch_daily_pickup_assets_info()`
        等の**旧経路は後方互換のためそのまま残してあり、`PhotoSource` はもう
        呼ばない**（`tools/verification/album_grid_bench.py` の
        `SyntheticAlbumAPI(ImmichAPI)` が `fetch_albums()` / `download_asset()` を
        直接使い続けるため）。ImmichAPI の既存メソッドを消したり改名したりしないこと
