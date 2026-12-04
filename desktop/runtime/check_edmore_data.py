"""Tests for edmore_data.py on small files made here: python check_edmore_data.py (with the app's Python)."""
import json
import os
import struct
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edmore_data  # noqa: E402


# ---- a minimal DM3/DM4 writer, enough to make test files
def dm_tag_data(version, info, payload):
    wide = version == 4
    n = struct.pack('>Q' if wide else '>I', len(info))
    infos = b''.join(struct.pack('>Q' if wide else '>I', value) for value in info)
    return b'%%%%' + n + infos + payload


def dm_entry(version, kind, name, body):
    encoded = name.encode('latin-1')
    head = bytes([kind]) + struct.pack('>H', len(encoded)) + encoded
    if version == 4:
        head += struct.pack('>Q', len(body))
    return head + body


def dm_group(version, entries):
    count = struct.pack('>Q' if version == 4 else '>I', len(entries))
    return b'\x00\x01' + count + b''.join(entries)


def dm_value(version, name, value):
    if isinstance(value, str):
        codes = np.array([ord(c) for c in value], '<u2')
        return dm_entry(version, 21, name, dm_tag_data(version, [20, 4, len(codes)], codes.tobytes()))
    if isinstance(value, float):
        return dm_entry(version, 21, name, dm_tag_data(version, [7], struct.pack('<d', value)))
    if isinstance(value, int):
        return dm_entry(version, 21, name, dm_tag_data(version, [3], struct.pack('<i', value)))
    if isinstance(value, np.ndarray):
        kinds = {'<f4': 6, '<u2': 4, '<i2': 2, '<i4': 3, '|u1': 10}
        array = value.astype(value.dtype.newbyteorder('<'))
        return dm_entry(version, 21, name, dm_tag_data(version, [20, kinds[array.dtype.str], array.size], array.tobytes()))
    if isinstance(value, dict):
        return dm_entry(version, 20, name, dm_group(version, [dm_value(version, k, v) for k, v in value.items()]))
    if isinstance(value, list):
        return dm_entry(version, 20, name, dm_group(version, [dm_value(version, '', v) for v in value]))
    raise TypeError(type(value))


def write_dm(path, version, array, scale, units, tags):
    dims = list(reversed(array.shape))
    data_type = {np.dtype('float32'): 2, np.dtype('uint16'): 10, np.dtype('int16'): 1}[array.dtype]
    image = {
        'ImageData': {
            'Calibrations': {'Dimension': [{'Origin': 0.0, 'Scale': float(scale[i]), 'Units': units[i]} for i in range(len(dims))]},
            'Data': array.ravel(),
            'DataType': data_type,
            'Dimensions': dims,
        },
        'ImageTags': tags,
        'Name': 'test image',
    }
    thumb = {'ImageData': {'Data': np.zeros(4, '<u1'), 'DataType': 6, 'Dimensions': [2, 2]}}
    root = dm_group(version, [dm_value(version, 'ImageList', [thumb, image])])
    if version == 3:
        header = struct.pack('>III', 3, len(root), 1)
    else:
        header = struct.pack('>IQI', 4, len(root), 1)
    with open(path, 'wb') as handle:
        handle.write(header + root + b'\x00' * 8)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def run_tests():
    work = tempfile.mkdtemp()
    root = os.path.join(work, 'pictures')
    os.makedirs(root)
    results = []

    def imported(name, path):
        record = edmore_data.import_file(path, root, f'test-{len(results)}', name)
        saved = json.load(open(os.path.join(root, f'test-{len(results)}.json'), encoding='utf-8'))
        check(saved['data']['kind'] == record['data']['kind'], 'record saved')
        check(os.path.exists(os.path.join(root, record['files'][0])), 'display png written')
        cache = np.load(os.path.join(root, 'imports', f'test-{len(results)}.npy'))
        results.append(name)
        return record, cache

    # 16-bit TIFF with ImageJ calibration
    from PIL import Image
    values = (np.arange(64 * 48, dtype=np.uint32).reshape(48, 64) * 20).astype(np.uint16)
    tif = os.path.join(work, 'a.tif')
    image = Image.fromarray(values)
    from PIL import TiffImagePlugin
    info = TiffImagePlugin.ImageFileDirectory_v2()
    info[270] = 'ImageJ=1.54f\nunit=nm\n'
    info[282] = (5, 1)  # 5 pixels per nm -> 0.2 nm
    info[283] = (5, 1)
    image.save(tif, tiffinfo=info)
    record, cache = imported('a.tif', tif)
    check(record['data']['kind'] == 'image' and cache.dtype == np.uint16 and cache.shape == (48, 64), f'16-bit tif {cache.dtype} {cache.shape}')
    check(int(cache.max()) == int(values.max()) and int(values.max()) > 255, '16-bit values kept')
    check(abs(record['info']['pixel_size_nm'] - 0.2) < 1e-9, f"ImageJ pixel size {record['info'].get('pixel_size_nm')}")

    # colour PNG
    png = os.path.join(work, 'c.png')
    Image.fromarray(np.dstack([values.astype(np.uint8)] * 3)).save(png)
    record, cache = imported('c.png', png)
    check(record['data']['kind'] == 'rgb' and cache.shape == (48, 64, 3), 'colour png')

    # npy: 2D float, 3D stack, 4D-STEM, Fortran order
    npy = os.path.join(work, 'f.npy')
    np.save(npy, np.asfortranarray(np.arange(12, dtype='<f8').reshape(3, 4)))
    record, cache = imported('f.npy', npy)
    check(cache.flags['C_CONTIGUOUS'] and cache[1, 2] == 6.0 and record['data']['kind'] == 'image', 'fortran npy')
    np.save(npy, np.random.default_rng(0).random((5, 8, 9), dtype=np.float32))
    record, cache = imported('s.npy', npy)
    check(record['data']['kind'] == 'stack' and cache.shape == (5, 8, 9), 'stack')
    four = np.zeros((6, 7, 16, 16), np.uint16)
    four[:, :, 8, 8] = 100
    four[2, 3, 0, 0] = 50
    np.save(npy, four)
    record, cache = imported('4d.npy', npy)
    check(record['data']['kind'] == '4d', '4d kind')
    navigator = np.load(os.path.join(root, 'imports', f'test-{len(results) - 1}-nav.npy'))
    check(navigator.shape == (6, 7) and navigator[2, 3] == 150 and navigator[0, 0] == 100, f'navigator {navigator[2, 3]}')
    out = os.path.join(work, 'v.npy')
    edmore_data.virtual_image(os.path.join(root, 'imports', f'test-{len(results) - 1}.npy'), 8, 8, 0, 2, out)
    virtual = np.load(out)
    check(virtual[2, 3] == 100 and virtual[0, 0] == 100, 'bright-field virtual image leaves out the corner')
    edmore_data.virtual_image(os.path.join(root, 'imports', f'test-{len(results) - 1}.npy'), 8, 8, 4, 20, out)
    virtual = np.load(out)
    check(virtual[2, 3] == 50 and virtual[0, 0] == 0, 'annular virtual image')

    # DM3 and DM4, 2D with calibration and tags, and a 4D DM4
    for version in (3, 4):
        dm = os.path.join(work, f'a.dm{version}')
        data = np.arange(20, dtype=np.float32).reshape(4, 5)
        write_dm(dm, version, data, [0.5, 0.5], ['nm', 'nm'], {'Microscope Info': {'Voltage': 200000.0, 'Name': 'Talos'}, 'Acquisition': {'Exposure (s)': 0.5}})
        record, cache = imported(f'a.dm{version}', dm)
        check(cache.shape == (4, 5) and float(cache[3, 4]) == 19.0, f'DM{version} data {cache.shape}')
        check(record['info']['pixel_size_nm'] == 0.5 and record['data']['format'] == f'DM{version}', f'DM{version} calibration')
        check(record['data']['metadata'].get('Microscope Info.Voltage') == 200000.0, f"DM{version} tags {list(record['data']['metadata'])[:5]}")
        check(record['data']['metadata'].get('Microscope Info.Name') == 'Talos', 'DM text tag')
    dm = os.path.join(work, 'b.dm4')
    write_dm(dm, 4, four.astype(np.uint16), [0.1, 2.0, 2.0, 0.1], ['1/nm', '1/nm', 'nm', 'nm'], {})
    record, cache = imported('b.dm4', dm)
    check(record['data']['kind'] == '4d' and cache.shape == (6, 7, 16, 16) and record['info']['pixel_size_nm'] == 2.0, f"4D DM4 {cache.shape} {record['info']}")
    check(record['info'].get('pattern_pixel') == '0.1 1/nm', 'pattern calibration')

    # Velox-style and Berkeley EMD
    import h5py
    emd = os.path.join(work, 'v.emd')
    with h5py.File(emd, 'w') as f:
        group = f.create_group('Data/Image/abc')
        group.create_dataset('Data', data=np.arange(12, dtype=np.uint16).reshape(3, 4, 1))
        meta = json.dumps({'BinaryResult': {'PixelSize': {'width': '2e-10', 'height': '2e-10'}, 'PixelUnitX': 'm', 'PixelUnitY': 'm'},
                           'Optics': {'AccelerationVoltage': '200000'}}).encode()
        column = np.zeros((len(meta) + 10, 1), np.uint8)
        column[:len(meta), 0] = np.frombuffer(meta, np.uint8)
        group.create_dataset('Metadata', data=column)
    record, cache = imported('v.emd', emd)
    check(cache.shape == (3, 4) and abs(record['info']['pixel_size_nm'] - 0.2) < 1e-9, f"Velox EMD {cache.shape} {record['info']}")
    check(record['data']['metadata'].get('Optics.AccelerationVoltage') == '200000', 'Velox metadata')
    emd = os.path.join(work, 'b.emd')
    with h5py.File(emd, 'w') as f:
        f.attrs['version_major'] = 0
        group = f.create_group('data/scan')
        group.attrs['emd_group_type'] = 1
        group.create_dataset('data', data=np.ones((2, 3, 8, 8), np.float32))
        for index, (n, step, units) in enumerate([(2, 1.5, 'nm'), (3, 1.5, 'nm'), (8, 0.2, '1/nm'), (8, 0.2, '1/nm')]):
            dim = group.create_dataset(f'dim{index + 1}', data=np.arange(n) * step)
            dim.attrs['units'] = units
    record, cache = imported('b.emd', emd)
    check(record['data']['kind'] == '4d' and record['info']['pixel_size_nm'] == 1.5, f"Berkeley EMD {record['info']}")

    # round trips: every import written in every format and read back the same
    trips = 0
    for index in range(len(results)):
        item = f'test-{index}'
        record = json.load(open(os.path.join(root, f'{item}.json'), encoding='utf-8'))
        original = np.load(os.path.join(root, 'imports', f'{item}.npy'))
        for fmt in ('npy', 'tif', 'dm3', 'dm4', 'emd'):
            if fmt == 'tif' and (original.ndim == 4 or original.dtype == np.float64):
                continue
            out = os.path.join(work, f'trip-{index}.{fmt}')
            edmore_data.export_item(root, item, fmt, out)
            back = edmore_data.import_file(out, root, f'trip-{index}-{fmt}', os.path.basename(out))
            data = np.load(os.path.join(root, 'imports', f'trip-{index}-{fmt}.npy'))
            check(data.shape == original.shape, f'{fmt} round trip of {results[index]}: shape {data.shape} != {original.shape}')
            check(np.allclose(data.astype(np.float64), original.astype(np.float64)), f'{fmt} round trip of {results[index]}: values')
            before, after = record['info'].get('pixel_size_nm'), back['info'].get('pixel_size_nm')
            check(before is None or fmt == 'npy' or (after is not None and abs(after - before) < 1e-6 * before),
                  f'{fmt} round trip of {results[index]}: pixel size {before} -> {after}')
            if fmt in ('dm3', 'dm4') and record['data']['metadata'].get('Microscope Info.Voltage') is not None:
                check(back['data']['metadata'].get('Microscope Info.Voltage') == 200000.0, f'{fmt} keeps the tags')
            trips += 1
    check(trips >= 40, f'only {trips} round trips')
    # a tool's picture (a PNG with a pixel size) exports with that pixel size
    Image.fromarray((values // 256).astype(np.uint8)).save(os.path.join(root, 'call_x-0.png'))
    json.dump({'callId': 'call_x', 'tool': 'mcp__sem_twin__acquire_image', 'files': ['call_x-0.png'], 'info': {'pixel_size_nm': 222.66, 'magnification': 1000}},
              open(os.path.join(root, 'call_x.json'), 'w'))
    out = os.path.join(work, 'picture.dm4')
    edmore_data.export_item(root, 'call_x', 'dm4', out)
    back = edmore_data.import_file(out, root, 'trip-picture', 'picture.dm4')
    check(abs(back['info']['pixel_size_nm'] - 222.66) < 1e-9 and back['data']['metadata'].get('magnification') == 1000, f"picture export {back['info']}")
    results.append(f'{trips} round trips')

    # not a format it reads
    try:
        edmore_data.import_file(npy, root, 'x', 'a.txt')
        check(False, 'unknown extension refused')
    except ValueError as error:
        check('not a format' in str(error), str(error))
    return results


if __name__ == '__main__':
    done = run_tests()
    print(f'ok: {len(done)} files read: {", ".join(done)}')
