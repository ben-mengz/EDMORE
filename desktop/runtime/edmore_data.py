"""Reads data files the person imports into the workspace's Data panel and prepares them for display.

    python edmore_data.py import <source> <root> <id> <name>
        Reads <source> (PNG, JPEG, TIFF incl. 16-bit and multi-page, .npy, .dm3, .dm4, .emd), writes into <root>:
          <id>-0.png        the display picture (contrast stretched to 0.5-99.5 %; for 4D-STEM the summed image)
          <id>.json         the record the Data panel lists (shape, dtype, axes, pixel size, the file's metadata)
          imports/<id>.npy  the data as a C-ordered array the app reads frames and patterns from
          imports/<id>-nav.npy, imports/<id>-mean.npy   for 4D-STEM: the summed image and the mean pattern
        and prints the record as JSON.
    python edmore_data.py export <root> <id> <tif|npy|dm3|dm4|emd> <out> [picture index]
        Writes an item (an import, or a tool's picture with its pixel size) as TIFF (ImageJ calibration, 16/32-bit
        kept), .npy, DM3/DM4 (data, calibration, the kept tags) or Berkeley EMD v0.2 (data, dims, metadata).
    python edmore_data.py virtual <cache.npy> <cx> <cy> <r_inner> <r_outer> <out.npy>
        For 4D-STEM data (scan_y, scan_x, ky, kx): the virtual image of an annular detector (r_inner 0 = a disc).

Written for this app: the DM3/DM4 reader below follows the published layout of Gatan's tag files; EMD files are read
with h5py (Velox EMD and Berkeley EMD); images with Pillow. No code from other programs.
"""
import json
import mmap
import os
import struct
import sys
from datetime import datetime, timezone

import numpy as np

LENGTH_UNITS_NM = {'m': 1e9, 'mm': 1e6, 'um': 1e3, 'µm': 1e3, 'μm': 1e3, 'micron': 1e3, 'microns': 1e3, 'nm': 1.0,
                   'a': 0.1, 'å': 0.1, 'Å': 0.1, 'angstrom': 0.1, 'pm': 1e-3}


def calibrated(axis):
    """An axis with a real calibration: a scale and units (DM writes scale 1 without units for none, EMD "px")."""
    units = str(axis.get('units') or '').strip().lower()
    return bool(axis.get('scale')) and units not in ('', 'px', 'pixel', 'pixels')


def length_in_nm(scale, units):
    """A pixel size in nm, or None if the units are not a length."""
    if scale is None:
        return None
    factor = LENGTH_UNITS_NM.get(str(units or '').strip().replace('Â', ''), None)
    if factor is None:
        factor = LENGTH_UNITS_NM.get(str(units or '').strip().lower(), None)
    try:
        return float(scale) * factor if factor is not None and float(scale) > 0 else None
    except (TypeError, ValueError):
        return None


def plain(value):
    """A metadata value as something JSON can hold."""
    if isinstance(value, (bytes, bytearray)):
        return value.decode('utf-8', 'replace')
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist() if value.size <= 16 else f'<array {"x".join(map(str, value.shape))} {value.dtype}>'
    if isinstance(value, ArrayRef):
        return f'<array {value.count} {value.dtype}>'
    if isinstance(value, (list, tuple)):
        if len(value) <= 16 and all(isinstance(item, (int, float, str, bool)) or item is None for item in value):
            return list(value)
        return f'<list of {len(value)}>'
    if isinstance(value, float) and not np.isfinite(value):
        return str(value)
    return value


def flatten(tree, prefix='', out=None, limit=600):
    """Nested metadata as "Group.Sub.Name": value, at most `limit` entries."""
    out = {} if out is None else out
    if isinstance(tree, dict):
        items = tree.items()
    elif isinstance(tree, list) and tree and all(isinstance(item, (dict, list)) for item in tree):
        items = ((f'[{index}]', item) for index, item in enumerate(tree))
    else:
        out[prefix or 'value'] = plain(tree)
        return out
    for key, value in items:
        if len(out) >= limit:
            break
        name = f'{prefix}.{key}' if prefix and not str(key).startswith('[') else f'{prefix}{key}'
        if isinstance(value, (dict, list)) and not (isinstance(value, list) and all(not isinstance(item, (dict, list)) for item in value)):
            flatten(value, name, out, limit)
        else:
            out[name] = plain(value)
    return out


# ---------------------------------------------------------------- DM3 / DM4
class ArrayRef:
    """An array inside a DM file, read only when needed (memory-mapped)."""
    def __init__(self, buffer, offset, dtype, count):
        self.buffer, self.offset, self.dtype, self.count = buffer, offset, np.dtype(dtype), count

    def read(self):
        return np.frombuffer(self.buffer, dtype=self.dtype, count=self.count, offset=self.offset)


DM_SIMPLE = {2: 'i2', 3: 'i4', 4: 'u2', 5: 'u4', 6: 'f4', 7: 'f8', 8: 'b1', 9: 'i1', 10: 'u1', 11: 'i8', 12: 'u8'}


class DMFile:
    def __init__(self, path):
        self.file = open(path, 'rb')
        self.buffer = mmap.mmap(self.file.fileno(), 0, access=mmap.ACCESS_READ)
        b = self.buffer
        self.version = struct.unpack_from('>I', b, 0)[0]
        if self.version == 3:
            order, position = struct.unpack_from('>I', b, 8)[0], 12
        elif self.version == 4:
            order, position = struct.unpack_from('>I', b, 12)[0], 16
        else:
            raise ValueError(f'not a DM3/DM4 file (version {self.version})')
        self.order = '<' if order == 1 else '>'
        self.wide = self.version == 4
        self.root, _ = self.group(position)

    def close(self):
        self.buffer.close()
        self.file.close()

    def count(self, position):
        return (struct.unpack_from('>Q', self.buffer, position)[0], position + 8) if self.wide else (struct.unpack_from('>I', self.buffer, position)[0], position + 4)

    def group(self, position):
        position += 2  # sorted, open
        n, position = self.count(position)
        entries = []
        for _ in range(n):
            kind = self.buffer[position]
            position += 1
            length = struct.unpack_from('>H', self.buffer, position)[0]
            position += 2
            name = self.buffer[position:position + length].decode('latin-1')
            position += length
            if self.wide:
                position += 8  # the tag's total size
            if kind == 20:
                value, position = self.group(position)
            elif kind == 21:
                value, position = self.data(position, name)
            else:
                raise ValueError(f'unexpected DM tag kind {kind} at {position}')
            entries.append((name, value))
        if entries and all(name == '' for name, _ in entries):
            return [value for _, value in entries], position
        result = {}
        for index, (name, value) in enumerate(entries):
            result.setdefault(name or f'[{index}]', value)
        return result, position

    def data(self, position, name=''):
        if self.buffer[position:position + 4] != b'%%%%':
            raise ValueError(f'bad DM data tag at {position}')
        position += 4
        n, position = self.count(position)
        size = 8 if self.wide else 4
        info = list(struct.unpack_from(f'>{n}{"Q" if self.wide else "I"}', self.buffer, position))
        position += n * size
        return self.value(info, position, raw=name == 'Data')

    def simple(self, kind, position):
        dtype = np.dtype(DM_SIMPLE[kind]).newbyteorder(self.order)
        return np.frombuffer(self.buffer, dtype=dtype, count=1, offset=position)[0].item(), position + dtype.itemsize

    def value(self, info, position, raw=False):
        kind = info[0]
        if kind in DM_SIMPLE:
            return self.simple(kind, position)
        if kind == 18:  # string
            length = info[1]
            return self.buffer[position:position + length].decode('latin-1'), position + length
        if kind == 15:  # struct: info = [15, name length, n fields, (name length, type) ...]
            fields = [info[4 + 2 * i] for i in range(info[2])]
            values = []
            for field in fields:
                value, position = self.simple(field, position)
                values.append(value)
            return tuple(values), position
        if kind == 20:  # array
            element = info[1]
            if element == 15:
                fields = [info[5 + 2 * i] for i in range(info[3])]
                length = info[-1]
                dtype = np.dtype([(f'f{i}', np.dtype(DM_SIMPLE[field]).newbyteorder(self.order)) for i, field in enumerate(fields)])
                if length <= 64 and not raw:
                    values = np.frombuffer(self.buffer, dtype=dtype, count=length, offset=position)
                    return [tuple(item.item() for item in row) for row in values], position + length * dtype.itemsize
                return ArrayRef(self.buffer, position, dtype, length), position + length * dtype.itemsize
            length = info[2]
            dtype = np.dtype(DM_SIMPLE[element]).newbyteorder(self.order)
            end = position + length * dtype.itemsize
            if raw:
                return ArrayRef(self.buffer, position, dtype, length), end
            if element == 4 and length <= 4096:  # DM keeps text as UTF-16 code units
                codes = np.frombuffer(self.buffer, dtype=dtype, count=length, offset=position)
                return ''.join(map(chr, codes.tolist())).rstrip('\x00'), end
            if length <= 16:
                return np.frombuffer(self.buffer, dtype=dtype, count=length, offset=position).tolist(), end
            return ArrayRef(self.buffer, position, dtype, length), end
        raise ValueError(f'unknown DM type {kind}')


def read_dm(path):
    dm = DMFile(path)
    images = dm.root.get('ImageList', [])
    if isinstance(images, dict):
        images = list(images.values())
    candidates = [image for image in images if isinstance(image, dict) and isinstance(image.get('ImageData', {}).get('Data'), ArrayRef)]
    if not candidates:
        raise ValueError('no image data in this DM file')
    image = max(candidates, key=lambda item: item['ImageData']['Data'].count)  # the first image is usually the thumbnail
    data = image['ImageData']
    dims = [int(d) for d in (data.get('Dimensions') or [])]
    array = data['Data'].read()
    kind = int(data.get('DataType', 0))
    if kind == 23:  # RGB, one 32-bit word per pixel
        array = array.view(np.uint8).reshape(-1, 4)[:, [2, 1, 0]]
        shape = list(reversed(dims)) + [3]
    elif kind in (3, 13):  # complex
        array = np.abs(array.view(np.complex64 if kind == 3 else np.complex128))
        shape = list(reversed(dims))
    else:
        shape = list(reversed(dims))
    array = array.reshape(shape)
    calibrations = (data.get('Calibrations') or {}).get('Dimension') or []
    axes = []
    for index, size in enumerate(reversed(dims)):  # numpy order: slowest first
        calibration = calibrations[len(dims) - 1 - index] if len(calibrations) == len(dims) else {}
        axes.append({'size': size, 'scale': calibration.get('Scale'), 'offset': calibration.get('Origin'), 'units': calibration.get('Units') or ''})
    if kind == 23:
        axes.append({'size': 3, 'scale': None, 'offset': None, 'units': ''})
    metadata = {'Name': image.get('Name', '')}
    metadata.update(flatten(image.get('ImageTags', {})))
    result = {'array': array, 'axes': axes, 'metadata': metadata, 'format': f'DM{dm.version}', 'keep': dm}
    return result


# ---------------------------------------------------------------- EMD (HDF5)
def read_emd(path):
    import h5py
    f = h5py.File(path, 'r')
    if 'Data' in f and 'Image' in f['Data']:  # Velox EMD
        groups = list(f['Data']['Image'].values())
        group = max(groups, key=lambda g: g['Data'].size)
        data = group['Data']  # (height, width, frames)
        array = np.moveaxis(data[()], -1, 0)
        if array.shape[0] == 1:
            array = array[0]
        metadata = {}
        if 'Metadata' in group:
            raw = group['Metadata'][:, 0].tobytes().split(b'\x00', 1)[0]
            try:
                metadata = json.loads(raw.decode('utf-8', 'replace'))
            except ValueError:
                metadata = {}
        size = (metadata.get('BinaryResult') or {}).get('PixelSize') or {}
        unit_x = (metadata.get('BinaryResult') or {}).get('PixelUnitX') or 'm'
        unit_y = (metadata.get('BinaryResult') or {}).get('PixelUnitY') or 'm'
        def axis(n, scale, units):
            return {'size': n, 'scale': float(scale) if scale not in (None, '') else None, 'offset': 0, 'units': units}
        axes = [axis(array.shape[-2], size.get('height'), unit_y), axis(array.shape[-1], size.get('width'), unit_x)]
        if array.ndim == 3:
            axes.insert(0, {'size': array.shape[0], 'scale': None, 'offset': None, 'units': 'frame'})
        f.close()
        return {'array': array, 'axes': axes, 'metadata': flatten(metadata), 'format': 'Velox EMD'}
    # Berkeley EMD: a group with emd_group_type 1 holding "data" and dim1..dimN
    found = []
    def visit(name, item):
        if isinstance(item, h5py.Group) and 'data' in item and str(item.attrs.get('emd_group_type', '')) in ('1', 'b\'1\'', 'array'):
            found.append(item)
    f.visititems(visit)
    if not found:
        f.close()
        raise ValueError('no data group in this EMD file')
    group = max(found, key=lambda g: g['data'].size)
    array = group['data'][()]
    axes = []
    for index in range(array.ndim):
        dim = group.get(f'dim{index + 1}')
        scale, offset, units = None, None, ''
        if dim is not None and dim.shape and dim.shape[0] > 1:
            values = dim[()]
            scale, offset = float(values[1] - values[0]), float(values[0])
            units = dim.attrs.get('units', b'')
            units = units.decode() if isinstance(units, bytes) else str(units)
        axes.append({'size': array.shape[index], 'scale': scale, 'offset': offset, 'units': units})
    metadata = {}
    for name, value in f.attrs.items():
        metadata[name] = plain(value)
    def walk(name, item):
        if len(metadata) < 600:
            for key, value in item.attrs.items():
                metadata[f'{name}.{key}'] = plain(value)
    f.visititems(walk)
    f.close()
    return {'array': array, 'axes': axes, 'metadata': metadata, 'format': 'EMD'}


# ---------------------------------------------------------------- images and npy
def imagej_pixel(description, xres):
    """The pixel size from an ImageJ TIFF: its description names the unit, XResolution counts pixels per unit."""
    if not description or 'ImageJ' not in description or not xres:
        return None, ''
    fields = dict(line.split('=', 1) for line in description.splitlines() if '=' in line)
    unit = fields.get('unit', '').replace('\\u00B5', 'µ')
    try:
        per_unit = float(xres[0]) / float(xres[1]) if isinstance(xres, tuple) else float(xres)
    except (TypeError, ValueError, ZeroDivisionError):
        return None, ''
    return (1.0 / per_unit if per_unit > 0 else None), unit


def read_image(path):
    from PIL import Image, TiffTags
    image = Image.open(path)
    frames = []
    for index in range(getattr(image, 'n_frames', 1)):
        image.seek(index)
        frame = image
        if frame.mode in ('P', '1', 'LA', 'PA'):
            frame = frame.convert('RGBA' if 'A' in frame.mode or frame.mode == 'P' else 'L')
        if frame.mode == 'RGBA':
            frame = frame.convert('RGB')
        array = np.array(frame)
        if frames and array.shape != frames[0].shape:
            break
        frames.append(array)
    array = frames[0] if len(frames) == 1 else np.stack(frames)
    metadata = {'Format': image.format, 'Mode': image.mode}
    scale, units = None, ''
    if image.format == 'TIFF':
        image.seek(0)
        for tag, value in image.tag_v2.items():
            name = TiffTags.lookup(tag).name
            if name in ('StripOffsets', 'StripByteCounts', 'TileOffsets', 'TileByteCounts'):
                continue
            metadata[f'TIFF.{name}'] = plain(value if not isinstance(value, tuple) or len(value) <= 16 else f'<{len(value)} values>')
        scale, units = imagej_pixel(image.tag_v2.get(270), image.tag_v2.get(282))
    for key, value in (image.info or {}).items():
        if isinstance(value, (str, int, float)):
            metadata[f'Info.{key}'] = value
    rgb = array.ndim >= 3 and array.shape[-1] == 3 and array.dtype == np.uint8
    axes = [{'size': n, 'scale': None, 'offset': None, 'units': ''} for n in array.shape]
    spatial = [-3, -2] if rgb else [-2, -1]
    for i in spatial:
        axes[i] = {'size': array.shape[i], 'scale': scale, 'offset': 0 if scale else None, 'units': units}
    if not rgb and array.ndim == 3:
        axes[0]['units'] = 'frame'
    return {'array': array, 'axes': axes, 'metadata': metadata, 'format': image.format or 'image', 'rgb': rgb}


def read_npy(path):
    array = np.load(path, mmap_mode='r', allow_pickle=False)
    return {'array': array, 'axes': [{'size': n, 'scale': None, 'offset': None, 'units': ''} for n in array.shape],
            'metadata': {'dtype': str(array.dtype), 'fortran_order': bool(np.isfortran(array))}, 'format': 'NumPy .npy'}


READERS = {'.png': read_image, '.jpg': read_image, '.jpeg': read_image, '.tif': read_image, '.tiff': read_image,
           '.npy': read_npy, '.dm3': read_dm, '.dm4': read_dm, '.emd': read_emd}


# ---------------------------------------------------------------- display
def stretched(values):
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.zeros(values.shape, np.uint8)
    sample = finite if finite.size <= 2_000_000 else finite[:: finite.size // 2_000_000 + 1]
    lo, hi = np.percentile(sample, [0.5, 99.5])
    if hi <= lo:
        lo, hi = float(sample.min()), float(sample.max()) or 1.0
    scaled = (np.nan_to_num(values.astype(np.float32), nan=lo) - lo) / max(hi - lo, 1e-12) * 255
    return np.clip(scaled, 0, 255).astype(np.uint8)


def chunked_sums(data):
    """4D (scan_y, scan_x, ky, kx): the summed image (detector over the whole pattern) and the mean pattern, a scan
    row at a time so a large file never has to fit in memory."""
    ry, rx = data.shape[:2]
    navigator = np.zeros((ry, rx), np.float64)
    pattern = np.zeros(data.shape[2:], np.float64)
    for y in range(ry):
        row = np.asarray(data[y], dtype=np.float64)
        navigator[y] = row.sum(axis=(1, 2))
        pattern += row.sum(axis=0)
    return navigator.astype(np.float32), (pattern / (ry * rx)).astype(np.float32)


def save_png(path, array, rgb=False):
    from PIL import Image
    Image.fromarray(array if rgb else stretched(array)).save(path)


def import_file(source, root, item_id, name):
    extension = os.path.splitext(name or source)[1].lower()
    reader = READERS.get(extension)
    if reader is None:
        raise ValueError(f'{extension or "this file"} is not a format the Data panel reads (PNG, JPEG, TIFF, .npy, .dm3, .dm4, .emd)')
    result = reader(source)
    array, axes = result['array'], result['axes']
    if np.iscomplexobj(array):
        array = np.abs(array)
    if array.dtype == np.bool_:
        array = array.astype(np.uint8)
    if array.dtype.kind not in 'uif':
        raise ValueError(f'data of type {array.dtype} cannot be shown')
    rgb = bool(result.get('rgb')) or (array.ndim == 3 and array.shape[-1] == 3 and array.dtype == np.uint8 and result['format'].startswith('DM'))
    imports = os.path.join(root, 'imports')
    os.makedirs(imports, exist_ok=True)
    cache = os.path.join(imports, f'{item_id}.npy')
    if array.ndim == 1:
        raise ValueError('one-dimensional data (a spectrum or profile) is not shown in the Data panel yet')
    if array.ndim > 4:
        raise ValueError(f'{array.ndim}-dimensional data is not shown in the Data panel')
    if rgb:
        kind = 'rgb'
    elif array.ndim == 2:
        kind = 'image'
    elif array.ndim == 3:
        kind = 'stack'
    else:
        kind = '4d'
    native = array.dtype.newbyteorder('<') if array.dtype.byteorder == '>' else array.dtype
    if native.str[1:] not in ('u1', 'i1', 'u2', 'i2', 'u4', 'i4', 'f4', 'f8'):
        native = np.dtype('<f4')
    out = np.lib.format.open_memmap(cache, mode='w+', dtype=native, shape=array.shape)
    if array.ndim == 4:
        for y in range(array.shape[0]):
            out[y] = array[y]
    else:
        out[...] = array
    out.flush()
    del out
    data = np.load(cache, mmap_mode='r')
    png = f'{item_id}-0.png'
    if kind == '4d':
        navigator, pattern = chunked_sums(data)
        np.save(os.path.join(imports, f'{item_id}-nav.npy'), navigator)
        np.save(os.path.join(imports, f'{item_id}-mean.npy'), pattern)
        save_png(os.path.join(root, png), navigator)
    elif kind == 'stack':
        save_png(os.path.join(root, png), np.asarray(data[0], dtype=np.float32))
    elif kind == 'rgb':
        save_png(os.path.join(root, png), np.asarray(data if data.ndim == 3 else data[0]), rgb=True)
    else:
        save_png(os.path.join(root, png), np.asarray(data, dtype=np.float32))
    names = {'image': ['y', 'x'], 'stack': ['frame', 'y', 'x'], 'rgb': ['y', 'x', 'colour'], '4d': ['scan y', 'scan x', 'ky', 'kx']}[kind]
    if kind == 'rgb' and array.ndim == 4:
        names = ['frame', 'y', 'x', 'colour']
    for axis, axis_name in zip(axes, names):
        axis['name'] = axis_name
    spatial = axes[1] if kind == '4d' else axes[-2] if kind == 'rgb' else axes[-1]
    info = {'format': result['format'], 'file': name, 'shape': ' × '.join(map(str, array.shape)), 'dtype': str(array.dtype)}
    pixel = length_in_nm(spatial.get('scale'), spatial.get('units'))
    if pixel:
        info['pixel_size_nm'] = pixel
    elif calibrated(spatial):
        info['pixel_size'] = f"{spatial['scale']:.6g} {spatial.get('units', '')}".strip()
    if kind == '4d':
        pattern_axis = axes[3]
        if calibrated(pattern_axis):
            info['pattern_pixel'] = f"{pattern_axis['scale']:.6g} {pattern_axis.get('units', '')}".strip()
    record = {
        'callId': item_id, 'tool': 'import', 'arguments': None, 'at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'files': [png], 'info': info, 'text': '',
        'data': {'kind': kind, 'shape': list(array.shape), 'dtype': str(native), 'axes': axes, 'name': name, 'format': result['format'],
                 'original': os.path.basename(source), 'metadata': {k: plain(v) for k, v in list(result['metadata'].items())[:600]}},
    }
    with open(os.path.join(root, f'{item_id}.json'), 'w', encoding='utf-8') as handle:
        json.dump(record, handle, default=str)
    keep = result.get('keep')
    if keep is not None:
        del array, result
        keep.close()
    return record


def virtual_image(cache, cx, cy, inner, outer, out_path):
    data = np.load(cache, mmap_mode='r')
    ky, kx = data.shape[2:]
    yy, xx = np.ogrid[:ky, :kx]
    r2 = (yy - cy) ** 2 + (xx - cx) ** 2
    mask = (r2 <= outer ** 2) & (r2 >= inner ** 2)
    flat = mask.ravel()
    image = np.zeros(data.shape[:2], np.float64)
    for y in range(data.shape[0]):
        image[y] = np.asarray(data[y], dtype=np.float64).reshape(data.shape[1], -1)[:, flat].sum(axis=1)
    np.save(out_path, image.astype(np.float32))


# ---------------------------------------------------------------- export
def load_item(root, item_id, index=0):
    """An item's data, axes, metadata and name: an import from its .npy, a tool's picture from its PNG (grey levels,
    with the pixel size the tool reported)."""
    with open(os.path.join(root, f'{item_id}.json'), encoding='utf-8') as handle:
        record = json.load(handle)
    data = record.get('data') or {}
    if record.get('tool') == 'import' and data:
        array = np.load(os.path.join(root, 'imports', f'{item_id}.npy'), mmap_mode='r')
        axes = [dict(axis) for axis in data.get('axes') or []] or [{'size': n} for n in array.shape]
        base = os.path.splitext(data.get('name') or item_id)[0]
        return array, axes, dict(data.get('metadata') or {}), base, data.get('kind')
    from PIL import Image
    files = record.get('files') or []
    picture = Image.open(os.path.join(root, files[min(index, len(files) - 1)]))
    rgb = picture.mode not in ('L', 'I;16', 'I', 'F')
    array = np.array(picture.convert('RGB') if rgb else picture)
    info = record.get('info') or {}
    units = 'nm'
    pixel = info.get('pixel_size_nm')
    if pixel in (None, '') and info.get('pixel_size_inv_nm') not in (None, ''):    # diffraction pattern: reciprocal space
        pixel, units = info.get('pixel_size_inv_nm'), '1/nm'
    try:
        pixel = float(pixel) if pixel not in (None, '') else None
    except (TypeError, ValueError):
        pixel = None
    axes = [{'name': 'y', 'size': array.shape[0], 'scale': pixel, 'offset': 0, 'units': units if pixel else ''},
            {'name': 'x', 'size': array.shape[1], 'scale': pixel, 'offset': 0, 'units': units if pixel else ''}]
    if rgb:
        axes.append({'name': 'colour', 'size': 3, 'scale': None, 'units': ''})
    metadata = {key: plain(value) for key, value in (record.get('info') or {}).items()}
    metadata['tool'] = record.get('tool', '')
    tool = str(record.get('tool') or 'picture').split('__')[-1]
    return array, axes, metadata, f'{tool}-{item_id[-8:]}', 'rgb' if rgb else 'image'


def nested(flat):
    """"A.B.C": value back into nested groups, for DM tags and EMD attributes."""
    tree = {}
    for key, value in flat.items():
        if not isinstance(value, (int, float, str, bool)) or str(value).startswith('<'):
            continue
        parts = [part for part in str(key).replace('[', '.').replace(']', '').split('.') if part]
        node = tree
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = node[part] = {}
            node = child
        if parts and not isinstance(node.get(parts[-1]), dict):
            node[parts[-1]] = value
    return tree


# DM writer (the same layout the reader above reads)
DM_ARRAY_TYPES = {'f4': 6, 'f8': 7, 'i2': 2, 'u2': 4, 'i4': 3, 'u4': 5, 'u1': 10, 'i1': 9}
DM_DATA_TYPES = {'f4': 2, 'f8': 12, 'i2': 1, 'u2': 10, 'i4': 7, 'u4': 11, 'u1': 6, 'i1': 9}


class DMWriter:
    def __init__(self, version):
        self.version = version
        self.wide = version == 4

    def count(self, n):
        return struct.pack('>Q' if self.wide else '>I', n)

    def data(self, info, payload):
        return b'%%%%' + self.count(len(info)) + b''.join(self.count(value) for value in info) + payload

    def entry(self, kind, name, body):
        encoded = name.encode('latin-1', 'replace')[:65535]
        head = bytes([kind]) + struct.pack('>H', len(encoded)) + encoded
        if self.wide:
            head += struct.pack('>Q', len(body))
        return head + body

    def group(self, entries):
        return b'\x00\x01' + self.count(len(entries)) + b''.join(entries)

    def value(self, name, value):
        if isinstance(value, bool):
            return self.entry(21, name, self.data([8], struct.pack('<?', value)))
        if isinstance(value, int) and -2 ** 31 <= value < 2 ** 31:
            return self.entry(21, name, self.data([3], struct.pack('<i', value)))
        if isinstance(value, (int, float)):
            return self.entry(21, name, self.data([7], struct.pack('<d', float(value))))
        if isinstance(value, str):
            codes = np.array([min(ord(c), 0xFFFF) for c in value], '<u2')
            return self.entry(21, name, self.data([20, 4, codes.size], codes.tobytes()))
        if isinstance(value, np.ndarray):
            array = np.ascontiguousarray(value).astype(value.dtype.newbyteorder('<'), copy=False)
            return self.entry(21, name, self.data([20, DM_ARRAY_TYPES[array.dtype.str[1:]], array.size], array.tobytes()))
        if isinstance(value, dict):
            return self.entry(20, name, self.group([self.value(str(k), v) for k, v in value.items()]))
        if isinstance(value, list):
            return self.entry(20, name, self.group([self.value('', v) for v in value]))
        raise TypeError(f'cannot write {type(value).__name__} to DM')


def write_dm(path, version, array, axes, metadata, name):
    array = np.asarray(array)
    if array.dtype.str[1:] not in DM_ARRAY_TYPES:
        array = array.astype(np.float32)
    rgb = array.ndim == 3 and array.shape[-1] == 3 and array.dtype == np.uint8 and (axes[-1].get('name') == 'colour')
    if rgb:
        packed = np.zeros(array.shape[:2] + (4,), np.uint8)
        packed[..., 0], packed[..., 1], packed[..., 2], packed[..., 3] = array[..., 2], array[..., 1], array[..., 0], 255
        data, data_type, dims, calibrated = packed.view('<u4')[..., 0], 23, list(reversed(array.shape[:2])), axes[:2]
    else:
        data, data_type, dims, calibrated = array, DM_DATA_TYPES[array.dtype.str[1:]], list(reversed(array.shape)), axes
    writer = DMWriter(version)
    calibrations = [{'Origin': float(axis.get('offset') or 0.0), 'Scale': float(axis.get('scale') or 1.0), 'Units': str(axis.get('units') or '')}
                    for axis in reversed(calibrated)]
    image = {
        'ImageData': {'Calibrations': {'Brightness': {'Origin': 0.0, 'Scale': 1.0, 'Units': ''}, 'Dimension': calibrations},
                      'Data': np.ascontiguousarray(data).ravel(), 'DataType': data_type, 'Dimensions': dims},
        'ImageTags': nested(metadata),
        'Name': name,
    }
    thumb = {'ImageData': {'Data': np.zeros(4, '<u1'), 'DataType': 6, 'Dimensions': [2, 2]}}
    root = writer.group([writer.value('ImageList', [thumb, image]), writer.value('ImageSourceList', [])])
    header = struct.pack('>III', 3, len(root), 1) if version == 3 else struct.pack('>IQI', 4, len(root), 1)
    with open(path, 'wb') as handle:
        handle.write(header + root + b'\x00' * 8)


def write_emd(path, array, axes, metadata, name):
    """Berkeley (NCEM) EMD v0.2: the data, one dim dataset per axis with its calibration, and the metadata."""
    import h5py
    with h5py.File(path, 'w') as f:
        f.attrs['version_major'] = 0
        f.attrs['version_minor'] = 2
        group = f.create_group(f'data/{name or "dataset"}')
        group.attrs['emd_group_type'] = 1
        group.create_dataset('data', data=np.asarray(array), chunks=True if np.asarray(array).ndim >= 3 else None)
        for index, axis in enumerate(axes):
            n = np.asarray(array).shape[index]
            scale = axis.get('scale') or 1.0
            dim = group.create_dataset(f'dim{index + 1}', data=(axis.get('offset') or 0.0) + np.arange(n) * float(scale))
            dim.attrs['name'] = str(axis.get('name') or f'axis {index + 1}')
            dim.attrs['units'] = str(axis.get('units') or ('' if axis.get('scale') else 'px'))
        microscope = f.create_group('microscope')
        for key, value in list(metadata.items())[:2000]:
            if isinstance(value, (int, float, str, bool)) and not str(value).startswith('<'):
                microscope.attrs[str(key)[:200]] = value


def write_tiff(path, array, axes, metadata):
    from PIL import Image, TiffImagePlugin
    array = np.asarray(array)
    if array.ndim == 4:
        raise ValueError('4D data cannot be written as TIFF: use .npy, DM4 or EMD')
    rgb = array.ndim == 3 and array.shape[-1] == 3 and array.dtype == np.uint8
    frames = [array] if array.ndim == 2 or rgb else [array[i] for i in range(array.shape[0])]
    def image_of(frame):
        if frame.dtype in (np.uint8, np.uint16, np.float32, np.int32) or rgb:
            return Image.fromarray(np.ascontiguousarray(frame))
        if frame.dtype == np.int16:
            return Image.fromarray(frame.astype(np.int32))
        if frame.dtype == np.uint32:
            return Image.fromarray(frame.astype(np.float32))
        return Image.fromarray(frame.astype(np.float32))
    images = [image_of(frame) for frame in frames]
    spatial = axes[-2] if rgb else axes[-1]
    pixel = length_in_nm(spatial.get('scale'), spatial.get('units'))
    info = TiffImagePlugin.ImageFileDirectory_v2()
    description = 'ImageJ=1.54f\n'
    if len(images) > 1:
        description += f'images={len(images)}\nslices={len(images)}\n'
    if pixel:
        description += 'unit=nm\n'
        info[282] = 1.0 / pixel
        info[283] = 1.0 / pixel
    info[270] = description
    images[0].save(path, format='TIFF', tiffinfo=info, save_all=len(images) > 1, append_images=images[1:])


def export_item(root, item_id, fmt, out_path, index=0):
    array, axes, metadata, name, kind = load_item(root, item_id, index)
    if fmt == 'npy':
        np.save(out_path, np.asarray(array))
    elif fmt == 'tif':
        write_tiff(out_path, array, axes, metadata)
    elif fmt in ('dm3', 'dm4'):
        write_dm(out_path, 3 if fmt == 'dm3' else 4, array, axes, metadata, name)
    elif fmt == 'emd':
        write_emd(out_path, array, axes, metadata, name)
    else:
        raise ValueError(f'unknown export format {fmt}')
    return name


def render_view(root, item_id, out_path, frame=None, scan_y=None, scan_x=None, log=False, limit=1024):
    """A PNG of one view of an import for the assistant: a stack's frame, a 4D pattern at a scan position (log
    scale), or the summed image; at most `limit` pixels on a side."""
    from PIL import Image
    data = np.load(os.path.join(root, 'imports', f'{item_id}.npy'), mmap_mode='r')
    if data.ndim == 4 and scan_y is not None and scan_x is not None:
        y, x = min(max(int(scan_y), 0), data.shape[0] - 1), min(max(int(scan_x), 0), data.shape[1] - 1)
        plane = np.asarray(data[y, x], dtype=np.float32)
        plane = np.log1p(plane - plane.min()) if log else plane
        shown = f'diffraction pattern at scan y={y}, x={x}' + (' (log scale)' if log else '')
    elif data.ndim == 4:
        plane = np.load(os.path.join(root, 'imports', f'{item_id}-nav.npy'))
        shown = 'summed image (sum over each diffraction pattern)'
    elif data.ndim == 3 and not (data.shape[-1] == 3 and data.dtype == np.uint8):
        k = min(max(int(frame or 0), 0), data.shape[0] - 1)
        plane, shown = np.asarray(data[k], dtype=np.float32), f'frame {k} of {data.shape[0]}'
    else:
        plane, shown = np.asarray(data), 'image'
    rgb = plane.ndim == 3
    image = Image.fromarray(plane if rgb else stretched(plane))
    if max(image.size) > limit:
        factor = limit / max(image.size)
        image = image.resize((max(1, round(image.size[0] * factor)), max(1, round(image.size[1] * factor))), Image.LANCZOS)
        shown += f', downsampled {factor:.3g}x to {image.size[0]}x{image.size[1]}'
    if max(image.size) < 384:  # small data: whole pixels, large enough for a model to see
        factor = 384 // max(image.size)
        image = image.resize((image.size[0] * factor, image.size[1] * factor), Image.NEAREST)
        shown += f', each pixel drawn {factor}x{factor}'
    image.save(out_path)
    finite = plane[np.isfinite(plane)] if not rgb else plane
    stats = {} if rgb or finite.size == 0 else {'min': float(finite.min()), 'max': float(finite.max()), 'mean': float(finite.mean()), 'std': float(finite.std())}
    return {'shows': shown, 'contrast': 'stretched to 0.5-99.5 %', **stats}


def main(argv):
    command = argv[1] if len(argv) > 1 else ''
    if command == 'render' and len(argv) >= 5:
        options = dict(arg.split('=', 1) for arg in argv[5:] if '=' in arg)
        view = render_view(argv[2], argv[3], argv[4], options.get('frame'), options.get('y'), options.get('x'), options.get('log') == '1')
        sys.stdout.write(json.dumps(view))
        return 0
    if command == 'export' and len(argv) in (6, 7):
        name = export_item(argv[2], argv[3], argv[4], argv[5], int(argv[6]) if len(argv) == 7 else 0)
        sys.stdout.write(json.dumps({'name': name}))
        return 0
    if command == 'import' and len(argv) == 6:
        record = import_file(argv[2], argv[3], argv[4], argv[5])
        sys.stdout.write(json.dumps(record, default=str))
        return 0
    if command == 'virtual' and len(argv) == 8:
        virtual_image(argv[2], float(argv[3]), float(argv[4]), float(argv[5]), float(argv[6]), argv[7])
        return 0
    sys.stderr.write(__doc__)
    return 2


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv))
    except Exception as error:  # the app shows this line to the person
        sys.stderr.write(f'{type(error).__name__}: {error}\n')
        sys.exit(1)
