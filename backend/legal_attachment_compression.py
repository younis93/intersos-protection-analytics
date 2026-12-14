from __future__ import annotations

import mmap
import multiprocessing
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import warnings
import zlib
from pathlib import Path
from threading import BoundedSemaphore

from .legal_download_import import ARCHIVE_EXTENSIONS


PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
MAX_PNG_DATA = 128 * 1024 * 1024
MAX_SECONDS = 30
MAX_OPTIMIZATION_WORKERS = 20
OPTIMIZATION_SLOT = BoundedSemaphore(MAX_OPTIMIZATION_WORKERS)
QUALITY_PRESETS = {
    'balanced': (1800, 72),
    'smaller': (1280, 55),
    'smaller_retry': (960, 46),
    'extra_small': (960, 42),
    'maximum': (640, 28),
}
PNG_PALETTE_SIZES = {'smaller': 128, 'smaller_retry': 64, 'extra_small': 64, 'maximum': 32}
CONVERSION_EXTENSIONS = {'webp': '.webp', 'jpeg': '.jpg', 'png': '.png'}
IMAGE_INPUTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.tif', '.tiff', '.bmp', '.heic', '.heif', '.avif'}
LOCAL_RASTER_ENCODERS = {'.webp': 'webp', '.avif': 'avif', '.heic': 'heif', '.heif': 'heif'}


def converted_extension(kind, target):
    target_extension = CONVERSION_EXTENSIONS.get(target)
    original = '.jpg' if kind == '.jpeg' else kind
    return target_extension if kind in IMAGE_INPUTS and target_extension != original else None


def jpegtran_path():
    if sys.platform != 'win32':
        return shutil.which('jpegtran')
    if getattr(sys, 'frozen', False):
        path = Path(sys._MEIPASS) / 'attachment-codecs' / 'jpegtran.exe'
        return str(path) if path.is_file() else None
    staged = Path(__file__).resolve().parents[1] / 'packaging-temp' / 'attachment-codecs' / 'bundle' / 'jpegtran.exe'
    return str(staged) if staged.is_file() else shutil.which('jpegtran')


def png_chunk(kind, payload):
    return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload))


def optimize_png(source, output):
    raw = source.read_bytes()
    if not raw.startswith(PNG_MAGIC):
        raise ValueError('Invalid PNG header')
    cursor = len(PNG_MAGIC)
    before, image_data, after = [], [], []
    while cursor + 12 <= len(raw):
        length, kind = struct.unpack_from('>I4s', raw, cursor)
        end = cursor + 12 + length
        if end > len(raw) or struct.unpack_from('>I', raw, end - 4)[0] != zlib.crc32(memoryview(raw)[cursor + 4:end - 4]):
            raise ValueError('Invalid PNG chunk')
        if kind == b'acTL':
            return 'Animated PNG saved as received.'
        if kind == b'IDAT':
            if after:
                raise ValueError('PNG image data is not contiguous')
            image_data.append(memoryview(raw)[cursor + 8:end - 4])
        else:
            (after if image_data else before).append(memoryview(raw)[cursor:end])
        cursor = end
        if kind == b'IEND':
            break
    if not image_data or cursor != len(raw) or kind != b'IEND':
        raise ValueError('Incomplete PNG')
    inflater = zlib.decompressobj()
    pixels = inflater.decompress(b''.join(image_data), MAX_PNG_DATA + 1)
    if len(pixels) > MAX_PNG_DATA or not inflater.eof or inflater.unused_data:
        return 'PNG image data could not be optimized within the processing limit.'
    compressed = zlib.compress(pixels, level=9)
    with output.open('xb') as handle:
        handle.write(PNG_MAGIC)
        handle.writelines(before)
        handle.write(png_chunk(b'IDAT', compressed))
        handle.writelines(after)
    return ''


def optimize_raster(kind, source, output, mode):
    from PIL import Image, PngImagePlugin

    limit, quality = QUALITY_PRESETS[mode]
    with Image.open(source) as original:
        if getattr(original, 'is_animated', False):
            return 'Animated image saved as received.'
        if kind == '.png' and original.mode not in ('1', 'L', 'LA', 'P', 'RGB', 'RGBA'):
            return optimize_png(source, output)
        metadata = {key: original.info[key] for key in ('icc_profile', 'exif', 'dpi') if key in original.info}
        if kind == '.png':
            if original.mode == 'P' or 'transparency' in original.info:
                image = original.convert('RGBA' if 'transparency' in original.info else 'RGB')
            else:
                image = original.copy()
            text = PngImagePlugin.PngInfo()
            for key, value in original.text.items():
                text.add_text(key, value)
            image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
            if mode in PNG_PALETTE_SIZES and image.mode == 'RGB' and 'icc_profile' not in metadata:
                image = image.quantize(colors=PNG_PALETTE_SIZES[mode])
            with output.open('xb') as handle:
                image.save(handle, 'PNG', optimize=True, pnginfo=text, **metadata)
        else:
            image = original.copy()
            image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
            if 'comment' in original.info:
                metadata['comment'] = original.info['comment']
            with output.open('xb') as handle:
                image.save(handle, 'JPEG', quality=quality, optimize=True, **metadata)
    with Image.open(output) as result:
        result.verify()
    return ''


def convert_raster(kind, source, output, mode, target):
    from PIL import Image, PngImagePlugin

    if kind in ('.heic', '.heif'):
        from pillow_heif import register_heif_opener
        register_heif_opener(thumbnails=False, depth_images=False, aux_images=False)
    with Image.open(source) as original:
        if getattr(original, 'n_frames', 1) != 1:
            return 'Animated or multi-frame image saved as received.'
        if original.mode not in ('1', 'L', 'LA', 'P', 'RGB', 'RGBA', 'CMYK') and target != 'png':
            return 'Image color depth is unsupported for the selected format.'
        metadata = {key: original.info[key] for key in ('icc_profile', 'exif') if original.info.get(key)}
        alpha = 'A' in original.getbands() or 'transparency' in original.info
        if original.mode == 'CMYK' and target != 'jpeg':
            return 'CMYK image saved in its original color format.'
        image = original.copy()
        if target == 'jpeg' and alpha:
            layer = image.convert('RGBA')
            image = Image.new('RGB', layer.size, 'white')
            image.paste(layer, mask=layer.getchannel('A'))
        elif target == 'webp' and alpha:
            image = image.convert('RGBA')
        elif target in ('webp', 'jpeg') and original.mode not in ('RGB', 'CMYK', 'L'):
            image = image.convert('RGBA' if alpha else 'RGB')
        if image.mode != original.mode and original.mode in ('1', 'L', 'LA', 'CMYK'):
            metadata.pop('icc_profile', None)
        if mode != 'lossless':
            limit, quality = QUALITY_PRESETS[mode]
            image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        else:
            quality = 95
        if target == 'webp':
            metadata.update(quality=quality, lossless=mode == 'lossless', exact=True)
            if original.info.get('xmp'):
                metadata['xmp'] = original.info['xmp']
        elif target == 'jpeg':
            metadata.update(quality=quality, optimize=True)
        elif target in ('heif', 'avif'):
            metadata['quality'] = -1 if target == 'heif' and mode == 'lossless' else quality
        else:
            metadata['optimize'] = True
            if 'transparency' in original.info and image.mode == original.mode:
                metadata['transparency'] = original.info['transparency']
            if mode in PNG_PALETTE_SIZES and image.mode == 'RGB' and not {'icc_profile', 'transparency'} & metadata.keys():
                image = image.quantize(colors=PNG_PALETTE_SIZES[mode])
            if isinstance(original, PngImagePlugin.PngImageFile):
                info = PngImagePlugin.PngInfo()
                for key, value in original.text.items():
                    info.add_text(key, value)
                metadata['pnginfo'] = info
        if target in ('jpeg', 'png') and 'dpi' in original.info:
            metadata['dpi'] = original.info['dpi']
        with output.open('xb') as handle:
            image.save(handle, target.upper(), **metadata)
    with Image.open(output) as result:
        if result.format != target.upper():
            raise ValueError('Unexpected converted file format')
        result.verify()
    return ''


def optimize_pdf_images(writer, mode):
    from PIL import Image

    limit, quality = QUALITY_PRESETS[mode]
    visited = set()
    for page in writer.pages:
        for key in page.images.keys():
            try:
                image = page.images[key]
                ref = image.indirect_reference
                if ref is None or ref.idnum in visited:
                    continue
                visited.add(ref.idnum)
                obj = ref.get_object()
                if (obj.get('/ColorSpace') not in ('/DeviceRGB', '/DeviceGray')
                        or obj.get('/BitsPerComponent') != 8 or any(field in obj for field in ('/SMask', '/Mask', '/ImageMask', '/Decode'))
                        or image.image is None or image.image.mode not in ('RGB', 'L')):
                    continue
                candidate = image.image.copy()
                candidate.thumbnail((limit, limit), Image.Resampling.LANCZOS)
                image.replace(candidate, quality=quality, optimize=True)
            except (Image.DecompressionBombError, Image.DecompressionBombWarning, OSError, ValueError, NotImplementedError):
                continue


def optimize_pdf(source, output, mode='lossless'):
    from pypdf import PdfReader, PdfWriter

    def page_structure(page):
        boxes = tuple(tuple(page[key]) for key in ('/MediaBox', '/CropBox') if key in page)
        return boxes, page.rotation, len(page['/Annots']) if '/Annots' in page else 0

    with source.open('rb') as handle:
        reader = PdfReader(handle, strict=True)
        if reader.is_encrypted:
            return 'Encrypted PDFs cannot be compressed.'
        catalog = reader.root_object
        if '/AcroForm' in catalog or '/Perms' in catalog:
            return 'PDFs with forms or signatures cannot be compressed.'
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as raw:
            if re.search(rb'/ByteRange\s*\[', raw):
                return 'Digitally signed PDFs cannot be compressed.'
        if not reader.pages:
            return 'The PDF has no pages.'
        original_structure = [page_structure(page) for page in reader.pages]
        writer = PdfWriter(clone_from=reader)
        if mode != 'lossless':
            optimize_pdf_images(writer, mode)
        for page in writer.pages:
            if '/Contents' in page:
                page.compress_content_streams()
        writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=False)
        with output.open('xb') as result:
            writer.write(result)
        with output.open('rb') as result:
            rewritten = PdfReader(result, strict=True)
            if (original_structure != [page_structure(page) for page in rewritten.pages]
                    or set(catalog) != set(rewritten.root_object) or dict(reader.metadata or {}) != dict(rewritten.metadata or {})):
                raise ValueError('PDF structure changed during optimization')
    return ''


def _write_candidate(kind, source, output, mode, target):
    if target:
        return convert_raster(kind, source, output, mode, target)
    if kind == '.pdf':
        return optimize_pdf(source, output, mode)
    if mode == 'lossless':
        return optimize_png(source, output)
    return optimize_raster(kind, source, output, mode)


def _optimize_in_child(kind, source, output, mode, target, result):
    try:
        from PIL import Image
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        source, output = Path(source), Path(output)
        message = _write_candidate(kind, source, output, mode, target)
        if not message and mode == 'smaller' and output.stat().st_size >= source.stat().st_size:
            retry = output.with_suffix('.retry.part')
            try:
                retry.unlink(missing_ok=True)
                retry_message = _write_candidate(kind, source, retry, 'smaller_retry', target)
                if not retry_message and 0 < retry.stat().st_size < output.stat().st_size:
                    retry.replace(output)
            except Exception:
                # The first candidate already passed verification.
                pass
        result.send(('skipped', message) if message else ('candidate', ''))
    except Exception:
        result.send(('fallback', 'Compression could not verify a smaller file.'))
    finally:
        result.close()


def _wait_for_optimizer(alive, wait, stop, should_continue, timeout=MAX_SECONDS):
    deadline = time.monotonic() + timeout
    while alive():
        if not should_continue():
            stop()
            return 'interrupted'
        if time.monotonic() >= deadline:
            stop()
            return 'timeout'
        wait(.1)
    return 'done'


def _run_jpeg(source, output, should_continue, timeout=MAX_SECONDS):
    helper = jpegtran_path()
    if not helper:
        return 'skipped', 'The local JPEG optimizer is unavailable.'
    with subprocess.Popen([helper, '-copy', 'all', '-optimize', '-outfile', str(output), str(source)],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as child:
        outcome = _wait_for_optimizer(lambda: child.poll() is None, time.sleep, child.kill, should_continue, timeout)
        if outcome != 'done':
            return outcome, ''
        if child.returncode == 0:
            with output.open('rb') as handle:
                if handle.read(3) == b'\xff\xd8\xff':
                    handle.seek(-2, os.SEEK_END)
                    if handle.read() == b'\xff\xd9':
                        return 'candidate', ''
    return 'fallback', 'Lossless JPEG optimization could not verify a smaller file.'


def _run_managed(kind, source, output, should_continue, mode, target, timeout=MAX_SECONDS):
    context = multiprocessing.get_context('spawn')
    receive, send = context.Pipe(duplex=False)
    child = context.Process(target=_optimize_in_child, args=(kind, str(source), str(output), mode, target, send), daemon=True)
    try:
        child.start()
        send.close()
        outcome = _wait_for_optimizer(child.is_alive, child.join, child.kill, should_continue, timeout)
        if outcome != 'done':
            return outcome, ''
        if child.exitcode == 0 and receive.poll():
            return receive.recv()
        return 'fallback', 'Compression could not verify a smaller file.'
    finally:
        receive.close()
        send.close()
        if child.pid is not None:
            child.join()
        child.close()


def optimize_attachment(kind, source, output, should_continue, mode='lossless', *, convert_to=None, compress=True,
                        local_formats=False, timeout=MAX_SECONDS):
    if kind in ARCHIVE_EXTENSIONS:
        return 'skipped', 'Archive saved in its original format.'
    conversion = converted_extension(kind, convert_to)
    encoder = convert_to if conversion else LOCAL_RASTER_ENCODERS.get(kind) if local_formats else None
    if not conversion and not compress:
        return 'unchanged', 'Saved in the original format.'
    if not encoder and kind not in ('.jpg', '.jpeg', '.png', '.pdf'):
        return 'skipped', 'Compression is unavailable for this file type.'
    while not OPTIMIZATION_SLOT.acquire(timeout=.1):
        if not should_continue():
            return 'interrupted', ''
    try:
        if not should_continue():
            return 'interrupted', ''
        if not conversion and kind in ('.jpg', '.jpeg') and mode == 'lossless':
            outcome, message = _run_jpeg(source, output, should_continue, timeout)
        else:
            outcome, message = _run_managed(kind, source, output, should_continue, mode, encoder, timeout)
        if outcome == 'candidate':
            if conversion and mode in ('extra_small', 'maximum') and output.stat().st_size >= source.stat().st_size:
                setting = 'Extra small' if mode == 'extra_small' else 'Maximum compression'
                return 'unchanged', f'{setting} did not reduce the file size. Using the source file as received.'
            if conversion and output.stat().st_size > 0:
                return 'converted', ''
            return ('optimized', '') if 0 < output.stat().st_size < source.stat().st_size else ('unchanged', 'This setting did not reduce the file size. Using the source file as received.')
        return ('fallback', 'Compression reached its time limit.') if outcome == 'timeout' else (outcome, message)
    except (EOFError, OSError, RuntimeError, ValueError):
        return 'fallback', 'Compression could not verify a smaller file.'
    finally:
        try:
            output.with_suffix('.retry.part').unlink(missing_ok=True)
        except OSError:
            pass
        OPTIMIZATION_SLOT.release()
