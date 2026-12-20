"""
PNG の行単位デコード（libspng を ctypes で直接叩く）

**なぜ自前か。** Pillow の PNG は全画素をメモリへ展開してからでないと縮小できない
（階層1の実測: 50MP の RGB PNG で maxrss 約400MB）。原本モード（ローカル / S3）で
巨大な PNG を扱うため、libspng の漸進デコード（`SPNG_DECODE_PROGRESSIVE`）で
数行ずつ読み、**帯ごとに `Image.reduce` で整数分の1へ縮めて**縮小後のキャンバスへ貼る。
常駐は「帯（幅 x N 行 x 3）＋縮小後のキャンバス」だけで済む（階層1の実測: 50MP で
maxrss 約20MB、時間は Pillow 全体デコードと同等）。実機（階層3、v1.8.0-rc.1）では 50MP をアプリ本体で約40〜51秒・
VmHWM 72MB、デコード中も描画 fps 49.6 を維持した（SPECIFICATION.md 9-11）。

**依存は apt の `libspng0`（`libspng.so.0`）だけ。** Python 側の追加依存は無い。
ロードは最初に PNG を扱うときまで遅延する（`heif_decode.py` と同じ流儀）。

**縮小率 N は整数分の1。** 帯の高さを N 行にそろえれば、帯ごとの `reduce((N, N))` は
全体を一括で `reduce(N)` した結果と画素単位で一致する（階層1で確認）。端数の最終帯は
`reduce((N, n))`（n = 残り行数）にする。縮小後の寸法は切り上げなので、
`min_scale` x 原寸 以上になることが保証される。

**出力は `SPNG_FMT_RGB8`。** アルファは捨てる（旧経路 `convert('RGB')` と同じ。
gamma / tRNS の変換は付けない）。RGBA / L / P / LA の出力は Pillow の
`convert('RGB').reduce()` と画素単位で一致する（階層1）。16bit グレーは Pillow の旧経路が
255 で飽和して白くなる不具合があり、こちらの方が正しい（差が出るのは改善）。

**インターレース PNG は扱わない**（Adam7 は行が画像の順に出てこないため帯に畳めない）。
呼び出し側（`photo_cache.original_pixel_limit_for`）が事前に弾く契約で、ここでも
検知したら `ValueError` で明示的に失敗させる（黙って壊れた画を出さない）。

構造体・定数の根拠は libspng 0.7.4 の `spng.h`。
"""

import ctypes as C
import logging
import os
import threading
from pathlib import Path
from typing import Any

from PIL import Image

logger = logging.getLogger(__name__)

# spng.h の列挙値
_SPNG_FMT_RGB8 = 4
_SPNG_DECODE_PROGRESSIVE = 256
_SPNG_EOI = 75

# 異常ファイルでメモリを食わないための上限。補助チャンク（iCCP / eXIf / テキスト等）は
# 1個 16MB・合計 64MB まで。
#
# 幅・高さの上限。帯バッファは幅 x N 行（N ≒ 幅/1024）で、帯の実メモリは約 幅 x N x 7 バイト
# （bytearray の RGB ＋ frombuffer の 4B/px コピー）と幅の2乗に比例する（階層1の実測:
# 100000x520 の contain で +67MB、表紙で +146MB）。30000 なら最悪でも約 6MB に収まる。
# 超える画像は呼び出し側（`photo_cache.png_stream_eligible`）が行単位経路から外し、
# 従来の Pillow 経路（12MP 上限）へ回す。**階層1の値による仮置き。実機は未測定。**
MAX_DIMENSION = 30_000
# 縮小後キャンバスの画素数の上限。cover / smart で縦横比が極端な画像は必要倍率が
# 縮小前提の最大比になり N=1（縮小なし）となって、キャンバスが原寸になる
# （階層1の実測: 60000x866 cover で maxrss 244MB）。従来の Pillow 経路の PNG 上限（12MP）と
# 同じ水準のピークに抑える（heif_decode の MAX_CANVAS_PIXELS と同じ考え方）。
# **階層1の値による仮置き。実機は未測定。**
MAX_CANVAS_PIXELS = 12_000_000
_MAX_DIMENSION = MAX_DIMENSION
# 行デコードで GIL を手放す間隔（行数）。**1 に戻さないこと。**
# ctypes の CDLL 呼び出しは毎回 GIL を手放して取り直す。描画ループは present（垂直同期待ち）の
# 間も GIL を握っているため、毎行手放すと取り直すたびに待たされ、アプリ本体では使い捨て
# コンテナの約3倍かかっていた（階層3、50MP contain: 単独 12〜16秒 / 描画の模擬と並走 56〜58秒）。
# 残りの行は PyDLL（GIL を手放さない）で呼び、GIL は CPython の切り替え間隔ごとに描画へ譲る。
# **最初と最後の行は必ず手放す側で呼ぶ。** 最終行の呼び出しは IDAT の後ろのチャンクを IEND まで
# 読む（上限 16MB / 64MB）ので、GIL を握ったままだとその間すべてのスレッドが止まる。
# PNG は nice ではなくこの間隔で描画との釣り合いを取っている（GIL を握る区間は nice では譲れない。
# heif_decode の DECODE_NICE を流用しないこと）。
# 階層3の模擬（C の中で GIL を握る 16ms + 4ms の描画ループ）での実測:
#   1 行ごと 56〜58秒・描画 49 周/秒 / 2 行ごと 41〜44秒・41〜43 / 4 行ごと 31〜34秒・37〜39 /
#   手放さない 30〜33秒・32〜34。
# 2 にしたのは描画の落ち込みを HEIC のデコード中（nice あり・平均約 40.5 fps。SPECIFICATION.md
# 9-12）と同じ水準に収めるため（模擬からの選択）。アプリ本体（階層3）では 50MP が約 32〜34秒、
# デコード中の fps は 5 秒平均でほぼ 49.6・最低 41.8 と、模擬より落ち込みは小さかった（9-11）
GIL_YIELD_EVERY_ROWS = 2
_CHUNK_SIZE_LIMIT = 16 * 1024 * 1024
_CHUNK_CACHE_LIMIT = 64 * 1024 * 1024


class _Ihdr(C.Structure):
    """ struct spng_ihdr """
    _fields_ = [('width', C.c_uint32), ('height', C.c_uint32),
                ('bit_depth', C.c_uint8), ('color_type', C.c_uint8),
                ('compression_method', C.c_uint8), ('filter_method', C.c_uint8),
                ('interlace_method', C.c_uint8)]


_lib: Any = None
_libc: Any = None
_lib_lock = threading.Lock()
_lib_state = 'unloaded'  # 'unloaded' / 'ok' / 'unavailable'

_VP = C.c_void_p
# (関数名, 戻り値, 引数)。1つでも欠けたら「使えない」と見なす
_SIGNATURES: list[tuple[str, Any, list[Any]]] = [
    ('spng_ctx_new', _VP, [C.c_int]),
    ('spng_ctx_free', None, [_VP]),
    ('spng_set_png_file', C.c_int, [_VP, _VP]),
    ('spng_set_png_buffer', C.c_int, [_VP, _VP, C.c_size_t]),
    ('spng_set_image_limits', C.c_int, [_VP, C.c_uint32, C.c_uint32]),
    ('spng_set_chunk_limits', C.c_int, [_VP, C.c_size_t, C.c_size_t]),
    ('spng_get_ihdr', C.c_int, [_VP, C.POINTER(_Ihdr)]),
    ('spng_decode_image', C.c_int, [_VP, _VP, C.c_size_t, C.c_int, C.c_int]),
    ('spng_decode_row', C.c_int, [_VP, _VP, C.c_size_t]),
    ('spng_strerror', C.c_char_p, [C.c_int]),
]


def _load() -> Any:
    """
    libspng を1回だけロードして返す。使えなければ None（警告は1回だけ）。
    使えないときは PNG を従来の Pillow 経路（12MP 上限）へ倒す。
    """
    global _lib, _libc, _lib_state
    if _lib_state != 'unloaded':
        return _lib
    with _lib_lock:
        if _lib_state != 'unloaded':
            return _lib
        try:
            lib = C.CDLL('libspng.so.0')
            for name, restype, argtypes in _SIGNATURES:
                fn = getattr(lib, name)  # 無ければ AttributeError
                fn.restype = restype
                fn.argtypes = argtypes
            # GIL を手放さない呼び出し口（GIL_YIELD_EVERY_ROWS の説明を参照）
            row_hold = C.PyDLL('libspng.so.0').spng_decode_row
            row_hold.restype = C.c_int
            row_hold.argtypes = [_VP, _VP, C.c_size_t]
            lib.spng_decode_row_hold_gil = row_hold
            libc = C.CDLL(None)
            libc.fopen.restype = _VP
            libc.fopen.argtypes = [C.c_char_p, C.c_char_p]
            libc.fclose.restype = C.c_int
            libc.fclose.argtypes = [_VP]
        except (OSError, AttributeError) as e:
            logger.warning('libspng を使えないため巨大 PNG の行単位デコードを無効にします: %s', e)
            _lib, _lib_state = None, 'unavailable'
        else:
            _lib, _libc, _lib_state = lib, libc, 'ok'
            logger.info('libspng を読み込みました（PNG の行単位デコードが有効）')
        return _lib


def available() -> bool:
    """ libspng が使えるか（初回呼び出しでロードする） """
    return _load() is not None


def _strerror(lib: Any, code: int) -> str:
    msg = lib.spng_strerror(code)
    return msg.decode('ascii', 'replace') if msg else str(code)


def decode(source: 'bytes | Path', min_scale: float) -> Image.Image | None:
    """
    PNG を行単位でデコードし、整数分の1へ縮めた RGB 画像を返す（回転前の軸のまま）。

    縮小率 N は `max(1, int(1 / min(min_scale, 1.0)))`。縮小後の寸法は切り上げなので
    `min_scale` x 原寸 以上になる（縮小後に表示寸法を割らない）。
    デコードできない（壊れている・途中で切れている・libspng が無い）ときは None
    （その1枚をスキップする。理由は warning に出す）。
    縮小後キャンバスが `MAX_CANVAS_PIXELS` を超えるときも None。
    インターレース PNG は `ValueError`。ファイルを開けないときは `OSError`。
    """
    lib = _load()
    if lib is None:
        return None
    want = max(1, int(1.0 / max(min(min_scale, 1.0), 1e-6) + 1e-9))

    ctx = lib.spng_ctx_new(0)
    if not ctx:
        raise MemoryError('spng_ctx_new が失敗しました')
    fp = None
    # bytes への参照を decode 中は保持する（libspng はコピーせずこのバッファを読む）
    keep = None
    try:
        if isinstance(source, Path):
            fp = _libc.fopen(os.fsencode(source), b'rb')
            if not fp:
                raise OSError(f'PNG を開けませんでした: {source.name}')
            err = lib.spng_set_png_file(ctx, fp)
        else:
            keep = source
            err = lib.spng_set_png_buffer(ctx, C.cast(C.c_char_p(keep), _VP), len(keep))
        if err == 0:
            err = lib.spng_set_image_limits(ctx, _MAX_DIMENSION, _MAX_DIMENSION)
        if err == 0:
            err = lib.spng_set_chunk_limits(ctx, _CHUNK_SIZE_LIMIT, _CHUNK_CACHE_LIMIT)
        ihdr = _Ihdr()
        if err == 0:
            err = lib.spng_get_ihdr(ctx, C.byref(ihdr))
        if err != 0:
            logger.warning('PNG を読めませんでした: %s', _strerror(lib, err))
            return None
        if ihdr.interlace_method != 0:
            raise ValueError('インターレース PNG は行単位デコードできません')
        width, height = ihdr.width, ihdr.height

        # 縮小後キャンバスの予算。デコード開始前（IHDR 直後）に判定する
        canvas_px = -(-width // want) * -(-height // want)
        if canvas_px > MAX_CANVAS_PIXELS:
            logger.warning('PNG の縮小後キャンバスが大きすぎるためスキップします'
                           '（%dx%d, 縮小 1/%d, %d 画素 > 上限 %d）',
                           width, height, want, canvas_px, MAX_CANVAS_PIXELS)
            return None

        err = lib.spng_decode_image(ctx, None, 0, _SPNG_FMT_RGB8, _SPNG_DECODE_PROGRESSIVE)
        if err != 0:
            logger.warning('PNG のデコードを開始できませんでした: %s', _strerror(lib, err))
            return None

        # 帯バッファは幅 x N 行 x 3 を使い回す（ピークの主因はこれと縮小後のキャンバスだけ）
        n_rows = min(want, height)
        rowlen = width * 3
        buf = bytearray(rowlen * n_rows)
        cbuf = (C.c_char * len(buf)).from_buffer(buf)
        view = memoryview(buf)
        out = Image.new('RGB', (-(-width // want), -(-height // want)))
        try:
            y = 0
            out_y = 0
            while y < height:
                n = min(want, height - y)
                for i in range(n):
                    row_no = y + i
                    row_fn = (lib.spng_decode_row
                              if (row_no % GIL_YIELD_EVERY_ROWS == 0 or row_no == height - 1)
                              else lib.spng_decode_row_hold_gil)
                    code = row_fn(ctx, C.byref(cbuf, i * rowlen), rowlen)
                    # 最終行は SPNG_EOI を返す。それ以前の EOI は画像が足りない（異常）
                    if code != 0 and not (code == _SPNG_EOI and y + i == height - 1):
                        logger.warning('PNG の行デコードに失敗しました（%d/%d 行）: %s',
                                       y + i, height, _strerror(lib, code))
                        out.close()
                        return None
                strip = Image.frombuffer('RGB', (width, n), view[:rowlen * n],
                                         'raw', 'RGB', 0, 1)
                if want > 1 or n > 1:
                    small = strip.reduce((want, n))
                    strip.close()
                    strip = small
                out.paste(strip, (0, out_y))
                strip.close()
                y += n
                out_y += 1
        finally:
            # from_buffer の参照が残っていると bytearray を解放できない
            del view, cbuf
        return out
    finally:
        lib.spng_ctx_free(ctx)
        if fp:
            _libc.fclose(fp)
